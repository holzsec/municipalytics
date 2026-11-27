# Municipalytics

Municipalytics measures where the digital infrastructure of European municipalities is hosted. For about 95,500 municipalities in 30 GDPR countries (EU27, Iceland, Liechtenstein, Norway) it collects the official website and e-mail address from Wikidata, resolves their web, mail and DNS servers, and determines the physical location (IPinfo) and the operator's jurisdiction (CAIDA) of every server.

This repository contains all components of Municipalytics: data collection, DNS measurement, the published monthly dataset, and the evaluations behind the interactive map. The methodology is described in the paper (see [Citation](#citation)).

## Structure

```text
wikidata/            1. collect municipality websites and e-mail addresses (SPARQL)
dns/                 2. resolve web, mail and DNS records (ZDNS) and enrich them (IPinfo, CAIDA)
export/              3. write the monthly dataset, one row per municipality
map/                 4. build the map data from the datasets
  build_map.py           entry point: datasets -> outputs/map/ (the website)
  site/                  map frontend: index.html, about.md
  municipalities.py      dataset -> per-municipality records (input of every evaluation)
  evaluations/           one module per evaluation shown on the map
    hosting/                 physical location and operator jurisdiction
    ipv6/                    IPv6 reachability
    providers/               provider concentration
    domain/                  Wikidata website coverage
  timeline.py            sparse month-by-month timeline
  change_stats.py        changes between the first and the last month
  download_map_inputs.py downloads the GISCO boundaries -> input/map/
data/                published datasets: municipalytics-YYYY-MM.psv.gz
run_monthly.py       runs components 1-3 once and writes the month's dataset
```

Not shared - will be downloaded/generated at runtime! : 

- `input/` (Eurostat and GISCO files),
- `outputs/` (intermediate runs and the built map), 
- `archive/` (the IPinfo and CAIDA databases used for each month) 

To be edited: `.env` (edit local settings and the IPinfo token (free!)).

## Data flow

```text
municipality base ──> wikidata/ ──> dns/ ──> export/ ──> data/municipalytics-YYYY-MM.psv.gz ──> map/ ──> outputs/map/ ──> website
(GISCO ID -> QID)     websites,     A/AAAA,   join per                                              evaluations
                      e-mails       MX, SPF,  municipality
                                    NS
```

## 1. `wikidata/`: websites and e-mail addresses

The municipality base (`outputs/eurostat/latest/wikidata_step2_gdpr.psv`) links each Eurostat municipality (LAU, identified by its GISCO ID such as `AT_10101`) to its Wikidata item (QID). `run_wikidata.py` runs `crawl_web_email.py`, which asks the Wikidata SPARQL endpoint for the official website (P856) and e-mail address (P968) of every municipality and extracts their domains. The result is `outputs/wikidata/latest/wikidata_web_email.psv`; a run with failed requests is not published.

### How the SPARQL queries work

Municipalities with a QID are queried in batches of 1,000 items:

```sparql
SELECT ?item ?website ?email WHERE {
  VALUES ?item { wd:Q126321 wd:Q663414 }
  OPTIONAL { ?item wdt:P856 ?website. }
  OPTIONAL { ?item wdt:P968 ?email. }
}
```

Municipalities without a QID are found through their national municipality code. Every country publishes its own code (for example the Austrian Gemeindekennziffer), and Wikidata stores it in a country-specific property. The query matches the code from the GISCO ID and restricts the result to the country (P17):

```sparql
SELECT ?codeValue ?item ?website ?email WHERE {
  VALUES ?codeValue { "10101" "10201" }
  ?item wdt:P964 ?codeValue .
  ?item wdt:P17 wd:Q40 .
  OPTIONAL { ?item wdt:P856 ?website. }
  OPTIONAL { ?item wdt:P968 ?email. }
}
```

### Country properties

| Country | Property | Code in the GISCO ID |
| --- | --- | --- |
| Austria | P964 Austrian municipality key | `AT_10101` → `10101` |
| Belgium | P1567 NIS/INS code | `BE_11001` → `11001` |
| Bulgaria | P3990 BG EKATTE place ID | `BG_BGS01` → `BGS01` |
| Cyprus | P4812 Statistical Service of Cyprus geocode | `CY_1000` → `1000` |
| Czechia | P7606 Czech municipality ID | `CZ_500011` → `500011` |
| Denmark | P1168 municipality code (Denmark) | `DK_101` → `101` |
| Estonia | P1140 EHAK id | `EE_0130` → `0130` |
| Finland | P1203 Finnish municipality number | `FI_005` → `005` |
| France | P374 Insee municipality code | `FR_01001` → `01001` |
| Germany | P439 German municipality key | `DE_01001000` → `01001000` |
| Hungary | P939 KSH code | `HU_01508` → `01508` |
| Iceland | P782 LAU | `IS_0000` → `0000` |
| Ireland | P782 LAU | `IE_01310400` |
| Italy | P635 ISTAT ID | `IT_001001` → `001001` |
| Latvia | P1115 ATVK ID | `LV_0001000` → `0001000` |
| Luxembourg | P782 LAU | `LU_0101` → `0101` |
| Netherlands | P382 CBS municipality code | `NL_GM0014` → `GM0014` |
| Norway | P2504 Norwegian municipality number | `NO_0301` → `0301` |
| Portugal | P6324 INE ID (Portugal) | `PT_010103` → `010103` |
| Romania | P843 SIRUTA code | `RO_100004` → `100004` |
| Slovakia | P782 LAU | `SK_500011` → `500011` |
| Spain | P772 INE code | `ES_01001` → `01001` |
| Sweden | P525 Swedish municipality code | `SE_0114` → `0114` |
| Liechtenstein, Lithuania, Malta, Slovenia | P300 ISO 3166-2 code (via an alias of the code) | `LI_LI00001001`, `LT_11`, `MT_MT01101`, `SI_001` |

Some countries need special handling:

- **Greece**: the 6,142 LAUs are municipal communities, while Wikidata and the websites belong to the 332 municipalities (Kallikratis). Each community gets its parent municipality through the first four digits of its GISCO ID, which are the municipality's ELSTAT code (P1116).
- **Poland**: matched through the TERC municipality code (P1653).
- **Croatia, Liechtenstein, Lithuania, Malta, Slovenia**: matched by comparing the Wikidata item's coordinates with the municipality polygon.
- **Ireland**: LAUs are matched to their administrative parent by name and polygon, so a parent website can cover several LAUs.

### Adding a country

1. Find the property that holds the national municipality code: search Wikidata for the code's name (for example "municipality code" plus the country), and check that the code format matches the national part of the GISCO ID.
2. Check its coverage with a count query, comparing the result with the number of municipalities in the country:
   ```sparql
   SELECT (COUNT(DISTINCT ?item) AS ?municipalities) WHERE {
     ?item wdt:P2504 ?code ; wdt:P17 wd:Q20 .
   }
   ```
3. Add the property to `COUNTRY_PID` and the country's QID to `COUNTRY_WIKIDATA_QIDS` in `wikidata/crawl_web_email.py`.
4. Add the country code to `DISPLAY_COUNTRIES` in `export/lau_metadata.py` and `map/build_map_inputs.py`, and to the EU/EEA list in `dns/evaluate_shares.py` and `map/municipalities.py` if it belongs there.
5. Add the country's municipalities (GISCO ID, `lookup_id` with the national code, QID if known) to the municipality base.

If a country has no usable code property, match by coordinates and polygon, as for the countries listed above.

## 2. `dns/`: resolution and enrichment

- `run_dns.py` prepares a run directory with the list of domains.
- `run_all.sh` resolves each country with ZDNS:
  - `fetch.py` queries A, AAAA, MX, NS, TXT, SOA, DMARC, DNSKEY and DS and resolves MX targets. Web domains are queried with and without `www.`.
  - `fetch_spf.py` expands SPF records recursively (`include:`, `redirect=`, `a`, `mx`).
  - `analyze.py` adds the hosting country and ASN of every address from IPinfo Lite (`fetch_ipinfo.sh`) and the operator country from CAIDA AS Organizations (`asn_lookup.py`).
  - `evaluate_shares.py` summarizes the results per country.
- `filter_spf_include_hosts.py` corrects the SPF expansion. An SPF record such as `include:spf.protection.outlook.com` authorizes the senders listed in that domain's SPF record; those addresses (Microsoft's ranges) are kept.

## 3. `export/`: the dataset

`build_export.py` joins the municipality base, the Wikidata results, the DNS results and the Eurostat LAU names (`lau_metadata.py`) and writes `data/municipalytics-YYYY-MM.psv.gz` with `build_municipality_export.py`.

Each dataset is a gzip-compressed, UTF-8, pipe-separated file with one row per municipality, keyed by `gisco_id`. The file name carries the month.

| Column | Content |
| --- | --- |
| `country_code`, `gisco_id`, `nuts3_id` | Eurostat identifiers |
| `lau_name_local`, `lau_name_latin` | Eurostat `LAU NAME NATIONAL` and `LAU NAME LATIN` |
| `wikidata_qid` | Wikidata item |
| `wikidata_websites_json`, `wikidata_emails_json` | websites and e-mail addresses from Wikidata |
| `wikidata_web_domains_json`, `wikidata_email_domains_json` | their domains |
| `dns_a_json`, `dns_aaaa_json` | web addresses (with the `www.` fallback) |
| `dns_mx_json` | mail servers and their addresses (e-mail domains, falling back to web domains) |
| `dns_spf_json` | SPF record, includes and authorized providers |
| `dns_ns_json` | name servers and their addresses (web domains) |

The `dns_*_json` columns are compact JSON arrays; every address or provider carries its `ipinfo` (country, ASN, AS name) and `caida` (operator country, organization) metadata. `build_export.py --format json` writes the same records as JSON Lines. GISCO polygons are not included.

### Adding a column

The DNS stage already resolves more than the dataset contains (TXT, SOA, DMARC, DNSKEY, DS). To publish such data, for example DMARC policies:

1. Make sure the data is in the DNS run directory: `fetch.py` writes all record types to `{CC}_results.json`; new record types are added to `FIRST_PASS_RECORD_TYPES`.
2. In `export/build_municipality_export.py`, read the records per domain, add them to the municipality record in `build()`, add the column (for example `dns_dmarc_json`) to `PSV_FIELDS` and fill it in `psv_row()`.
3. Rebuild the dataset; the new column is then available to every evaluation as `month.rows[gisco_id]["dns_dmarc_json"]` (see below).

## 4. `map/`: evaluations and the map website

`build_map.py` turns the datasets into the map website: the frontend from `map/site/` plus a generated `data/` folder. For every month, `municipalities.py` rebuilds the per-municipality records from the dataset (`Month`), then every evaluation module writes its files, and `timeline.py` adds the month to the timeline. Finally `change_stats.py` compares the first and the last month.

### Evaluations

Each evaluation is a folder in `map/evaluations/`:

| Evaluation | Shows |
| --- | --- |
| `hosting` | Whether web, mail (inbound MX, outbound SPF, either) and DNS servers are located (IPinfo) and operated (CAIDA) in the municipality's own country, elsewhere in the EU/EEA, or outside. A municipality counts as outside if any of its addresses is. |
| `ipv6` | Whether the web, mail and DNS servers are reachable over IPv6 (an AAAA record exists). |
| `providers` | Market concentration per service: share of the five largest providers and the EMD score (below 0.10 competitive, 0.10–0.18 moderately concentrated, above 0.18 concentrated). Also writes the provider rankings `dns_orgs_top10.json` and `dns_orgs_full.json`. |
| `domain` | Whether Wikidata lists a website for the municipality. |

A module consists of two files:

- `__init__.py` with `build(month, data_dir)`, which writes `data_dir/evaluations/<id>/country.json`, `nuts2.json` and `nuts3.json` (one row per region) and, for the municipality view, `munis_nuts3/<NUTS3>.json` (one entry per municipality).
- `index.json`, the map's registry entry: label, icon, order, variants, colour scale and which field to show. `build_map.py` combines all entries into `data/evaluations/index.json`.

`month` provides `rows` (all dataset columns per municipality), `results` (the selected web, mail and DNS domain with their classification), `web_email`, `gisco_to_meta` and `nuts3_to_giscos`. `evaluations/common.py` has helpers for grouping values by region and writing aggregates and tiles.

### Adding an evaluation

1. Copy `map/evaluations/domain/` (the simplest module) to `map/evaluations/<id>/`.
2. In `__init__.py`, compute a value per municipality from `month.rows` or `month.results`, aggregate it per country, NUTS2 and NUTS3, and write the files.
3. In `index.json`, set `id` to the folder name and describe how the map shows it (`choropleth.valueField`, `municipality.valueField`, colour scale).
4. Run `build_map.py`; the timeline, the registry and the frontend pick up the new evaluation. The map's donut and change panels are specific to hosting, ipv6 and providers; any other evaluation is shown as a choropleth with tooltips.

### Building and deploying the map

```bash
.venv/bin/python map/download_map_inputs.py   # once: GISCO boundaries -> input/map/
.venv/bin/python map/build_map.py             # datasets -> outputs/map/
python3 -m http.server -d outputs/map 8000    # view it locally at http://localhost:8000
```

`download_map_inputs.py` downloads the Eurostat GISCO municipality (LAU) and NUTS boundaries and the Eurostat LAU table, and builds `input/map/` (countries, NUTS2, NUTS3 and municipalities grouped by NUTS3) with `build_map_inputs.py`. The boundaries are downloaded rather than stored here (© EuroGeographics for the administrative boundaries).

`build_map.py` options: `--exports` (dataset files or directories, default `data/`), `--month` (only these months), `--geometry` (default `input/map/`) and `--out` (default `outputs/map/`, replaced only after a successful build). `outputs/map/` is the complete static website (`index.html`, `about.md`, `data/`) and can be copied to any web server; the `data_syncs` job (`municipalytics/deploy.sh`) does this after every monthly run.

`map/site/index.html` is a static page that loads everything it shows from `data/` at runtime: the months from `data/timeline.json` and the evaluations from `data/evaluations/index.json`. New months and evaluations therefore need no change to the frontend; only new panels or texts do.

## Setup

Requirements: Python 3.10+, `curl`, `jq`, ZDNS 2.0.4, and network access to Wikidata, DNS, IPinfo, CAIDA and Eurostat.

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env && chmod 600 .env    # then fill in the values
```

| Variable in `.env` | Purpose |
| --- | --- |
| `MUNICIPALYTICS_ZDNS_BIN` | Absolute path to the ZDNS executable (default `dns/zdns`). |
| `IPINFO_TOKEN` | Downloads a fresh IPinfo Lite database on every run; without it the existing `dns/ipinfo_lite.mmdb` is reused. The token is passed to `curl` on stdin and never appears in the process list or logs. |
| `MUNICIPALYTICS_PYTHON` | Optional interpreter for the components. |
| `MUNICIPALYTICS_ARCHIVE_DIR` | Optional location of the archive (default `archive/`). |

Local inputs:

| Path | Content |
| --- | --- |
| `outputs/eurostat/latest/wikidata_step2_gdpr.psv` | municipality base (GISCO ID → Wikidata) |
| `input/eurostat/EU-27-LAU-2024-NUTS-2024.xlsx` | Eurostat LAU names and NUTS3 codes for the dataset |
| `input/eurostat/EU-27-LAU-2025-NUTS-2024.xlsx`, `input/gisco/`, `input/map/` | map inputs, created by `download_map_inputs.py` |

The ZDNS binary, the IPinfo and CAIDA databases and `.env` are git-ignored and never committed.

## Building a dataset

```bash
.venv/bin/python run_monthly.py --dry-run             # print the commands only
.venv/bin/python run_monthly.py                       # build data/municipalytics-YYYY-MM.psv.gz
.venv/bin/python run_monthly.py --month 2026-12       # for another month
```

`run_monthly.py` runs components 1–3 once and writes the dataset; it does not commit or push. If the month's dataset already exists, nothing is rebuilt. The large DNS working directory is deleted after a successful run unless `--keep-intermediates` is given. The IPinfo and CAIDA databases used are copied to `archive/YYYY-MM/` so a month can be re-analyzed later; the archive is never published.

Scheduling, committing and pushing the dataset are done outside this repository by the `data_syncs` job (`municipalytics/sync.sh`), which calls `run_monthly.py` on the 15th of every month.

## Data sources

- [Eurostat GISCO](https://ec.europa.eu/eurostat/web/gisco/geodata/statistical-units/local-administrative-units): municipality boundaries, population, area, degree of urbanisation (© EuroGeographics for the administrative boundaries)
- [Wikidata](https://www.wikidata.org): websites and e-mail addresses (CC0)
- [ZDNS](https://github.com/zmap/zdns): DNS resolution
- [IPinfo Lite](https://ipinfo.io/lite): physical location of IP addresses (CC BY-SA 4.0)
- [CAIDA AS Organizations](https://publicdata.caida.org/datasets/as-organizations/): operator jurisdiction

## Citation

Florian Holzbauer, Gabriel Gegenhuber, and Johanna Ullrich. 2026. Municipalytics: Mapping the Digital Infrastructure of Municipalities Across GDPR Countries. In *Proceedings of the Network Traffic Measurement and Analysis Conference (TMA 2026)*, Delft, Netherlands. [PDF](https://tma.ifip.org/2026/wp-content/uploads/sites/15/2026/06/tma2026-final48.pdf)

```bibtex
@inproceedings{holzbauer2026municipalytics,
  author    = {Holzbauer, Florian and Gegenhuber, Gabriel and Ullrich, Johanna},
  title     = {{Municipalytics: Mapping the Digital Infrastructure of Municipalities Across GDPR Countries}},
  booktitle = {Proceedings of the Network Traffic Measurement and Analysis Conference (TMA 2026)},
  year      = {2026},
  address   = {Delft, Netherlands},
  url       = {https://tma.ifip.org/2026/wp-content/uploads/sites/15/2026/06/tma2026-final48.pdf}
}
```
