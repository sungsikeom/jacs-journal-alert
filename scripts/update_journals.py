#!/usr/bin/env python3
"""Fetch journal metadata published since the fixed site cutoff."""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
ARTICLES_PATH = DATA_DIR / "articles.json"
STATE_PATH = DATA_DIR / "seen_dois.json"
ISSUE_BODY_PATH = DATA_DIR / "new_articles.md"
SEOUL = timezone(timedelta(hours=9))
SCOPE_START = "2026-01-01"
JACS_SCOPE_START = "2025-01-01"
NATURE_CHEMISTRY_SCOPE_START = "2009-01-01"
SCOPE_VERSION = 7

# Wiley and RSC occasionally present a browser security page to the local
# Chrome collector.  Keep the official inventory as the authority, but use
# Crossref as a read-only supplement so a blocked collection does not freeze
# the journal on an old snapshot.  Existing publisher records always win.
CROSSREF_FALLBACK_KEYS = {
    "journal-of-computational-chemistry",
    "chemical-science",
}

# The Wiley browser collector has occasionally mixed a JCC page into the
# Angewandte inventory. Validate the DOI family before accepting a publisher
# record so one journal cannot overwrite another during global de-duplication.
PUBLISHER_DOI_PREFIXES = {
    "journal-of-computational-chemistry": ("10.1002/jcc.",),
    "angewandte": ("10.1002/anie.",),
}

JOURNALS = [
    {
        "key": "jacs",
        "name": "Journal of the American Chemical Society",
        "short_name": "JACS",
        "issn": "0002-7863",
    },
    {"key": "nature-communications", "name": "Nature Communications", "short_name": "Nat Commun", "issn": "2041-1723"},
    {"key": "nature-main", "name": "Nature", "short_name": "Nature", "issn": "1476-4687"},
    {"key": "nature-machine-intelligence", "name": "Nature Machine Intelligence", "short_name": "Nat Mach Intell", "issn": "2522-5839"},
    {"key": "nature-chemistry", "name": "Nature Chemistry", "short_name": "Nat Chem", "issn": "1755-4349"},
    {"key": "journal-of-computational-chemistry", "name": "Journal of Computational Chemistry", "short_name": "J. Comput. Chem.", "issn": "1096-987X"},
    {"key": "jctc", "name": "Journal of Chemical Theory and Computation", "short_name": "JCTC", "issn": "1549-9626"},
    {"key": "jcim", "name": "Journal of Chemical Information and Modeling", "short_name": "JCIM", "issn": "1549-9596"},
    {"key": "jpcl", "name": "The Journal of Physical Chemistry Letters", "short_name": "JPCL", "issn": "1948-7185"},
    {"key": "angewandte", "name": "Angewandte Chemie International Edition", "short_name": "Angew. Chem. Int. Ed.", "issn": "1521-3773"},
    {"key": "chemical-science", "name": "Chemical Science", "short_name": "Chem. Sci.", "issn": "2041-6520"},
]


def normalize_doi(value: str) -> str:
    value = value.strip().lower()
    for prefix in ("https://doi.org/", "http://doi.org/", "doi:"):
        if value.startswith(prefix):
            value = value[len(prefix) :]
    return value


def normalize_title(value: str) -> str:
    """Convert Crossref's occasional inline markup into a plain-text title."""
    value = html.unescape(value)
    value = re.sub(r"<[^>]+>", "", value)
    return " ".join(value.split()).strip()


def first_date(item: dict[str, Any]) -> str | None:
    for key in ("published-online", "published-print", "published", "issued"):
        parts = item.get(key, {}).get("date-parts", [])
        if parts and parts[0]:
            values = list(parts[0]) + [1, 1]
            try:
                return f"{int(values[0]):04d}-{int(values[1]):02d}-{int(values[2]):02d}"
            except (TypeError, ValueError):
                continue
    return None


def crossref_url(issn: str, start: str, end: str, rows: int, cursor: str) -> str:
    params = {
        "filter": f"from-pub-date:{start},until-pub-date:{end},type:journal-article",
        "select": "DOI,title,URL,published-online,published-print,published,issued,indexed",
        "rows": str(rows),
        "cursor": cursor,
        "mailto": os.environ.get("CROSSREF_MAILTO", "journal-alert@example.com"),
    }
    # Crossref rejects sort/order together with cursor pagination.  The
    # filtered result is still exhaustive; sorting is applied after merging.
    return f"https://api.crossref.org/journals/{issn}/works?{urllib.parse.urlencode(params)}"


