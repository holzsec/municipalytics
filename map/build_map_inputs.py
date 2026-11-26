#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import re
import zipfile
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path

from shapely.geometry import shape
from shapely.strtree import STRtree

DISPLAY_COUNTRIES = {
    'AT', 'BE', 'BG', 'CY', 'CZ', 'DE', 'DK', 'EE', 'EL', 'ES',
    'FI', 'FR', 'HR', 'HU', 'IE', 'IS', 'IT', 'LI', 'LT', 'LU',
    'LV', 'MT', 'NL', 'NO', 'PL', 'PT', 'RO', 'SE', 'SI', 'SK',
    'MK', 'RS',
}

OOXML_NS = {
    'a': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main',
    'r': 'http://schemas.openxmlformats.org/officeDocument/2006/relationships',
    'p': 'http://schemas.openxmlformats.org/package/2006/relationships',
}

MUNI_KEEP_FIELDS = (
    'GISCO_ID', 'CNTR_CODE', 'LAU_NAME', 'LAU_NAME_EN', 'POP_2024',
    'POP_DENS_2024', 'AREA_KM2', 'area_m2', 'degurba', 'YEAR', 'domain',
    'website', 'email', 'web_domains', 'email_domains', 'admin_entity_label',
    'wd_qid', 'nuts3_id', 'nuts3_source',
)


def load_json(path: Path) -> dict:
    with path.open(encoding='utf-8') as f:
        return json.load(f)


