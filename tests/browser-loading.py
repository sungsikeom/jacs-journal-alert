#!/usr/bin/env python3
"""Isolated browser checks for the published, low-data Journal Pulse build.

Build first: python scripts/build_site.py --output diagnostics/loading-site
Run: python tests/browser-loading.py --site diagnostics/loading-site

All remote requests are intercepted. No production comments or profile state can
be changed by this test. Chromium uses fresh, temporary Playwright contexts.
"""

from __future__ import annotations

import argparse
import asyncio
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import shutil
import threading
import time
from urllib.parse import parse_qs, urlparse

from playwright.async_api import async_playwright, expect


PROFILE_ID = "00000000-0000-4000-8000-000000000101"
PROFILE_NAME = "loading-check"
HEADINGS = ["요약 및 설명", "문제, 그게 왜 문제인지", "해결방안", "결과", "결과에 대한 해석"]
EMPTY_STATE = {"read": {}, "interesting": {}, "notInteresting": {}, "saved": {}, "savedGroups": []}


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


class NetworkFixture:
    """Serve remote API fixtures, and selectively fail only local data GETs."""

    def __init__(self, origin: str):
        self.origin = origin
        self.requests: list[dict] = []
        self.unexpected_external: list[str] = []
        self.comment_rows: dict[str, list[dict]] = {}
        self.comments_fail = False
        self.profile_write_fail = False
        self.local_data_offline = False
        self.bootstrap_failures = 0
        self.comment_gate: asyncio.Event | None = None
        self.gate_request_count = 0
        self.old_profile_note = False

    async def route(self, route):
        request = route.request
        parsed = urlparse(request.url)
        record = {"url": request.url, "path": parsed.path, "method": request.method}
        self.requests.append(record)
        if request.url.startswith(self.origin + "/"):
            if "/data/" in parsed.path and self.local_data_offline:
                await route.abort("internetdisconnected")
            elif parsed.path.endswith("/data/bootstrap.json") and self.bootstrap_failures:
                self.bootstrap_failures -= 1
                await route.fulfill(status=503, content_type="application/json", body='{"error":"temporary fixture failure"}')
            else:
                await route.continue_()
            return
        if parsed.hostname == "journal-pulse-comments.sungsikeom886704.chatgpt.site":
            cors = {
                "Access-Control-Allow-Origin": self.origin,
                "Access-Control-Allow-Methods": "GET, POST, PUT, PATCH, DELETE, OPTIONS",
                "Access-Control-Allow-Headers": "Content-Type, X-Comment-Owner, X-Profile-Owner",
            }
            if request.method == "OPTIONS":
                await route.fulfill(status=204, headers=cors)
                return
            if parsed.path == "/api/comments":
                doi = parse_qs(parsed.query).get("doi", [""])[0].lower()
                record["doi"] = doi
                if request.method != "GET":
                    # This harness never sends writes to a real service.
                    await route.fulfill(status=503, headers=cors, content_type="application/json", body='{"error":"fixture rejected comment write"}')
                    return
                if not doi:
                    await route.fulfill(status=400, headers=cors, content_type="application/json", body='{"error":"unfiltered comments forbidden in this test"}')
                    return
                rows = list(self.comment_rows.get(doi, []))
                if self.comment_gate is not None:
                    self.gate_request_count += 1
                    gate = self.comment_gate
                    self.comment_gate = None
                    await gate.wait()
                    if self.old_profile_note:
                        rows = [{"id": "old-profile-fixture", "doi": doi, "author": "A000001", "text": "OLD_PROFILE_RESPONSE_MUST_NOT_APPEAR", "mine": True}]
                if self.comments_fail:
                    await route.fulfill(status=503, headers=cors, content_type="application/json", body='{"error":"fixture comments offline"}')
                else:
                    await route.fulfill(status=200, headers=cors, content_type="application/json", body=json.dumps({"comments": rows}, ensure_ascii=False))
                return
            if parsed.path == "/api/profile-state":
                if request.method != "GET" and self.profile_write_fail:
                    await route.fulfill(status=503, headers=cors, content_type="application/json", body='{"error":"fixture profile write failed"}')
                    return
                # The preseeded migration key normally makes this read-only.
                await route.fulfill(status=200, headers=cors, content_type="application/json", body=json.dumps({"state": EMPTY_STATE}))
                return
        self.unexpected_external.append(request.url)
        await route.abort("blockedbyclient")

    def paths(self):
        return [row["path"] for row in self.requests]

    def count(self, suffix, method="GET"):
        return sum(row["path"].endswith(suffix) and row["method"] == method for row in self.requests)