def fetch_all_pages(issn: str, start: str, end: str, rows: int) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    cursor = "*"
    seen_pages: set[tuple[str, ...]] = set()
    while True:
        payload = fetch_json(crossref_url(issn, start, end, rows, cursor))
        message = payload.get("message", {})
        page = message.get("items", [])
        page_signature = tuple(normalize_doi(str(item.get("DOI", ""))) for item in page)
        if page_signature in seen_pages:
            raise RuntimeError("Crossref returned the same result page more than once")
        seen_pages.add(page_signature)
        items.extend(page)
        next_cursor = message.get("next-cursor")
        if len(page) < rows or not next_cursor:
            break
        cursor = str(next_cursor)
    return items


def fetch_json(url: str, attempts: int = 6) -> dict[str, Any]:
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": "JACSJournalAlert/1.0 (mailto:journal-alert@example.com)",
        },
    )
    for attempt in range(attempts):
        try:
            with urllib.request.urlopen(request, timeout=45) as response:
                return json.load(response)
        except urllib.error.HTTPError as exc:
            if exc.code != 429 and not 500 <= exc.code < 600:
                raise
            if attempt == attempts - 1:
                raise
            retry_after = exc.headers.get("Retry-After")
            try:
                delay = float(retry_after) if retry_after else 5 * (2**attempt)
            except ValueError:
                delay = 5 * (2**attempt)
            print(f"Crossref returned HTTP {exc.code}; retrying in {delay:g} seconds.")
            time.sleep(delay)
    raise RuntimeError("Crossref request retry loop ended unexpectedly")


def load_json(path: Path, fallback: Any) -> Any:
    if not path.exists():
        return fallback
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return fallback


