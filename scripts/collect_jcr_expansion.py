"""Build a separate 2026 Crossref inventory for the JCR expansion."""
import json
from datetime import date
import re
from pathlib import Path
import sys
from datetime import datetime
import tempfile
from update_journals import SEOUL, ROOT, fetch_all_pages, article_from_item, crossref_url, fetch_json

SCOPE_START = "2026-01-01"
CATALOG = ROOT / "data" / "expansion_journals.json"
INVENTORY = ROOT / "data" / "expansion_articles.json"

def collect(journal, end):
    rows = 1000
    first = fetch_json(crossref_url(journal["issn"], SCOPE_START, end, rows, "*"))["message"]
    total = first["total-results"]
    raw = first["items"] if total <= rows else fetch_all_pages(journal["issn"], SCOPE_START, end, rows)
    if len({item["DOI"].lower() for item in raw}) != total:
        raise ValueError(f"{journal['name']}: Crossref result count changed or pages were incomplete")
    records = {}
    for item in raw:
        row = article_from_item(item, journal)
        date = row and row["published_date"]
        if date and SCOPE_START <= date <= end and not re.match(
            r"^(?:author correction|publisher correction|correction|corrigendum|erratum|retraction|editorial|issue information)(?:\s*[:.–—-]|$)",
            row["title"], re.IGNORECASE
        ):
            row["sources"] = ["crossref-expansion"]
            records[row["doi"]] = row
    return records

def main():
    catalog = json.loads(CATALOG.read_text(encoding="utf-8"))
    if len({journal["issn"] for journal in catalog}) != len(catalog):
        raise ValueError("Duplicate expansion ISSNs")
    old = json.loads(INVENTORY.read_text(encoding="utf-8")) if INVENTORY.exists() else {"journals": {}}
    saved = old["journals"]
    end = min("2026-12-31", datetime.now(SEOUL).date().isoformat())
    selected = set(sys.argv[1:])
    for journal in catalog:
        key = journal["key"]
        if selected and key not in selected:
            continue
        try:
            fresh = collect(journal, end)
            prior = {row["doi"]: row for row in saved.get(key, [])}
            prior.update(fresh)
            saved[key] = sorted(prior.values(), key=lambda row: (row["published_date"], row["doi"]), reverse=True)
            print(f"{key}: {len(saved[key])} rows, {len(fresh)} retrieved", flush=True)
        except Exception as error:
            print(f"{key}: collection failed ({error}); retained prior records", file=sys.stderr, flush=True)
            continue
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=INVENTORY.parent, delete=False) as file:
            json.dump({"scope_start": SCOPE_START, "scope_end": end, "journals": saved}, file, ensure_ascii=False, separators=(",", ":"))
            file.write("\n")
        Path(file.name).replace(INVENTORY)
    missing = {row["key"] for row in catalog if not selected or row["key"] in selected} - saved.keys()
    if missing:
        print("No inventory for: " + ", ".join(sorted(missing)), file=sys.stderr)
        return 1
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