async def new_page(browser, origin, *, ai_review=True):
    context = await browser.new_context(viewport={"width": 1280, "height": 900})
    fixture = NetworkFixture(origin)
    await context.route("**/*", fixture.route)
    settings = {"review": ai_review, "interest": False}
    storage = {
        "journalPulseProfile:v1": {"id": PROFILE_ID, "name": PROFILE_NAME},
        f"journalPulseState:v1:{PROFILE_ID}": EMPTY_STATE,
        "journalPulseProfileIndex:v1": {PROFILE_NAME: PROFILE_ID},
        f"journalPulseAISettings:v1:{PROFILE_NAME}": settings,
        f"journalPulseProfileStateMigrated:v2:{PROFILE_ID}": "2026-12-13T00:00:00Z",
        f"journalPulseCommentsMigrated:v2:{PROFILE_ID}": "2026-12-13T00:00:00Z",
        f"journalPulseCommentOwnerMigrated:v3:{PROFILE_ID}": "2026-12-13T00:00:00Z",
    }
    await context.add_init_script("const values = " + json.dumps(storage, ensure_ascii=False) + ";\n" + """
      if (!sessionStorage.getItem('loading-fixture-initialized')) {
        for (const [key, value] of Object.entries(values))
          localStorage.setItem(key, typeof value === 'string' ? value : JSON.stringify(value));
        sessionStorage.setItem('loading-fixture-initialized', 'yes');
      }
    """)
    page = await context.new_page()
    page.on("dialog", lambda dialog: asyncio.create_task(dialog.accept()))
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    return context, page, fixture, errors


async def wait_cards(page, count=50):
    await expect(page.locator("#articles > .article")).to_have_count(count, timeout=25000)