def atomic_write(path: Path, payload: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(payload, encoding="utf-8")
    temporary.replace(path)


def article_from_item(item: dict[str, Any], journal: dict[str, str]) -> dict[str, Any] | None:
    doi = normalize_doi(str(item.get("DOI", "")))
    titles = item.get("title") or []
    title = normalize_title(str(titles[0])) if titles else ""
    if not doi or not title:
        return None
    indexed = item.get("indexed", {}).get("date-time")
    return {
        "doi": doi,
        "title": title,
        "journal": journal["name"],
        "journal_short": journal["short_name"],
        "published_date": first_date(item),
        "indexed_at": indexed,
        "url": f"https://doi.org/{urllib.parse.quote(doi, safe='/()')}",
    }


def crossref_fallback_articles(
    journal: dict[str, str], start: str, end: str, rows: int
) -> list[dict[str, Any]]:
    """Fetch a journal's Crossref records for gaps in a blocked inventory.

    This is deliberately a supplement rather than a replacement for the
    publisher inventory.  Crossref can contain front matter, so exclude only
    the obvious non-article records that the Wiley collector already filters.
    For RSC records that provide only a publication year, keep that year as
    the publication date and retain the Crossref indexed timestamp for NEW
    detection and diagnostics.
    """

    items = fetch_all_pages(journal["issn"], start, end, rows)
    articles: list[dict[str, Any]] = []
    for item in items:
        article = article_from_item(item, journal)
        if not article:
            continue
        title = article["title"].strip()
        if journal["key"] == "journal-of-computational-chemistry" and re.fullmatch(
            r"issue information", title, flags=re.IGNORECASE
        ):
            continue
        if journal["key"] == "chemical-science" and re.fullmatch(
            r"(?:inside|outside)\s+(?:front|back)\s+cover|frontispiece",
            title,
            flags=re.IGNORECASE,
        ):
            continue
        article["sources"] = ["crossref-fallback"]
        parts = item.get("published-online", {}).get("date-parts", [])
        if journal["key"] == "chemical-science" and parts and parts[0] and len(parts[0]) < 3:
            article["date_note"] = "Crossref 등록 연도(정확한 날짜 미등록)"
        articles.append(article)
    return articles


def deduplicate(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_doi: dict[str, dict[str, Any]] = {}
    for item in items:
        by_doi[item["doi"]] = item

    def sort_date(item: dict[str, Any]) -> str:
        if item.get("date_note") and item.get("indexed_at"):
            return str(item["indexed_at"])[:10]
        return str(item.get("published_date") or "")

    return sorted(
        by_doi.values(),
        key=lambda x: (sort_date(x), x.get("indexed_at") or "", x["doi"]),
        reverse=True,
    )


def issue_markdown(new_articles: list[dict[str, Any]], checked_at: str) -> str:
    lines = [f"## 신규 논문 {len(new_articles)}편", "", f"확인 시각: {checked_at}", ""]
    for article in new_articles:
        lines.extend(
            [
                f"### {article['title']}",
                "",
                f"DOI: [{article['doi']}]({article['url']})",
                "",
            ]
        )
    return "\n".join(lines).rstrip() + "\n"


def load_acs_articles(path: Path) -> dict[str, dict[str, Any]]:
    payload = load_json(path, {})
    acs_scope_start = payload.get("scope_start")
    if acs_scope_start not in {SCOPE_START, JACS_SCOPE_START}:
        raise ValueError(f"ACS scope_start must be {JACS_SCOPE_START} (or {SCOPE_START} during migration)")
    articles = payload.get("articles")
    if not isinstance(articles, list) or len(articles) < 1000:
        raise ValueError("ACS file is missing or contains implausibly few articles")
    by_doi: dict[str, dict[str, Any]] = {}
    for item in articles:
        doi = normalize_doi(str(item.get("doi", "")))
        if not doi.startswith("10.1021/jacs."):
            continue
        published_date = item.get("published_date")
        if published_date and published_date < acs_scope_start:
            continue
        by_doi[doi] = {
            "doi": doi,
            "title": str(item.get("title") or "").strip(),
            "journal": JOURNALS[0]["name"],
            "journal_short": JOURNALS[0]["short_name"],
            "published_date": published_date,
            "indexed_at": None,
            "url": f"https://doi.org/{urllib.parse.quote(doi, safe='/()')}",
            "sources": ["acs"],
        }
    if len(by_doi) < 1000:
        raise ValueError("ACS DOI validation left implausibly few articles")
    return by_doi


def load_science_articles(path: Path) -> dict[str, dict[str, Any]]:
    payload = load_json(path, {})
    if payload.get("scope_start") != SCOPE_START:
        raise ValueError(f"Science scope_start must be {SCOPE_START}")
    articles = payload.get("articles")
    if not isinstance(articles, list) or len(articles) < 50:
        raise ValueError("Science file is missing or contains implausibly few articles")
    by_doi: dict[str, dict[str, Any]] = {}
    for item in articles:
        doi = normalize_doi(str(item.get("doi", "")))
        published_date = item.get("published_date")
        if not doi.startswith("10.1126/science.") or not published_date or published_date < SCOPE_START:
            continue
        by_doi[doi] = {
            "doi": doi,
            "title": normalize_title(str(item.get("title") or doi)),
            "journal": "Science",
            "journal_short": "Science",
            "published_date": published_date,
            "indexed_at": None,
            "url": f"https://doi.org/{urllib.parse.quote(doi, safe='/()')}",
            "article_type": "Research Article",
            "sources": ["science"],
        }
    if len(by_doi) < 50:
        raise ValueError("Science DOI validation left implausibly few articles")
    return by_doi


def merge_acs_and_crossref(
    acs_by_doi: dict[str, dict[str, Any]], crossref_articles: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    crossref_by_doi = {article["doi"]: article for article in crossref_articles}
    merged: list[dict[str, Any]] = []
    for doi, acs_article in acs_by_doi.items():
        crossref = crossref_by_doi.get(doi)
        if crossref:
            article = {**acs_article, **crossref, "sources": ["acs", "crossref"]}
            if not article.get("published_date"):
                article["published_date"] = acs_article.get("published_date")
            if not article.get("title"):
                article["title"] = acs_article.get("title") or doi
        else:
            article = {**acs_article}
            if not article.get("title"):
                article["title"] = doi
        merged.append(article)
    for doi, crossref in crossref_by_doi.items():
        if doi not in acs_by_doi:
            merged.append({**crossref, "sources": ["crossref"]})
    return deduplicate(merged)


def load_publisher_articles(path: Path, journal: dict[str, str], minimum: int = 10) -> dict[str, dict[str, Any]]:
    payload = load_json(path, {})
    expected_scope_start = NATURE_CHEMISTRY_SCOPE_START if journal["key"] == "nature-chemistry" else SCOPE_START
    allowed_scope_starts = {expected_scope_start, SCOPE_START} if journal["key"] == "nature-chemistry" else {expected_scope_start}
    if payload.get("scope_start") not in allowed_scope_starts:
        raise ValueError(f"{journal['short_name']} scope_start must be {expected_scope_start}")
    articles = payload.get("articles")
    if not isinstance(articles, list) or len(articles) < minimum:
        raise ValueError(f"{journal['short_name']} inventory contains implausibly few articles")
    by_doi: dict[str, dict[str, Any]] = {}
    allowed_prefixes = PUBLISHER_DOI_PREFIXES.get(journal["key"])
    for item in articles:
        doi = normalize_doi(str(item.get("doi", "")))
        published_date = item.get("published_date")
        if not doi or not published_date or published_date < expected_scope_start:
            continue
        if allowed_prefixes and not doi.startswith(allowed_prefixes):
            continue
        # Preserve historical records in the source inventory, but publish only
        # eligible Nature Communications research articles after reconciliation.
        if journal["key"] == "nature-communications" and item.get("research_article") is False:
            continue
        by_doi[doi] = {
            "doi": doi,
            "title": normalize_title(str(item.get("title") or doi)),
            "journal": journal["name"],
            "journal_short": journal["short_name"],
            "published_date": published_date,
            "indexed_at": None,
            "url": f"https://doi.org/{urllib.parse.quote(doi, safe='/()')}",
            "sources": ["publisher"],
        }
        if journal["key"] == "nature-communications" and item.get("article_type"):
            by_doi[doi]["article_type"] = item["article_type"]
        if journal["key"] == "chemical-science":
            for field in ("date_source", "online_published_date", "issue_date", "first_collected_at"):
                if field in item:
                    by_doi[doi][field] = item[field]
            if item.get("date_source") == "rsc-issue":
                by_doi[doi]["date_note"] = "Issue 발행일 (온라인 발행일 미확인)"
            elif published_date.endswith("-01-01") and not item.get("date_source"):
                by_doi[doi]["date_note"] = "기존 연도 기록 (정확한 날짜 미확인)"
    if len(by_doi) < minimum:
        raise ValueError(f"{journal['short_name']} DOI validation left implausibly few articles")
    return by_doi


def apply_publisher_authority(
    articles: list[dict[str, Any]], inventory: dict[str, dict[str, Any]], journal: dict[str, str]
) -> list[dict[str, Any]]:
    kept = [article for article in articles if article.get("journal_short") != journal["short_name"]]
    kept.extend(inventory.values())
    return deduplicate(kept)


def merge_publisher_baseline(
    articles: list[dict[str, Any]], inventory: dict[str, dict[str, Any]]
) -> list[dict[str, Any]]:
    """Keep the saved publisher inventory and append newly indexed records."""
    return deduplicate([*articles, *inventory.values()])


def recent_publication_articles(
    fetched: list[dict[str, Any]], today: date
) -> list[dict[str, Any]]:
    """Show papers published yesterday or today in the site's NEW view."""
    yesterday = (today - timedelta(days=1)).isoformat()
    today_text = today.isoformat()
    return [
        article
        for article in fetched
        if yesterday
        <= str(
            datetime.fromisoformat(article["first_collected_at"].replace("Z", "+00:00")).astimezone(SEOUL).date().isoformat()
            if article.get("first_collected_at") and article.get("journal") == "Chemical Science"
            else article.get("indexed_at", "")[:10]
            if article.get("date_note") and article.get("indexed_at")
            else article.get("published_date") or ""
        )
        <= today_text
    ]


CORE_JOURNAL_GROUPS = {
    "JACS": ("ACS", "Chemistry"),
    "JCTC": ("ACS", "Computational chemistry"),
    "JCIM": ("ACS", "Computational chemistry"),
    "JPCL": ("ACS", "Physics"),
    "Science": ("AAAS", "Multidisciplinary"),
    "Nature": ("Springer Nature", "Multidisciplinary"),
    "Nat Commun": ("Springer Nature", "Multidisciplinary"),
    "Nat Mach Intell": ("Springer Nature", "Machine learning"),
    "Nat Chem": ("Springer Nature", "Chemistry"),
    "J. Comput. Chem.": ("Wiley", "Computational chemistry"),
    "Angew. Chem. Int. Ed.": ("Wiley", "Chemistry"),
    "Chem. Sci.": ("RSC", "Chemistry"),
}


def journal_groups(articles: list[dict[str, Any]]) -> dict[str, dict[str, str]]:
    groups = {
        name: {"publisher": publisher, "category": category}
        for name, (publisher, category) in CORE_JOURNAL_GROUPS.items()
    }
    for journal in load_json(DATA_DIR / "expansion_journals.json", []):
        groups[journal["short_name"]] = {
            "publisher": journal["publisher"],
            "category": journal["category"],
        }
    return {
        name: groups[name]
        for name in sorted({article["journal_short"] for article in articles})
        if name in groups
    }


def update(
    fixture: Path | None,
    rows: int,
    acs_file: Path | None,
    science_file: Path | None,
    publisher_files: dict[str, Path],
    preserve_issue_body: bool = False,
) -> int:
    checked_at = datetime.now(SEOUL).isoformat(timespec="seconds")
    today = datetime.now(SEOUL).date()
    scope_start = SCOPE_START
    scope_end = today.isoformat()
    old_state = load_json(STATE_PATH, {})
    initialized = (
        bool(old_state.get("initialized"))
        and old_state.get("scope_start") == scope_start
        and old_state.get("scope_version") == SCOPE_VERSION
    )
    seen = {normalize_doi(value) for value in old_state.get("seen_dois", [])}
    journals_by_key = {journal["key"]: journal for journal in JOURNALS}
    official_only = bool(acs_file and science_file and len(publisher_files) >= 4)
    if official_only:
        fetched = [*load_acs_articles(acs_file).values(), *load_science_articles(science_file).values()]
        for key, inventory_path in publisher_files.items():
            journal = journals_by_key[key]
            inventory = load_publisher_articles(inventory_path, journal)
            fetched.extend(inventory.values())
            if key in CROSSREF_FALLBACK_KEYS:
                try:
                    fallback = crossref_fallback_articles(journal, SCOPE_START, scope_end, rows)
                    missing = [article for article in fallback if article["doi"] not in inventory]
                    fetched.extend(missing)
                    print(
                        f"Crossref fallback {journal['short_name']}: "
                        f"{len(fallback)} fetched, {len(missing)} missing DOI(s) added."
                    )
                except (urllib.error.URLError, TimeoutError, ValueError, RuntimeError) as exc:
                    print(
                        f"Crossref fallback {journal['short_name']} unavailable; "
                        f"keeping publisher inventory: {exc}",
                        file=sys.stderr,
                    )
        fetched = deduplicate(fetched)
        source_mode = "publisher-only"
        existing_dois = {article["doi"] for article in fetched}
        # Officially collected rows take priority. Previously displayed records
        # remain available while each publisher's archive is being reconciled.
        for filename in ("expansion_publisher_articles.json", "expansion_articles.json"):
            expansion_path = DATA_DIR / filename
            if not expansion_path.exists():
                continue
            expansion = load_json(expansion_path, {})
            if expansion.get("scope_start") != "2026-01-01":
                raise ValueError(f"Invalid expansion publication scope: {filename}")
            for inventory in expansion["journals"].values():
                for article in inventory:
                    doi = article["doi"]
                    published = article["published_date"]
                    if doi not in existing_dois and "2026-01-01" <= published <= min("2026-12-31", scope_end):
                        fetched.append(article)
                        existing_dois.add(doi)
            source_mode = "publisher-with-expansion"
        fetched = deduplicate(fetched)
    else:
        fetched = []
        fixture_payload = load_json(fixture, {}) if fixture else None
        for journal in JOURNALS:
            items = (
                fixture_payload.get("message", {}).get("items", [])
                if fixture_payload is not None
                else fetch_all_pages(journal["issn"], scope_start, scope_end, rows)
            )
            for item in items:
                article = article_from_item(item, journal)
                if article and article["published_date"] and scope_start <= article["published_date"] <= scope_end:
                    fetched.append(article)
        fetched = deduplicate(fetched)
        source_mode = "crossref-transition"
        if acs_file:
            fetched = merge_acs_and_crossref(load_acs_articles(acs_file), fetched)
        if science_file:
            fetched = deduplicate([*fetched, *load_science_articles(science_file).values()])
        for key, inventory_path in publisher_files.items():
            fetched = apply_publisher_authority(
                fetched, load_publisher_articles(inventory_path, journals_by_key[key]), journals_by_key[key]
            )
    unseen_articles = [article for article in fetched if article["doi"] not in seen] if initialized else []
    detected_new_articles = recent_publication_articles(unseen_articles, today)
    display_new_articles = recent_publication_articles(fetched, today)
    new_dois = {article["doi"] for article in fetched}
    combined_seen = sorted((seen | new_dois) if initialized else new_dois)
    output = {
        "checked_at": checked_at,
        "journal_count": len({article["journal"] for article in fetched}),
        "new_count": len(display_new_articles),
        "total_count": len(fetched),
        "baseline_initialized": not initialized,
        "scope_start": scope_start,
        "journal_scope_starts": {"JACS": JACS_SCOPE_START, "Nat Chem": NATURE_CHEMISTRY_SCOPE_START},
        "scope_end": scope_end,
        "source_mode": source_mode,
        "journal_groups": journal_groups(fetched),
        "articles": fetched,
        "new_dois": [article["doi"] for article in display_new_articles],
    }
    state = {
        "initialized": True,
        "scope_version": SCOPE_VERSION,
        "scope_start": scope_start,
        "checked_at": checked_at,
        "seen_dois": combined_seen,
    }

    atomic_write(ARTICLES_PATH, json.dumps(output, ensure_ascii=False, indent=2) + "\n")
    atomic_write(STATE_PATH, json.dumps(state, ensure_ascii=False, indent=2) + "\n")
    if not preserve_issue_body:
        atomic_write(
            ISSUE_BODY_PATH,
            issue_markdown(detected_new_articles, checked_at) if detected_new_articles else "",
        )

    github_output = os.environ.get("GITHUB_OUTPUT")
    if github_output:
        with open(github_output, "a", encoding="utf-8") as handle:
            handle.write(f"new_count={len(detected_new_articles)}\n")
            handle.write(f"checked_date={datetime.now(SEOUL).date().isoformat()}\n")
    print(
        f"Checked {len(fetched)} records published from {scope_start} through {scope_end}; "
        f"found {len(detected_new_articles)} new DOI(s)."
    )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--fixture", type=Path, help="Use a local Crossref response for testing")
    parser.add_argument("--rows", type=int, default=1000)
    parser.add_argument("--acs-file", type=Path, help="Use an ACS DOI inventory as the inclusion authority")
    parser.add_argument("--science-file", type=Path, help="Include a verified Science Research Article inventory")
    parser.add_argument("--nature-file", type=Path, help="Use the Nature Communications Research Articles inventory")
    parser.add_argument("--nature-main-file", type=Path, help="Use the Nature Research Articles inventory")
    parser.add_argument("--nature-machine-intelligence-file", type=Path, help="Use the Nature Machine Intelligence Research Articles inventory")
    parser.add_argument("--nature-chemistry-file", type=Path, help="Use the Nature Chemistry Research Articles inventory")
    parser.add_argument("--jctc-file", type=Path, help="Use the ACS JCTC search inventory")
    parser.add_argument("--jcim-file", type=Path, help="Use the ACS JCIM search inventory")
    parser.add_argument("--jpcl-file", type=Path, help="Use the ACS JPCL search inventory")
    parser.add_argument("--jcc-file", type=Path, help="Use the Wiley Journal of Computational Chemistry inventory")
    parser.add_argument("--angew-file", type=Path, help="Use the Wiley Angewandte inventory")
    parser.add_argument("--chemical-science-file", type=Path, help="Use the RSC Chemical Science inventory")
    parser.add_argument(
        "--preserve-issue-body",
        action="store_true",
        help="Do not rewrite data/new_articles.md during a manual inventory merge",
    )
    args = parser.parse_args()
    try:
        publisher_files = {
            key: path
            for key, path in {
                "nature-communications": args.nature_file,
                "nature-main": args.nature_main_file,
                "nature-machine-intelligence": args.nature_machine_intelligence_file,
                "nature-chemistry": args.nature_chemistry_file,
                "jctc": args.jctc_file,
                "jcim": args.jcim_file,
                "jpcl": args.jpcl_file,
                "journal-of-computational-chemistry": args.jcc_file,
                "angewandte": args.angew_file,
                "chemical-science": args.chemical_science_file,
            }.items()
            if path is not None
        }
        return update(
            args.fixture,
            args.rows,
            args.acs_file,
            args.science_file,
            publisher_files,
            preserve_issue_body=args.preserve_issue_body,
        )
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        print(f"Update failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
