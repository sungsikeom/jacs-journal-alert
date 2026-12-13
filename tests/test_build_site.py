"""Public-feed boundaries and loading-size checks for the static-site builder."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import build_site as builder
import summarize_notices as notices


def article(doi="10.1021/jacs.example", *, title="Exact title: α, β & CO₂", journal="JACS", date="2026-12-13"):
    return {
        "doi": doi, "title": title, "journal_short": journal,
        "journal": "Original full journal name", "published_date": date,
        "indexed_at": "2026-12-13T01:02:03Z", "url": "https://doi.org/" + doi,
        "sources": ["publisher", "crossref"],
    }


def review(row, *, separate=False, text="연구진은 계산 방법을 비교했습니다. 구체적인 수치는 원문 초록을 확인해야 합니다."):
    value = {
        "review": {heading: text for heading in builder.HEADINGS},
        "interesting": False, "categories": [],
        "source_url": "https://api.crossref.org/works/" + row["doi"],
        "source_kind": "crossref", "abstract_sha256": "a" * 64,
        "reviewed_at": "2026-12-13T06:00:00+09:00", "verified_at": "2026-12-13T06:01:00+09:00",
        "generated_by": "journal-pulse-ai-v2", "publication_status": "verified_published",
        "comment_id": "existing-ai-comment", "abstract": "PRIVATE FULL ABSTRACT MUST NOT BE EXPORTED",
    }
    if separate:
        value.update(title=row["title"], generated_by="journal-pulse-summary-v1", status="source_verified", basis="abstract")
        value.pop("publication_status")
    return value


def notice(row, *, notice_type="correction", source_kind="pmc", original_doi="10.1021/acs.jcim.5c00123"):
    return {
        "title": row["title"], "review": {heading: "공개된 원문에서 확인한 내용을 설명합니다." for heading in notices.headings_for(notice_type)},
        "basis": notices.BASIS, "generated_by": notices.GENERATOR, "status": "source_verified",
        "notice_type": notice_type, "source_kind": source_kind, "source_sha256": "b" * 64,
        "source_url": ("https://pmc.ncbi.nlm.nih.gov/articles/PMC12345678/" if source_kind == "pmc"
                       else "https://pubs.acs.org/doi/" + row["doi"]),
        **({"original_doi": original_doi} if original_doi is not None else {}),
        "verified_at": "2026-12-13T06:00:00+09:00", "reviewed_at": "2026-12-13T06:01:00+09:00",
    }


class BuildSite(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.root = self.base / "repo"
        self.output = self.base / "site"
        (self.root / "data").mkdir(parents=True)
        for name in ("index.html", "styles.css", "app.js", "ai-policy.js", "data-client.js"):
            (self.root / name).write_text("/* shell fixture */", encoding="utf-8")

    def tearDown(self):
        self.temp.cleanup()

    def write(self, filename, value):
        (self.root / "data" / filename).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")

    def fixtures(self, rows, reviews=None, summaries=None, pending=None):
        payload = {
            "articles": rows, "total_count": len(rows), "new_count": 1,
            "new_dois": [rows[0]["doi"]] if rows else [],
            "checked_at": "2026-12-13T07:30:00+09:00", "scope_start": "2026-01-01",
            "scope_end": "2026-12-13", "journal_scope_starts": {"JACS": "2025-01-01", "Nat Chem": "2009-01-01"},
            "journal_count": len({row["journal_short"] for row in rows}),
            "journal_groups": {row["journal_short"]: {"publisher": "Publisher", "category": "Chemistry"} for row in rows},
        }
        self.write("articles.json", payload)
        self.write("ai_reviews.json", {"version": 1, "items": reviews or {}, "legacy_comment_ids": ["existing-ai-comment", "legacy-only"], "last_run": {"at": "2026-12-13", "reviews": 1, "pending": 1, "failed": [{"reason": "not public diagnostic " * 1000}]}})
        self.write("paper_summaries.json", {"version": 1, "items": summaries or {}})
        self.write("review-state.json", {"pending": pending or {}})
        self.write("abstract_cache.json", {"private": "PRIVATE FULL ABSTRACT MUST NOT BE EXPORTED"})
        return payload

    def asset(self, descriptor):
        path = self.output / descriptor["path"]
        content = path.read_bytes()
        self.assertEqual(len(content), descriptor["bytes"])
        self.assertEqual(hashlib.sha256(content).hexdigest(), descriptor["sha256"])
        self.assertTrue(descriptor["path"].startswith("data/"))
        self.assertFalse(".." in Path(descriptor["path"]).parts)
        return json.loads(content)

    def test_exact_inventory_and_metadata_are_preserved(self):
        rows = [article(), article("10.1038/nchem.old", journal="Nat Chem", date="2009-04-01"), article("10.1021/jacs.2025", date="2025-12-31")]
        original = self.fixtures(rows)
        source_bytes = (self.root / "data/articles.json").read_bytes()
        bootstrap = builder.build(self.root, self.output)
        catalog = self.asset(bootstrap["catalog"])["articles"]
        self.assertEqual({row["doi"] for row in catalog}, {row["doi"] for row in rows})
        for row in catalog:
            source = next(item for item in rows if item["doi"] == row["doi"])
            for key in builder.ARTICLE_FIELDS:
                self.assertEqual(row[key], source[key])
            self.assertNotIn("sources", row)
            self.assertNotIn("journal", row)
        for key in builder.SOURCE_METADATA:
            if key in original:
                self.assertEqual(bootstrap[key], original[key])
        self.assertIn("2009", bootstrap["years"])
        self.assertEqual((self.output / "data/articles.json").read_bytes(), source_bytes)
        self.assertEqual((self.root / "data/articles.json").read_bytes(), source_bytes)
        self.assertEqual((self.output / "data/ai_reviews.json").read_bytes(), (self.root / "data/ai_reviews.json").read_bytes())

    def test_verified_summary_without_classification_is_exported(self):
        row = article()
        fresh = review(row, separate=True)
        fresh["review"][builder.HEADINGS[0]] = "논문에서 확인한 설명입니다. " * 70
        self.fixtures([row], summaries={row["doi"]: fresh})
        bootstrap = builder.build(self.root, self.output)
        shown = bootstrap["articles"][0]
        self.assertNotIn("ai", shown)
        self.assertEqual(shown["summary_status"], "ready")
        self.assertEqual(shown["summary"]["preview"], fresh["review"][builder.HEADINGS[0]][:400])
        detail = json.loads((self.output / shown["summary"]["path"]).read_text())
        self.assertEqual(detail["review"], fresh["review"])
        self.assertEqual(detail["source_url"], fresh["source_url"])
        self.assertEqual(detail["status"], "source_verified")
        self.assertNotIn("abstract", detail)
        self.assertFalse((self.output / "data/abstract_cache.json").exists())
        self.assertEqual(self.asset(bootstrap["summaries"])["articles"], [shown])

    def test_untrusted_source_missing_provenance_and_wrong_title_are_rejected(self):
        cases = [
            {"source_url": "javascript:alert(1)"},
            {"source_url": "https://api.crossref.org.attacker.example/works/1"},
            {"source_url": "https://user:password@api.crossref.org/works/1"},
            {"source_url": "https://["},
            {"abstract_sha256": "not-a-hash"},
            {"verified_at": ""},
            {"verified_at": "not-a-date"},
            {"verified_at": "2026-12-13T06:00:00"},
            {"status": "generated"},
            {"title": "Completely unrelated biological review"},
            {"review": {"요약 및 설명": "다른 항목이 빠졌습니다."}},
        ]
        for change in cases:
            with self.subTest(change=change):
                row = article()
                self.fixtures([row], summaries={row["doi"]: {**review(row, separate=True), **change}})
                bootstrap = builder.build(self.root, self.output)
                self.assertEqual(bootstrap["articles"][0]["summary_status"], "unavailable")
                self.assertNotIn("summary", bootstrap["articles"][0])
                self.assertEqual(bootstrap["summaries"]["count"], 0)

    def test_bad_new_summary_keeps_verified_existing_review_and_manual_interest_unchanged(self):
        row = article()
        original = review(row)
        candidate = review(row, separate=True)
        candidate["title"] = "This title does not match"
        self.fixtures([row], reviews={row["doi"]: original}, summaries={row["doi"]: candidate})
        bootstrap = builder.build(self.root, self.output)
        shown = bootstrap["articles"][0]
        self.assertEqual(shown["summary_status"], "ready")
        self.assertIs(shown["ai"]["interesting"], False)
        self.assertEqual(shown["ai"]["comment_id"], original["comment_id"])
        self.assertEqual(bootstrap["review_meta"]["legacy_comment_ids"], ["legacy-only"])
        self.assertEqual(self.asset(bootstrap["review_meta"]["comment_ids"])["ids"], ["existing-ai-comment", "legacy-only"])

    def test_notice_is_explicit_in_catalog_and_detail_without_changing_classification(self):
        row = article("10.1021/acs.jcim.6c00231", title="Correction to Electronic Structure Predictions", journal="JCIM")
        fresh = notice(row)
        classification = {"interesting": True, "categories": ["분자동역학"], "comment_id": "existing-ai-comment"}
        self.fixtures([row], summaries={row["doi"]: fresh}, reviews={row["doi"]: classification})
        original = (self.root / "data/ai_reviews.json").read_bytes()
        bootstrap = builder.build(self.root, self.output)
        shown = self.asset(bootstrap["catalog"])["articles"][0]
        self.assertEqual(shown["summary_status"], "ready")
        self.assertEqual(shown["ai"], classification)
        self.assertEqual((self.root / "data/ai_reviews.json").read_bytes(), original)
        self.assertEqual(shown["summary"]["basis"], notices.BASIS)
        self.assertEqual(shown["summary"]["headings"], list(notices.HEADINGS))
        self.assertEqual(shown["summary"]["original_doi"], fresh["original_doi"])
        self.assertEqual(shown["summary"]["preview"], fresh["review"][notices.HEADINGS[0]])
        detail = json.loads((self.output / shown["summary"]["path"]).read_text())
        self.assertEqual(detail["review"], fresh["review"])
        self.assertEqual(detail["headings"], list(notices.HEADINGS))
        self.assertEqual(detail["basis"], notices.BASIS)
        self.assertEqual(detail["source_sha256"], fresh["source_sha256"])
        self.assertEqual(detail["original_doi"], fresh["original_doi"])
        self.assertEqual(detail["notice_type"], "correction")
        for private in ("abstract", "abstract_sha256", "source_body", "source_text", "body"):
            self.assertNotIn(private, detail)
            self.assertNotIn(private, shown["summary"])
        self.assertFalse(builder.valid_summary(fresh, row, separate=False))

    def test_notice_invalid_provenance_cannot_be_exported_as_notice_or_abstract(self):
        row = article("10.1021/acs.jcim.6c00231", title="Correction to Electronic Structure Predictions", journal="JCIM")
        cases = [
            {"source_url": "https://pmc.ncbi.nlm.nih.gov.attacker.example/articles/PMC12345678/"},
            {"source_url": "https://pmc.ncbi.nlm.nih.gov/articles/PMC12345678"},
            {"source_sha256": "invalid-hash"}, {"source_kind": "crossref"},
            {"notice_type": "editorial"}, {"basis": "abstract"}, {"basis": None},
            {"original_doi": row["doi"]}, {"abstract_sha256": "a" * 64},
            {"source_body": "PRIVATE NOTICE TEXT MUST NOT BE EXPORTED"},
            {"basis": "abstract", "generated_by": "journal-pulse-summary-v1",
             "review": review(row)["review"], "abstract_sha256": "a" * 64},
        ]
        for changes in cases:
            with self.subTest(changes=changes):
                self.fixtures([row], summaries={row["doi"]: {**notice(row), **changes}})
                bootstrap = builder.build(self.root, self.output)
                self.assertEqual(bootstrap["articles"][0]["summary_status"], "unavailable")
                self.assertNotIn("summary", bootstrap["articles"][0])
                self.assertEqual(bootstrap["summaries"]["count"], 0)

    def test_each_publisher_fulltext_type_uses_its_shared_headings_without_inventing_a_target(self):
        for index, kind in enumerate(("correction", "retraction", "editorial", "reply")):
            with self.subTest(notice_type=kind):
                row = article(f"10.1021/acs.jcim.6c0023{index}", title=kind.title() + " about Electronic Structure Predictions", journal="JCIM")
                fresh = notice(row, notice_type=kind, source_kind="publisher", original_doi=None)
                self.fixtures([row], summaries={row["doi"]: fresh})
                bootstrap = builder.build(self.root, self.output)
                shown = bootstrap["articles"][0]["summary"]
                detail = json.loads((self.output / shown["path"]).read_text())
                self.assertEqual(shown["basis"], notices.BASIS)
                self.assertEqual(shown["notice_type"], kind)
                self.assertEqual(shown["headings"], list(notices.headings_for(kind)))
                self.assertEqual(shown["preview"], fresh["review"][notices.headings_for(kind)[0]])
                self.assertEqual(shown["source_url"], fresh["source_url"])
                self.assertEqual(detail["headings"], shown["headings"])
                self.assertEqual(detail["review"], fresh["review"])
                self.assertEqual(detail["source_kind"], "publisher")
                self.assertNotIn("original_doi", shown)
                self.assertNotIn("original_doi", detail)
                self.assertNotIn("abstract_sha256", detail)

    def test_publisher_fulltext_rejects_unknown_type_wrong_headings_bounds_and_source_identity(self):
        row = article("10.1021/acs.jcim.6c00231", title="Editorial about Electronic Structure Predictions", journal="JCIM")
        fresh = notice(row, notice_type="editorial", source_kind="publisher", original_doi=None)
        cases = [
            {"notice_type": "news"},
            {"review": notice(row)["review"]},
            {"review": {**fresh["review"], notices.headings_for("editorial")[0]: "가" * 2001}},
            {"source_url": "https://pubs.acs.org/doi/10.1021/acs.jcim.6c99999"},
            {"source_url": "https://pubs.acs.org.attacker.example/doi/" + row["doi"]},
        ]
        for changes in cases:
            with self.subTest(changes=changes):
                self.fixtures([row], summaries={row["doi"]: {**fresh, **changes}})
                bootstrap = builder.build(self.root, self.output)
                self.assertEqual(bootstrap["articles"][0]["summary_status"], "unavailable")
                self.assertNotIn("summary", bootstrap["articles"][0])

    def test_pending_does_not_invent_a_summary(self):
        row = article()
        self.fixtures([row], pending={row["doi"]: {"stage": "abstract_verified", "private_error": "not exposed"}})
        bootstrap = builder.build(self.root, self.output)
        self.assertEqual(bootstrap["articles"][0]["summary_status"], "pending")
        self.assertNotIn("summary", bootstrap["articles"][0])
        self.assertEqual(bootstrap["review_meta"]["pending"], 1)
        self.assertNotIn("failed", bootstrap["review_meta"]["last_run"])
        self.assertEqual(bootstrap["review_meta"]["last_run"]["failed_count"], 1)

    def test_initial_data_is_bounded_and_shards_cover_full_inventory(self):
        rows = [article(f"10.1021/jacs.{i:05d}") for i in range(2000)]
        rows += [article("10.1038/nchem.old", journal="Nat Chem", date="2009-04-01")]
        self.fixtures(rows)
        bootstrap = builder.build(self.root, self.output)
        self.assertEqual(len(bootstrap["articles"]), 100)
        self.assertLess(len(builder.encoded(bootstrap)), 80_000)
        shard_rows = [row for shard in bootstrap["shards"] for row in self.asset(shard)["articles"]]
        self.assertEqual(len(shard_rows), len(rows))
        self.assertEqual({row["doi"] for row in shard_rows}, {row["doi"] for row in rows})
        for shard in bootstrap["shards"]:
            self.assertTrue(all(row["journal_short"] == shard["journal"] and row["published_date"][:4] == shard["year"] for row in self.asset(shard)["articles"]))
        self.assertTrue((self.output / "data-client.js").exists())

    def test_build_is_deterministic_and_failed_build_keeps_previous_site(self):
        self.fixtures([article()])
        first = builder.build(self.root, self.output)
        before = {str(path.relative_to(self.output)): path.read_bytes() for path in self.output.rglob("*") if path.is_file()}
        self.assertEqual(first, builder.build(self.root, self.output))
        self.assertEqual(before, {str(path.relative_to(self.output)): path.read_bytes() for path in self.output.rglob("*") if path.is_file()})
        self.write("articles.json", {"articles": [article(), article()]})
        with self.assertRaisesRegex(ValueError, "duplicate"):
            builder.build(self.root, self.output)
        self.assertEqual(before, {str(path.relative_to(self.output)): path.read_bytes() for path in self.output.rglob("*") if path.is_file()})

    def test_source_directory_cannot_be_replaced(self):
        self.fixtures([article()])
        for output in (self.root, self.root.parent, self.root / "data", self.root / "scripts"):
            with self.subTest(output=output), self.assertRaises(ValueError):
                builder.build(self.root, output)


if __name__ == "__main__":
    unittest.main()
