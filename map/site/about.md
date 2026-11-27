# Municipalytics

Municipalytics visualizes results from the TMA 2026 paper **Municipalytics: Mapping the Digital Infrastructure of Municipalities Across GDPR Countries**.

Paper: https://tma.ifip.org/2026/wp-content/uploads/sites/15/2026/06/tma2026-final48.pdf

The map shows hosting choices of municipalities across 30 GDPR countries (EU27 + EEA). It focuses on municipal web, mail, DNS, IPv6 reachability, provider concentration, and Wikidata coverage.

## Data Sources

The map combines the following data sources:

1. **Eurostat / GISCO** for administrative boundaries and basic statistics such as population, area, and DEGURBA.
2. **Wikidata** for municipal website and email metadata. Eurostat / GISCO identifiers are used to link municipalities to Wikidata entities where available.
3. **ZDNS** for active DNS resolution.
4. **IPinfo Lite** for physical hosting locations.
5. **CAIDA AS Organizations** for operator jurisdictions.

Eurostat / GISCO LAU data:
https://ec.europa.eu/eurostat/web/gisco/geodata/statistical-units/local-administrative-units

Eurostat / GISCO NUTS data:
https://ec.europa.eu/eurostat/web/gisco/geodata/statistical-units/territorial-units-statistics

ZDNS:
https://github.com/zmap/zdns

IPinfo Lite:
https://ipinfo.io/lite

CAIDA AS Organizations:
https://publicdata.caida.org/datasets/as-organizations/

## Wikidata Linking

Wikidata is queried for municipality website and email metadata. A typical website query uses the Eurostat / GISCO municipality identifier:

```sql
SELECT ?item ?itemLabel ?website WHERE {
  ?item wdt:P382 "0503" .
  OPTIONAL { ?item wdt:P856 ?website . }
  SERVICE wikibase:label {
    bd:serviceParam wikibase:language "en,[AUTO_LANGUAGE]" .
  }
}
```

The Wikidata layer shows whether a municipality has a matching Wikidata entry with website metadata. For Greece and Ireland, parent administrative websites may be reused for multiple LAUs.

## Metrics

More detailed metric definitions and validation are provided in the paper.

### Hosting

Hosting describes where municipal infrastructure is physically located and where the responsible operator is legally established.

**EU/EEA**: Share of municipalities whose infrastructure is operated within the EU/EEA.

**Domestic**: Share of municipalities whose infrastructure is operated in the municipality's own country.

**Web**: A/AAAA records.

**Mail**: MX records for inbound mail and SPF records for outbound mail.

**DNS**: NS records, with SOA fallback where needed.

**Physical**: Geolocation of the IP address.

**Operator**: Country of the operator headquarters.

**Mail Any / In / Out**: The “Any” view is an upper-bound union of inbound MX and outbound SPF infrastructure. If either path uses infrastructure outside the EU/EEA, the municipality is counted accordingly.

### IPv6 Reachability

IPv6 reachability indicates whether a municipal web, mail, or DNS service can be reached over IPv6. This requires a valid AAAA record pointing to an IPv6 address.

### Providers

The provider layer shows concentration in municipal infrastructure markets.

**Concentration**: EMD score.

Interpretation:

- `< 0.10`: competitive market
- `0.10–0.18`: moderately concentrated
- `> 0.18`: concentrated

**Top-5%**: Share of municipalities served by the five largest providers in the country for the selected service type.

## Caveats

The map is an empirical snapshot. Coverage can be affected by incomplete or outdated Wikidata entries, parent-level administrative mappings, DNS fallback behavior, and limitations of third-party geolocation and AS-organization datasets.

## Authors

Florian Holzbauer  
https://holzsec.at

Gabriel Gegenhuber

Johanna Ullrich  
https://johannaullrich.eu/

Interdisciplinary Transformation University (IT:U)  
https://it-u.at/en/

Research Group: Secure and Resilient Infrastructures  
https://it-u.at/en/research/research-groups/secure-and-resilient-infrastructures/

This research is supported by the Austrian Science Fund (FWF SFB project SPyCoDe 10.55776/F85).

## Similar Projects

This work is inspired by David Huser's effort to map municipal mail in Switzerland:

http://mxmap.ch/

## Legal

This site is operated by Florian Holzbauer.

## Hosting

The site is hosted at Hetzner in Germany.

Hetzner Online GmbH  
Industriestr. 25  
91710 Gunzenhausen  
Germany

https://www.hetzner.com

Tel.: +49 (0)9831 505-0  
Fax: +49 (0)9831 505-3

## Citation

If you use the map or results, please cite the following publication.

Paper:
https://tma.ifip.org/2026/wp-content/uploads/sites/15/2026/06/tma2026-final48.pdf

### BibTeX

```bibtex
@inproceedings{holzbauer2026municipalytics,
  author    = {Holzbauer, Florian and Gegenhuber, Gabriel and Ullrich, Johanna},
  title     = {{Municipalytics: Mapping the Digital Infrastructure of Municipalities Across GDPR Countries}},
  booktitle = {Proceedings of the Network Traffic Measurement and Analysis Conference (TMA 2026)},
  year      = {2026},
  address   = {Delft, Netherlands},
  note      = {To appear},
  url       = {https://tma.ifip.org/2026/wp-content/uploads/sites/15/2026/06/tma2026-final48.pdf}
}
```

### IEEE

F. Holzbauer, G. Gegenhuber, and J. Ullrich, “Municipalytics: Mapping the Digital Infrastructure of Municipalities Across GDPR Countries,” in *Proceedings of the Network Traffic Measurement and Analysis Conference (TMA 2026)*, Delft, Netherlands, 2026, to appear.

### ACM-like

Florian Holzbauer, Gabriel Gegenhuber, and Johanna Ullrich. 2026. Municipalytics: Mapping the Digital Infrastructure of Municipalities Across GDPR Countries. In *Proceedings of the Network Traffic Measurement and Analysis Conference (TMA 2026)*, Delft, Netherlands. To appear.

### APA-like

Holzbauer, F., Gegenhuber, G., & Ullrich, J. (2026). Municipalytics: Mapping the digital infrastructure of municipalities across GDPR countries. In *Proceedings of the Network Traffic Measurement and Analysis Conference (TMA 2026)*, Delft, Netherlands. To appear.