async def wait_until(check, *, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return
        await asyncio.sleep(0.05)
    raise AssertionError("Timed out waiting for the expected network request")


def assert_clean(fixture, errors):
    assert not errors, f"Browser script errors: {errors}"
    assert not fixture.unexpected_external, f"Unexpected external requests: {fixture.unexpected_external}"
    assert not any(row.get("doi") == "" for row in fixture.requests if row["path"] == "/api/comments"), "An unfiltered comment request would download the entire comment database"


async def run_checks(site: Path, chromium: str, *, profile_race=False):
    bootstrap = json.loads((site / "data/bootstrap.json").read_text())
    catalog = json.loads((site / bootstrap["catalog"]["path"]).read_text())["articles"]
    summarized = json.loads((site / bootstrap["summaries"]["path"]).read_text())["articles"]
    assert summarized, "Expected at least one source-verified summary fixture from the actual build"
    latest_dois = {row["doi"] for row in bootstrap["articles"]}
    older = next(row for row in reversed(catalog) if row["doi"] not in latest_dois and row.get("published_date", "") >= "2026-01-01")
    ready = summarized[0]
    report = {"checks": [], "initial_json_decoded_bytes": None, "source_count": bootstrap["total_count"], "summary_count": len(summarized)}

    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(QuietHandler, directory=str(site)))
    origin = f"http://127.0.0.1:{server.server_port}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(executable_path=chromium, headless=True, args=["--no-sandbox"])
            try:
                # A: first paint is small, then intentional global search is complete.
                context, page, fixture, errors = await new_page(browser, origin)
                await page.goto(origin, wait_until="domcontentloaded")
                await wait_cards(page)
                paths = fixture.paths()
                assert "/data/articles.json" not in paths
                assert "/data/ai_reviews.json" not in paths
                assert not any(row["path"] == "/api/comments" for row in fixture.requests)
                assert "/" + bootstrap["catalog"]["path"] not in paths
                report["initial_json_decoded_bytes"] = await page.evaluate("performance.getEntriesByType('resource').filter(x => x.name.includes('/data/')).reduce((sum,x) => sum + x.decodedBodySize, 0)")
                assert report["initial_json_decoded_bytes"] < 750_000, "First entry unexpectedly downloaded a large data file"
                report["checks"].append("cold entry renders50 without full feeds or comments")
                await page.locator("#search").fill(older["doi"])
                await expect(page.locator("#articles > .article")).to_have_count(1, timeout=25000)
                await expect(page.locator("#articles")).to_contain_text(older["title"])
                assert "/" + bootstrap["catalog"]["path"] in fixture.paths()
                report["checks"].append("global DOI search includes articles outside bootstrap")
                assert_clean(fixture, errors)
                await context.close()

                # B: choosing a journal does not fetch the global catalog.
                context, page, fixture, errors = await new_page(browser, origin)
                await page.goto(origin, wait_until="domcontentloaded")
                await wait_cards(page)
                journal = "JCTC" if any(s["journal"] == "JCTC" for s in bootstrap["shards"]) else bootstrap["shards"][0]["journal"]
                button = page.locator(".journal-filter").filter(has_text=re.compile("^" + re.escape(journal) + "$"))
                group = button.locator("xpath=ancestor::details")
                if not await button.is_visible():
                    await group.locator("summary").click()
                await button.click()
                await expect(page.locator("#articles .article-journal").first).to_have_text(journal, timeout=25000)
                await expect(page.locator("#result-summary")).to_contain_text("편")
                assert "/" + bootstrap["catalog"]["path"] not in fixture.paths()
                assert any("/" + s["path"] in fixture.paths() for s in bootstrap["shards"] if s["journal"] == journal)
                report["checks"].append("journal selection fetches matching shards without global catalog")
                assert_clean(fixture, errors)
                await context.close()

                # C: summary details work independently; comments are per paper.
                context, page, fixture, errors = await new_page(browser, origin)
                fixture.comments_fail = True
                await page.goto(origin, wait_until="domcontentloaded")
                await wait_cards(page)
                await page.locator('[data-filter="summary"]').click()
                section = page.locator('.paper-summary[data-doi="' + ready["doi"] + '"]')
                await expect(section).to_be_visible(timeout=25000)
                await expect(section).to_contain_text(ready["summary"]["preview"])
                assert fixture.count("/" + ready["summary"]["path"]) == 0
                await section.locator("details.summary-details > summary").click()
                await expect(section.locator(".summary-detail-body h4")).to_have_count(5, timeout=15000)
                assert fixture.count("/" + ready["summary"]["path"]) == 1
                await section.locator("details.summary-details > summary").click()
                await section.locator("details.summary-details > summary").click()
                assert fixture.count("/" + ready["summary"]["path"]) == 1
                comment_button = page.locator('.comment-toggle[data-doi="' + ready["doi"] + '"]')
                await comment_button.click()
                await wait_until(lambda: any(row.get("doi") == ready["doi"] for row in fixture.requests))
                await expect(page.locator('.comments-retry[data-doi="' + ready["doi"] + '"]')).to_be_visible(timeout=15000)
                await expect(section).to_be_visible()
                report["checks"].append("verified summary survives comment outage; full review is lazy and cached")
                fixture.comments_fail = False
                fixture.comment_rows[ready["doi"]] = [
                    {"id": "manual-note", "doi": ready["doi"], "author": "A000002", "text": "MANUAL_NOTE_REMAINS_VISIBLE", "mine": False},
                    {"id": ready.get("ai", {}).get("comment_id", "ai-note"), "doi": ready["doi"], "author": "A000003", "kind": "ai-review", "text": "AI 생성 리뷰 · 검증된 초록 기반\n\n" + "\n\n".join(h + "\n기존 AI 리뷰입니다." for h in HEADINGS) + "\n\n출처: " + ready["summary"]["source_url"], "mine": False},
                ]
                await page.reload(wait_until="domcontentloaded")
                await wait_cards(page)
                await page.locator('[data-filter="summary"]').click()
                await expect(section).to_be_visible(timeout=25000)
                await page.locator('.comment-toggle[data-doi="' + ready["doi"] + '"]').click()
                await expect(page.locator("#articles")).to_contain_text("MANUAL_NOTE_REMAINS_VISIBLE", timeout=15000)
                await expect(section).to_be_visible()
                assert await page.locator(".ai-generated-comment").count() == 0, "AI review is duplicated as a comment and a summary"
                report["checks"].append("manual comment preserved without suppressing or duplicating summary")
                await page.set_viewport_size({"width": 390, "height": 844})
                await section.scroll_into_view_if_needed()
                await page.wait_for_function("document.documentElement.scrollWidth <= window.innerWidth")
                screenshot = Path(__file__).resolve().parents[1] / "diagnostics/loading-mobile.png"
                screenshot.parent.mkdir(parents=True, exist_ok=True)
                await page.screenshot(path=str(screenshot))
                report["mobile_screenshot"] = str(screenshot)
                report["checks"].append("390px mobile summary view has no horizontal overflow")
                await page.set_viewport_size({"width": 1280, "height": 900})
                # A failed write must stay a single write, even though GETs retry.
                fixture.profile_write_fail = True
                before = fixture.count("/api/profile-state", "PATCH")
                await page.locator("#articles .read-toggle").first.check()
                await wait_until(lambda: fixture.count("/api/profile-state", "PATCH") > before)
                await expect(page.locator("#articles .read-toggle").first).to_be_enabled(timeout=15000)
                await expect(page.locator("#articles .read-toggle").first).not_to_be_checked()
                await asyncio.sleep(0.4)
                assert fixture.count("/api/profile-state", "PATCH") - before == 1
                report["checks"].append("failed profile mutation is not retried")
                assert_clean(fixture, errors)
                await context.close()

                # D: saved opt-out remains effective even when summary rows exist.
                context, page, fixture, errors = await new_page(browser, origin, ai_review=False)
                await page.goto(origin, wait_until="domcontentloaded")
                await wait_cards(page)
                await page.locator('[data-filter="summary"]').click()
                await expect(page.locator("#articles > .article")).to_have_count(50, timeout=25000)
                await expect(page.locator("#ai-settings-button")).to_contain_text("OFF")
                assert await page.locator(".summary-details").count() == 0
                assert not any(row["path"].startswith("/data/summaries/") for row in fixture.requests)
                report["checks"].append("explicit review OFF is preserved")
                assert_clean(fixture, errors)
                await context.close()

                # E: transient bootstrap GET recovers, then offline data uses cache.
                context, page, fixture, errors = await new_page(browser, origin)
                fixture.bootstrap_failures = 1
                await page.goto(origin, wait_until="domcontentloaded")
                await wait_cards(page)
                assert fixture.count("/data/bootstrap.json") == 2
                report["checks"].append("transient bootstrap GET failure retries once")
                await page.wait_for_function("'caches' in window && caches.match(new URL('data/bootstrap.json', location.href).href).then(Boolean)")
                fixture.local_data_offline = True
                await page.reload(wait_until="domcontentloaded")
                await wait_cards(page)
                await expect(page.locator("#connection-message")).to_be_visible(timeout=25000)
                report["checks"].append("cached recent articles survive data connection failure")
                assert_clean(fixture, errors)
                await context.close()

                if profile_race:
                    # Optional stronger identity check: do not accept an old
                    # profile's delayed ownership response after a switch.
                    context, page, fixture, errors = await new_page(browser, origin)
                    await page.goto(origin, wait_until="domcontentloaded")
                    await wait_cards(page)
                    await page.locator('[data-filter="summary"]').click()
                    await expect(page.locator('.paper-summary[data-doi="' + ready["doi"] + '"]')).to_be_visible(timeout=25000)
                    gate = asyncio.Event()
                    fixture.comment_gate = gate
                    fixture.old_profile_note = True
                    await page.locator('.comment-toggle[data-doi="' + ready["doi"] + '"]').click()
                    await wait_until(lambda: fixture.gate_request_count == 1)
                    await page.locator("#profile-reset").click()
                    await page.locator("#profile-name").fill("loading-check-second-profile")
                    await page.locator("#profile-submit").click()
                    gate.set()
                    await asyncio.sleep(0.4)
                    await expect(page.locator("#articles")).not_to_contain_text("OLD_PROFILE_RESPONSE_MUST_NOT_APPEAR")
                    report["checks"].append("delayed previous-profile comments are ignored")
                    assert_clean(fixture, errors)
                    await context.close()
            finally:
                await browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site", type=Path, required=True)
    parser.add_argument("--chromium", default=shutil.which("chromium") or shutil.which("google-chrome"))
    parser.add_argument("--profile-race", action="store_true")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    if not args.chromium:
        parser.error("Specify an isolated Chromium executable with --chromium")
    report = asyncio.run(run_checks(args.site.resolve(), args.chromium, profile_race=args.profile_race))
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(text + "\n", encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
