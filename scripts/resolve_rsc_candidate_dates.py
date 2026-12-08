"""Resolve RSC audit candidate dates using publisher evidence and exact Crossref online dates.

Read-only by default. --merge adds only exact, in-scope dated candidates and repairs
legacy January 1 placeholders; no issue date or year-only date is substituted.
"""
import argparse
import json
import re
from datetime import date, datetime, timezone
from pathlib import Path
from update_journals import fetch_all_pages, atomic_write

ROOT = Path(__file__).resolve().parent.parent
DOI = re.compile(r"10\.1039/[a-z]\dsc\d+[a-z]$", re.I)
def exact_date(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return None
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        return None

def online_date(item):
    parts = item.get("published-online", {}).get("date-parts", [])
    if not parts or len(parts[0]) != 3 or not all(type(n) is int for n in parts[0]):
        return None
    try:
        return date(*parts[0]).isoformat()
    except ValueError:
        return None

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("audit", type=Path)
    parser.add_argument("--merge", action="store_true")
    args = parser.parse_args()
    audit = json.loads(args.audit.read_text(encoding="utf-8-sig"))
    if not str(audit.get("status", "")).startswith("issue-date-plus-three-issues"):
        raise ValueError("Expected completed RSC issue audit")
    output = ROOT / "data" / "chemical_science_articles.json"
    raw = output.read_text(encoding="utf-8")
    inv = json.loads(raw)
    known = {a["doi"].lower(): a for a in inv["articles"]}
    if len(known) != len(inv["articles"]) or len(known) != inv["article_count"]:
        raise ValueError("Invalid inventory count or duplicate DOI")
    candidates = {}
    for a in audit["candidates"]:
        doi = a["doi"].lower()
        if not DOI.fullmatch(doi) or not isinstance(a.get("title"), str) or not a["title"].strip() or doi in candidates:
            raise ValueError("Invalid or duplicate candidate: " + doi)
        if a.get("published_date") and not exact_date(a["published_date"]):
            raise ValueError("Invalid publisher date: " + doi)
        candidates[doi] = a
    if len(candidates) != audit["exactDateCandidates"] + audit["unresolvedDateCandidates"]:
        raise ValueError("Candidate count mismatch")
    # Use the entire journal's bulk Crossref dataset rather than individual DOI calls.
    print("Crossref exact online date lookup (bulk; no invented dates)", flush=True)
    start = inv["scope_start"]
    today = date.today().isoformat()
    records = fetch_all_pages("2041-6520", start, today, 200)
    indexed = {}
    for item in records:
        doi = str(item.get("DOI", "")).lower()
        issns = item.get("ISSN", [])
        if DOI.fullmatch(doi) and ("2041-6520" in issns or "2041-6539" in issns):
            d = online_date(item)
            if d:
                indexed.setdefault(doi, set()).add(d)
    resolved, unresolved, conflicts, outside = [], [], [], []
    for doi, a in candidates.items():
        publisher = exact_date(a.get("published_date"))
        dates = indexed.get(doi, set())
        crossref = next(iter(dates)) if len(dates) == 1 else None
        if publisher and dates and dates != {publisher}:
            conflicts.append({"doi": doi, "publisher": publisher, "crossref": sorted(dates)})
        if not publisher and len(dates) > 1:
            unresolved.append({**a, "reason": "conflicting Crossref dates"})
            continue
        d = publisher or crossref
        if not d:
            unresolved.append({**a, "reason": "exact online date unavailable"})
            continue
        if not start <= d <= today:
            outside.append({**a, "published_date": d})
            continue
        resolved.append({**a, "published_date": d, "date_source": "rsc-online" if publisher else "crossref-published-online"})
    additions = [a for a in resolved if a["doi"] not in known]
    repairs = [a for a in resolved if a["doi"] in known and
               (not exact_date(known[a["doi"]].get("published_date")) or
                known[a["doi"]]["published_date"].endswith("-01-01")) and
               a["published_date"] != known[a["doi"]].get("published_date")]
    report = {
        "status": "date-resolution; full coverage not certified", "audit": str(args.audit),
        "existing": len(known), "candidates": len(candidates),
        "publisher_exact": sum(a["date_source"] == "rsc-online" for a in resolved),
        "crossref_exact": sum(a["date_source"] == "crossref-published-online" for a in resolved),
        "new_addable": len(additions), "existing_date_repairs": len(repairs),
        "unresolved": len(unresolved), "unresolved_new": sum(a["doi"] not in known for a in unresolved),
        "outside_scope": len(outside), "conflicts": conflicts,
        "resolved_rows": resolved, "unresolved_rows": unresolved, "outside_rows": outside,
    }
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    report_path = ROOT / "diagnostics" / ("rsc-date-resolution-" + stamp + ".json")
    atomic_write(report_path, json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    for k in ["existing", "candidates", "publisher_exact", "crossref_exact", "new_addable", "existing_date_repairs", "unresolved", "unresolved_new", "outside_scope"]:
        print(f"{k}: {report[k]}")
    print("publisher/Crossref date disagreements:", len(conflicts))
    print("REPORT:", report_path)
    if not args.merge:
        print("READ-ONLY: inventory unchanged.")
        return
    if output.read_text(encoding="utf-8") != raw:
        raise RuntimeError("Inventory changed during resolution")
    if not additions and not repairs:
        print("Nothing to merge.")
        return
    backup = output.with_name(output.name + ".before-date-recovery-" + stamp + ".bak")
    with backup.open("x", encoding="utf-8") as f:
        f.write(raw)
    for a in additions:
        known[a["doi"]] = {"doi": a["doi"], "title": a["title"], "published_date": a["published_date"],
                           "date_source": a["date_source"], "issue_date": a.get("issue_date"),
                           "url": "https://doi.org/" + a["doi"]}
    for a in repairs:
        row = known[a["doi"]]
        row.update(published_date=a["published_date"], date_source=a["date_source"])
        if a.get("issue_date"):
            row["issue_date"] = a["issue_date"]
    inv["articles"] = sorted(known.values(), key=lambda a: (a.get("published_date") or "", a["doi"]), reverse=True)
    inv["article_count"] = len(known)
    inv["last_partial_recovery"] = {"recovered_at": datetime.now(timezone.utc).isoformat(),
                                    "added": len(additions), "repaired_dates": len(repairs),
                                    "report": report_path.name, "full_audit_verified": False}
    atomic_write(output, json.dumps(inv, ensure_ascii=False, indent=2) + "\n")
    print("MERGED:", len(known), "articles; last successful collection timestamp preserved.")
    print("BACKUP:", backup)

if __name__ == "__main__":
    main()
