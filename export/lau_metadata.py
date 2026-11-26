"""Read municipality metadata from the Eurostat LAU/NUTS correspondence workbook."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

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
