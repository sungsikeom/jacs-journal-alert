"""Read-only Crossref gap audit; never substitutes for RSC official coverage."""
import json
from datetime import date
from pathlib import Path
from update_journals import crossref_fallback_articles

root = Path(__file__).resolve().parent.parent
payload = json.loads((root / "data" / "chemical_science_articles.json").read_text(encoding="utf-8"))
known = {a["doi"].lower() for a in payload["articles"]}
journal = {"key":"chemical-science","name":"Chemical Science","short_name":"Chem. Sci.","issn":"2041-6520"}
rows = crossref_fallback_articles(journal, payload["scope_start"], date.today().isoformat(), 200)
unique = {r["doi"].lower():r for r in rows}
missing = [r for doi,r in unique.items() if doi not in known]
print(f"RSC CROSSREF SUPPLEMENT: registered={len(unique)}, publisher_inventory={len(known)}, candidates={len(missing)}")
for row in missing:
    print("CANDIDATE", row.get("published_date"), row["doi"], row["title"])
print("READ-ONLY: Crossref candidates are not verified publisher omissions. Official filter still pending.")
