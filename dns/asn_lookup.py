import os
import time
import requests
import gzip


class ASNLookup:
    BASE_URL = "https://publicdata.caida.org/datasets/as-organizations/"
    CACHE_MAX_AGE = 60 * 60 * 24 * 7

    def __init__(self, data_dir="."):
        self.data_dir = data_dir
        os.makedirs(self.data_dir, exist_ok=True)

        self.filename = None
        self.asn_to_country = {}

        self._ensure_data()
        self._parse()

    def lookup_country(self, asn: str):
        return self.asn_to_country.get(int(asn.replace("AS", "")))

    def __getitem__(self, asn: str):
        return self.lookup(asn)

    def _ensure_data(self):
        fname = "latest.as-org2info.txt.gz"
        self.filename = os.path.join(self.data_dir, fname)

        if self._is_fresh(self.filename):
            return

        url = self.BASE_URL + fname
        r = requests.get(url, timeout=30)
        r.raise_for_status()

        with open(self.filename, "wb") as f:
            f.write(r.content)

    def _is_fresh(self, path):
        if not os.path.exists(path):
            return False
        age = time.time() - os.path.getmtime(path)
        return age < self.CACHE_MAX_AGE

    def _parse(self):
        org_country = {}
        asn_to_org = {}

        with gzip.open(self.filename, "rt", encoding="utf-8", errors="ignore") as f:
            mode = None

            for line in f:
                line = line.strip()

                if not line:
                    continue

                if line.startswith("# format:org_id"):
                    mode = "org"
                    continue
                elif line.startswith("# format:aut"):
                    mode = "asn"
                    continue
                elif line.startswith("#"):
                    continue

                parts = line.split("|")

                if mode == "org":
                    if len(parts) >= 4:
                        org_id = parts[0]
                        country = parts[3]
                        org_country[org_id] = country

                elif mode == "asn":
                    if len(parts) >= 4:
                        asn = int(parts[0])
                        org_id = parts[3]
                        asn_to_org[asn] = org_id

        for asn, org_id in asn_to_org.items():
            country = org_country.get(org_id)
            if country:
                self.asn_to_country[asn] = country