def dump_geojson(path: Path, features: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w', encoding='utf-8') as f:
        json.dump({'type': 'FeatureCollection', 'features': features}, f, ensure_ascii=False, separators=(',', ':'))


def load_lau(path: Path, countries: set[str]) -> dict[str, dict]:
    data = load_json(path)
    index = {}
    for feat in data['features']:
        props = feat.get('properties', {})
        cc = props.get('CNTR_CODE', '')
        gid = props.get('GISCO_ID')
        if gid and cc in countries:
            index[gid] = feat
    return index


def load_nuts(path: Path, countries: set[str]) -> tuple[dict[str, dict], dict[str, dict], dict[str, dict]]:
    data = load_json(path)
    l0, l2, l3 = {}, {}, {}
    for feat in data['features']:
        props = feat.get('properties', {})
        cc = props.get('CNTR_CODE', '')
        if cc not in countries:
            continue
        level = props.get('LEVL_CODE', -1)
        nuts_id = props.get('NUTS_ID')
        if not nuts_id:
            continue
        if level == 0:
            l0[cc] = feat
        elif level == 2:
            l2[nuts_id] = feat
        elif level == 3:
            l3[nuts_id] = feat
    return l0, l2, l3


def _xlsx_cell_value(cell, shared_strings: list[str]) -> str:
    cell_type = cell.attrib.get('t')
    if cell_type == 'inlineStr':
        return ''.join(node.text or '' for node in cell.findall('.//a:t', OOXML_NS))
    value_node = cell.find('a:v', OOXML_NS)
    if value_node is None:
        return ''
    value = value_node.text or ''
    if cell_type == 's':
        return shared_strings[int(value)]
    return value


def _xlsx_int(value: str | None) -> int | None:
    if value in (None, ''):
        return None
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return None


def load_lau_xlsx(path: Path | None, countries: set[str]) -> dict[str, dict]:
    if path is None:
        return {}
    metadata: dict[str, dict] = {}
    with zipfile.ZipFile(path) as zf:
        shared_strings: list[str] = []
        if 'xl/sharedStrings.xml' in zf.namelist():
            root = ET.fromstring(zf.read('xl/sharedStrings.xml'))
            for si in root.findall('a:si', OOXML_NS):
                shared_strings.append(''.join(t.text or '' for t in si.findall('.//a:t', OOXML_NS)))

        workbook = ET.fromstring(zf.read('xl/workbook.xml'))
        rels = ET.fromstring(zf.read('xl/_rels/workbook.xml.rels'))
        relmap = {rel.attrib['Id']: 'xl/' + rel.attrib['Target'] for rel in rels.findall('p:Relationship', OOXML_NS)}
        sheets = workbook.find('a:sheets', OOXML_NS)
        if sheets is None:
            return metadata

        for sheet in sheets:
            sheet_name = sheet.attrib['name']
            if len(sheet_name) != 2 or not sheet_name.isalpha():
                continue
            cc = 'EL' if sheet_name == 'GR' else sheet_name
            if cc not in countries:
                continue
            rel_id = sheet.attrib['{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id']
            target = relmap[rel_id]
            sheet_xml = ET.fromstring(zf.read(target))
            sheet_data = sheet_xml.find('a:sheetData', OOXML_NS)
            if sheet_data is None:
                continue

            col_by_header = None
            for row in sheet_data.findall('a:row', OOXML_NS):
                row_values = {}
                for cell in row.findall('a:c', OOXML_NS):
                    ref = cell.attrib.get('r', '')
                    match = re.match(r'([A-Z]+)', ref)
                    if match:
                        row_values[match.group(1)] = _xlsx_cell_value(cell, shared_strings)
                if not row_values:
                    continue

                if col_by_header is None:
                    if 'EU LAU CODE' not in row_values.values() or 'NUTS3' not in row_values.values():
                        continue
                    col_by_header = {header: col for col, header in row_values.items()}
                    continue

                gid = (row_values.get(col_by_header.get('EU LAU CODE', ''), '') or '').strip()
                if not gid:
                    continue
                gid = gid.replace('GR_', 'EL_', 1)
                nuts3_id = (row_values.get(col_by_header.get('NUTS3', ''), '') or '').strip().replace('GR', 'EL', 1)
                row_meta = {}
                if nuts3_id:
                    row_meta['nuts3_id'] = nuts3_id
                name_en = (row_values.get(col_by_header.get('LAU NAME LATIN', ''), '') or '').strip()
                if name_en:
                    row_meta['LAU_NAME_EN'] = name_en
                name_local = (row_values.get(col_by_header.get('LAU NAME NATIONAL', ''), '') or '').strip()
                if name_local:
                    row_meta['LAU_NAME_LOCAL'] = name_local
                population = _xlsx_int(row_values.get(col_by_header.get('POPULATION', ''), ''))
                if population is not None:
                    row_meta['POP_2024'] = population
                area_m2 = _xlsx_int(row_values.get(col_by_header.get('TOTAL AREA (m2)', ''), ''))
                if area_m2 is not None:
                    row_meta['area_m2'] = area_m2
                degurba = _xlsx_int(row_values.get(col_by_header.get('DEGURBA', ''), ''))
                if degurba is not None:
                    row_meta['degurba'] = degurba
                if row_meta:
                    metadata[gid] = row_meta
    return metadata


def load_enrichment(path: Path | None) -> dict[str, dict]:
    if path is None:
        return {}
    enrichment: dict[str, dict] = {}
    with path.open(newline='', encoding='utf-8') as f:
        reader = csv.DictReader(f, delimiter='|')
        for row in reader:
            gid = row.get('gisco_id') or row.get('GISCO_ID')
            if gid:
                enrichment[gid] = row
    return enrichment


def build_nuts3_index(l3_feats: dict[str, dict]):
    ids = list(l3_feats.keys())
    geoms = [shape(l3_feats[nid]['geometry']) for nid in ids]
    return STRtree(geoms), ids, geoms


def find_nuts3(geom, tree, ids, geoms) -> str | None:
    centroid = geom.centroid
    for idx in tree.query(centroid):
        if geoms[idx].contains(centroid) or geoms[idx].touches(centroid):
            return ids[idx]
    return None


def first_nonempty(*values):
    for value in values:
        if value is None:
            continue
        if isinstance(value, str) and not value.strip():
            continue
        return value
    return None


def slim_muni_feature(lau_feat: dict, meta: dict, enrich: dict, nuts3_id: str | None, nuts3_source: str) -> dict:
    lp = lau_feat.get('properties', {})
    props = {
        'GISCO_ID': lp.get('GISCO_ID'),
        'CNTR_CODE': lp.get('CNTR_CODE'),
        'LAU_NAME': lp.get('LAU_NAME'),
        'LAU_NAME_EN': meta.get('LAU_NAME_EN'),
        'POP_2024': first_nonempty(meta.get('POP_2024'), lp.get('POP_2024')),
        'POP_DENS_2024': lp.get('POP_DENS_2024'),
        'AREA_KM2': lp.get('AREA_KM2'),
        'area_m2': meta.get('area_m2'),
        'degurba': meta.get('degurba'),
        'YEAR': lp.get('YEAR'),
        'domain': first_nonempty(enrich.get('domain'), enrich.get('web_domains')),
        'website': first_nonempty(enrich.get('website'), enrich.get('websites')),
        'email': first_nonempty(enrich.get('email'), enrich.get('emails')),
        'web_domains': enrich.get('web_domains'),
        'email_domains': enrich.get('email_domains'),
        'admin_entity_label': enrich.get('admin_entity_label'),
        'wd_qid': enrich.get('wd_qid'),
        'nuts3_id': nuts3_id,
        'nuts3_source': nuts3_source if nuts3_id else None,
    }
    props = {k: v for k, v in props.items() if k in MUNI_KEEP_FIELDS and v not in (None, '')}
    return {'type': 'Feature', 'properties': props, 'geometry': lau_feat['geometry']}


def write_region_layers(out: Path, l0_feats: dict[str, dict], l2_feats: dict[str, dict], l3_feats: dict[str, dict]) -> None:
    country_features = []
    for cc, feat in sorted(l0_feats.items()):
        p = feat.get('properties', {})
        country_features.append({
            'type': 'Feature',
            'properties': {'CNTR_CODE': cc, 'NAME': p.get('NUTS_NAME', cc)},
            'geometry': feat['geometry'],
        })
    dump_geojson(out / 'countries.geojson', country_features)

    nuts2_features = []
    for nid, feat in sorted(l2_feats.items()):
        p = feat.get('properties', {})
        nuts2_features.append({
            'type': 'Feature',
            'properties': {
                'NUTS_ID': nid,
                'CNTR_CODE': p.get('CNTR_CODE', ''),
                'NAME': p.get('NUTS_NAME', nid),
                'NAME_LATN': p.get('NAME_LATN') or p.get('NUTS_NAME', nid),
            },
            'geometry': feat['geometry'],
        })
    dump_geojson(out / 'nuts2.geojson', nuts2_features)

    nuts3_features = []
    for nid, feat in sorted(l3_feats.items()):
        p = feat.get('properties', {})
        nuts3_features.append({
            'type': 'Feature',
            'properties': {
                'NUTS_ID': nid,
                'CNTR_CODE': p.get('CNTR_CODE', ''),
                'NAME': p.get('NUTS_NAME', nid),
                'NAME_LATN': p.get('NAME_LATN') or p.get('NUTS_NAME', nid),
            },
            'geometry': feat['geometry'],
        })
    dump_geojson(out / 'nuts3.geojson', nuts3_features)


def parse_countries(values: list[str] | None) -> set[str]:
    if not values:
        return set(DISPLAY_COUNTRIES)
    return {v.upper() for value in values for v in value.replace(',', ' ').split() if v.strip()}


def main() -> int:
    ap = argparse.ArgumentParser(description='Build web-map GISCO inputs: countries, NUTS2, NUTS3, and LAU grouped by NUTS3')
    ap.add_argument('--lau-4326', required=True, type=Path)
    ap.add_argument('--nuts-4326', required=True, type=Path)
    ap.add_argument('--lau-xlsx', type=Path, help='Eurostat LAU/NUTS XLSX with EU LAU CODE -> NUTS3 mapping')
    ap.add_argument('--out', required=True, type=Path)
    ap.add_argument('--web-email', type=Path, help='Optional wikidata_web_email.psv for municipality enrichment')
    ap.add_argument('--country', nargs='*', help='Optional country subset, e.g. NL BE or NL,BE')
    args = ap.parse_args()

    countries = parse_countries(args.country)
    lau = load_lau(args.lau_4326, countries)
    l0_feats, l2_feats, l3_feats = load_nuts(args.nuts_4326, countries)
    lau_meta = load_lau_xlsx(args.lau_xlsx, countries)
    enrichment = load_enrichment(args.web_email)

    args.out.mkdir(parents=True, exist_ok=True)
    write_region_layers(args.out, l0_feats, l2_feats, l3_feats)

    tree, nuts3_ids, nuts3_geoms = build_nuts3_index(l3_feats)
    by_nuts3: dict[str, list[dict]] = defaultdict(list)
    assigned_from_xlsx = 0
    assigned_from_centroid = 0
    unassigned = 0
    with_enrichment = 0

    for gid, lau_feat in sorted(lau.items()):
        meta = lau_meta.get(gid, {})
        nid = meta.get('nuts3_id')
        source = 'xlsx' if nid else ''
        if nid:
            assigned_from_xlsx += 1
        else:
            geom = shape(lau_feat['geometry'])
            nid = find_nuts3(geom, tree, nuts3_ids, nuts3_geoms)
            if nid:
                assigned_from_centroid += 1
                source = 'centroid_fallback'
            else:
                unassigned += 1
                nid = f"{lau_feat.get('properties', {}).get('CNTR_CODE', 'XX')}_other"
                source = ''
        enrich = enrichment.get(gid, {})
        if enrich:
            with_enrichment += 1
        by_nuts3[nid].append(slim_muni_feature(lau_feat, meta, enrich, None if nid.endswith('_other') else nid, source))

    munis_dir = args.out / 'munis_nuts3'
    munis_dir.mkdir(exist_ok=True)
    for nid, features in sorted(by_nuts3.items()):
        dump_geojson(munis_dir / f'{nid}.geojson', features)

    summary = {
        'countries': sorted(countries),
        'lau_features': len(lau),
        'lau_xlsx_rows_loaded': len(lau_meta),
        'nuts0_features': len(l0_feats),
        'nuts2_features': len(l2_feats),
        'nuts3_features': len(l3_feats),
        'lau_assigned_to_nuts3': assigned_from_xlsx + assigned_from_centroid,
        'lau_assigned_from_xlsx': assigned_from_xlsx,
        'lau_assigned_from_centroid_fallback': assigned_from_centroid,
        'lau_unassigned': unassigned,
        'lau_with_enrichment': with_enrichment,
        'munis_nuts3_files': len(by_nuts3),
    }
    with (args.out / 'summary.json').open('w', encoding='utf-8') as f:
        json.dump(summary, f, indent=2, ensure_ascii=False)
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
