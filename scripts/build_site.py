"""Build small, cacheable public feeds without changing the source inventories.

Only public metadata and existing source-verified summaries are projected into the
browser feeds. This builder performs no network requests or model calls. The full
inventories remain available for the publication gate and older clients.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import datetime as dt
import hashlib
import json
from pathlib import Path
import re
import shutil
import tempfile
from typing import Any

from abstract_sources import allowed, matches_title
import summarize_notices as notices


ROOT = Path(__file__).resolve().parents[1]
VERSION = 1
HEADINGS = (
    "요약 및 설명", "문제, 그게 왜 문제인지", "해결방안", "결과", "결과에 대한 해석",
)
SOURCE_METADATA = (
    "checked_at", "journal_count", "total_count", "new_count", "new_dois",
    "baseline_initialized", "scope_start", "scope_end", "journal_scope_starts",
    "source_mode", "journal_groups",
)
ARTICLE_FIELDS = ("doi", "title", "journal_short", "published_date", "url")


def read(path: Path, default: Any = None) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else default


def encoded(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")


def doi_key(value: Any) -> str:
    return str(value or "").strip().lower()


def write_asset(destination: Path, prefix: str, value: dict, count: int) -> dict:
    content = encoded(value)
    digest = hashlib.sha256(content).hexdigest()
    relative = f"data/{prefix}.{digest[:24]}.json"
    path = destination / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return {"path": relative, "count": count, "bytes": len(content), "sha256": digest}


def valid_summary(entry: Any, article: dict, *, separate: bool) -> bool:
    """Check recorded source verification; this is not scientific peer review."""
    if not isinstance(entry, dict):
        return False
    if entry.get("basis") == notices.BASIS:
        return separate and notices.valid_entry(entry, article)
    if entry.get("generated_by") == notices.GENERATOR or any(
        field in entry for field in ("notice_type", "original_doi", "source_sha256")
    ):
        return False
    if separate:
        if entry.get("status") != "source_verified" or entry.get("generated_by") != "journal-pulse-summary-v1":
            return False
        if not isinstance(entry.get("title"), str) or not matches_title(entry["title"], article["title"]):
            return False
    elif entry.get("publication_status") != "verified_published" or entry.get("generated_by") != "journal-pulse-ai-v2":
        return False
    review = entry.get("review")
    if not isinstance(review, dict) or set(review) != set(HEADINGS):
        return False
    if any(not isinstance(review[h], str) or not review[h].strip() or len(review[h]) > 4000 for h in HEADINGS):
        return False
    source = entry.get("source_url")
    try:
        valid_source = isinstance(source, str) and allowed(source)
    except ValueError:
        valid_source = False
    if not valid_source:
        return False
    if not isinstance(entry.get("source_kind"), str) or not entry["source_kind"].strip():
        return False
    if not re.fullmatch(r"[0-9a-fA-F]{64}", str(entry.get("abstract_sha256", ""))):
        return False
    if not isinstance(entry.get("verified_at"), str) or not entry["verified_at"].strip():
        return False
    try:
        verified_at = dt.datetime.fromisoformat(entry["verified_at"].replace("Z", "+00:00"))
        if verified_at.tzinfo is None:
            return False
    except ValueError:
        return False
    if entry.get("basis", "abstract") != "abstract":
        return False
    return True


def summary_detail(article: dict, entry: dict) -> dict:
    notice = entry.get("basis") == notices.BASIS
    headings = notices.headings_for(entry) if notice else HEADINGS
    fields = (
        "source_url", "source_kind", "generated_by", "reviewed_at", "verified_at",
    ) + (("notice_type", "original_doi", "source_sha256") if notice else ("abstract_sha256", "abstract_quality"))
    return {
        "version": VERSION,
        "doi": article["doi"],
        "title": article["title"],
        "review": {heading: entry["review"][heading] for heading in headings},
        "basis": notices.BASIS if notice else "abstract",
        "status": "source_verified",
        **({"headings": list(headings)} if notice else {}),
        **{field: entry[field] for field in fields if entry.get(field)},
    }


def sort_key(article: dict) -> tuple[str, str]:
    date = article.get("indexed_at", "")[:10] if article.get("date_note") and article.get("indexed_at") else article.get("published_date", "")
    return str(date), str(article.get("doi", ""))


def in_scope(article: dict, payload: dict) -> bool:
    cutoff = payload.get("journal_scope_starts", {}).get(article.get("journal_short"), payload.get("scope_start", "2026-01-01"))
    date = str(article.get("published_date", ""))
    return bool(date and date >= cutoff and (not payload.get("scope_end") or date <= payload["scope_end"]))


def compact_run(value: Any) -> dict | None:
    if not isinstance(value, dict):
        return None
    result = {key: value[key] for key in ("at", "checked", "reviews", "pending", "verified_published", "verified_recovered") if key in value}
    result["failed_count"] = len(value.get("failed", [])) if isinstance(value.get("failed"), list) else int(value.get("failed_count", 0) or 0)
    return result


def create_feeds(root: Path, destination: Path, initial_count: int) -> dict:
    data = root / "data"
    payload = read(data / "articles.json")
    if not isinstance(payload, dict) or not isinstance(payload.get("articles"), list):
        raise ValueError("articles.json must contain an article inventory")
    feed = read(data / "ai_reviews.json", {"version": 1, "items": {}})
    summaries = read(data / "paper_summaries.json", {"version": 1, "items": {}})
    state = read(data / "review-state.json", {})
    if not isinstance(feed, dict) or not isinstance(summaries, dict) or feed.get("version") != 1 or summaries.get("version") != 1:
        raise ValueError("summary feeds must use version 1")
    if not isinstance(feed.get("items"), dict) or not isinstance(summaries.get("items"), dict):
        raise ValueError("summary feeds must contain DOI-keyed items")
    old_items = {doi_key(key): value for key, value in feed["items"].items()}
    new_items = {doi_key(key): value for key, value in summaries["items"].items()}
    pending = {doi_key(key) for key in state.get("pending", {})}
    rows = []
    seen = set()
    invalid_summaries = 0
    for original in payload["articles"]:
        if not isinstance(original, dict) or any(not isinstance(original.get(key), str) or not original[key] for key in ARTICLE_FIELDS):
            raise ValueError("article is missing a required browser field")
        key = doi_key(original["doi"])
        if key in seen:
            raise ValueError(f"duplicate article DOI: {key}")
        seen.add(key)
        row = {field: original[field] for field in ARTICLE_FIELDS}
        if original.get("date_note"):
            row.update({field: original[field] for field in ("date_note", "date_source", "indexed_at") if original.get(field)})
        old_entry = old_items.get(key, {})
        if isinstance(old_entry, dict) and isinstance(old_entry.get("interesting"), bool):
            row["ai"] = {
                "interesting": old_entry["interesting"],
                "categories": [value for value in old_entry.get("categories", []) if isinstance(value, str)],
            }
            if old_entry.get("comment_id"):
                row["ai"]["comment_id"] = old_entry["comment_id"]
        new_entry = new_items.get(key)
        entry = new_entry if valid_summary(new_entry, original, separate=True) else None
        if entry is None and valid_summary(old_entry, original, separate=False):
            entry = old_entry
        if entry:
            detail = summary_detail(original, entry)
            asset = write_asset(destination, "summaries/review", detail, 1)
            notice = detail["basis"] == notices.BASIS
            row["summary"] = {
                "preview": entry["review"][detail.get("headings", HEADINGS)[0]][:400],
                "source_url": entry["source_url"],
                "source_kind": entry["source_kind"],
                "path": asset["path"],
                "basis": detail["basis"],
                **({"notice_type": entry["notice_type"], "headings": detail["headings"],
                    **({"original_doi": entry["original_doi"]} if entry.get("original_doi") else {})} if notice else {}),
            }
            row["summary_status"] = "ready"
        else:
            if (isinstance(old_entry, dict) and old_entry.get("review")) or (isinstance(new_entry, dict) and new_entry.get("review")):
                invalid_summaries += 1
            row["summary_status"] = "pending" if key in pending else "unavailable"
        rows.append(row)
    rows.sort(key=sort_key, reverse=True)
    visible = [row for row in rows if in_scope(row, payload)]
    summary_rows = [row for row in rows if row["summary_status"] == "ready"]
    catalog = write_asset(destination, "catalog", {"version": VERSION, "articles": rows}, len(rows))
    summarized = write_asset(destination, "summarized", {"version": VERSION, "articles": summary_rows}, len(summary_rows))
    groups = defaultdict(list)
    for row in rows:
        groups[(row["journal_short"], row["published_date"][:4])].append(row)
    shards = []
    for (journal, year), group in sorted(groups.items()):
        asset = write_asset(destination, "catalogs/part", {"version": VERSION, "articles": group}, len(group))
        shards.append({"journal": journal, "year": year, **asset})
    current_ids = {entry["comment_id"] for entry in old_items.values() if isinstance(entry, dict) and isinstance(entry.get("comment_id"), str)}
    legacy_ids = {value for value in feed.get("legacy_comment_ids", []) if isinstance(value, str)}
    comment_ids = write_asset(destination, "ai-comment-ids", {"version": VERSION, "ids": sorted(current_ids | legacy_ids)}, len(current_ids | legacy_ids))
    bootstrap = {
        **{key: payload[key] for key in SOURCE_METADATA if key in payload},
        "version": VERSION,
        "articles": visible[:initial_count],
        "journal_counts": dict(sorted(Counter(row["journal_short"] for row in visible).items())),
        "years": sorted({row["published_date"][:4] for row in visible if re.fullmatch(r"20\d{2}", row["published_date"][:4])}, reverse=True),
        "catalog": catalog,
        "shards": shards,
        "summaries": summarized,
        "review_meta": {
            "items": sum(key in seen for key in old_items),
            "reviews": len(summary_rows),
            "summary_count": len(summary_rows),
            "pending": sum(row["summary_status"] == "pending" for row in rows),
            "invalid_summaries": invalid_summaries,
            "last_run": compact_run(feed.get("last_run")),
            "summary_last_run": compact_run(summaries.get("last_run")),
            "legacy_comment_ids": sorted(legacy_ids - current_ids),
            "comment_ids": comment_ids,
        },
    }
    (destination / "data/bootstrap.json").write_bytes(encoded(bootstrap))
    return bootstrap


def build(root: Path = ROOT, output: Path | None = None, *, initial_count: int = 100) -> dict:
    root = root.resolve()
    output = (output or root / "_site").resolve()
    protected = [root / name for name in ("data", "scripts", "tests", "extension", ".github", ".git")]
    if output == root or output in root.parents or any(output == path or path in output.parents for path in protected):
        raise ValueError("site output must not replace source files or inventories")
    if not 1 <= initial_count <= 500:
        raise ValueError("initial_count must be between 1 and 500")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="journal-pulse-site-", dir=output.parent) as temporary:
        staging = Path(temporary) / "site"
        staging.mkdir()
        for name in ("index.html", "styles.css", "app.js", "ai-policy.js"):
            shutil.copyfile(root / name, staging / name)
        if (root / "data-client.js").exists():
            shutil.copyfile(root / "data-client.js", staging / "data-client.js")
        elif "data-client.js" in (root / "index.html").read_text(encoding="utf-8"):
            raise ValueError("index.html references missing data-client.js")
        bootstrap = create_feeds(root, staging, initial_count)
        # Keep these byte-for-byte for the publication gate and existing clients.
        shutil.copyfile(root / "data/articles.json", staging / "data/articles.json")
        if (root / "data/ai_reviews.json").exists():
            shutil.copyfile(root / "data/ai_reviews.json", staging / "data/ai_reviews.json")
        previous = Path(temporary) / "previous"
        if output.exists():
            output.rename(previous)
        try:
            staging.rename(output)
        except BaseException:
            if previous.exists():
                previous.rename(output)
            raise
    return bootstrap


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--initial-count", type=int, default=100)
    args = parser.parse_args()
    bootstrap = build(args.root, args.output, initial_count=args.initial_count)
    print(json.dumps({
        "articles": bootstrap["catalog"]["count"],
        "initial_articles": len(bootstrap["articles"]),
        "bootstrap_bytes": len(encoded(bootstrap)),
        "catalog_bytes": bootstrap["catalog"]["bytes"],
        "summary_count": bootstrap["review_meta"]["summary_count"],
        "shards": len(bootstrap["shards"]),
    }))


if __name__ == "__main__":
    main()
