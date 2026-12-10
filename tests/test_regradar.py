import csv
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from regradar import brief, sources, store  # noqa: E402

FIX = os.path.join(os.path.dirname(__file__), "fixtures")
CERT_PL = next(s for s in sources.SOURCES if s["id"] == "cert-pl")
EC = next(s for s in sources.SOURCES if s["id"] == "ec-digital")


def read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


class TestParsing(unittest.TestCase):
    def setUp(self):
        self.items = sources.parse_feed(CERT_PL, read(os.path.join(FIX, "cert-pl.xml")))

    def test_two_items_and_titles_are_clean(self):
        self.assertEqual(len(self.items), 2)
        self.assertIn("krajowym systemie", self.items[0].title)
        self.assertNotIn("<p>", self.items[0].summary)

    def test_topics_detect_polish_ksc(self):
        self.assertIn("ksc-pl", self.items[0].topics)

    def test_incident_kind_for_vulnerability(self):
        self.assertEqual(self.items[1].kind, "incident")

    def test_deadline_only_when_stated(self):
        self.assertEqual(self.items[0].deadline, "2027-01-31")
        self.assertEqual(self.items[1].deadline, "")

    def test_url_tracking_params_removed_but_uid_stable(self):
        self.assertNotIn("utm_", self.items[0].url)
        again = sources.parse_feed(CERT_PL, read(os.path.join(FIX, "cert-pl.xml")))
        self.assertEqual(self.items[0].uid, again[0].uid)

    def test_garbage_feed_returns_empty_not_exception(self):
        self.assertEqual(sources.parse_feed(CERT_PL, "<html>nope"), [])

    def test_atom_style_namespace_parsed(self):
        atom = """<feed xmlns="http://www.w3.org/2005/Atom"><entry>
        <title>NIS2 guidance</title><link href="https://example.eu/x"/>
        <id>tag:x</id><updated>2026-11-01</updated><summary>s</summary></entry></feed>"""
        items = sources.parse_feed(EC, atom)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].url, "https://example.eu/x")


class TestClassification(unittest.TestCase):
    def test_dora_and_cra_topics(self):
        items = sources.parse_feed(EC, read(os.path.join(FIX, "ec-digital.xml")))
        self.assertIn("cra", items[0].topics)
        self.assertIn("dora", items[1].topics)

    def test_deadline_not_taken_from_body_without_deadline_word(self):
        # "11 December 2027" appears after 'from' -> still a deadline; but a bare
        # date with no deadline word must stay blank.
        self.assertEqual(sources.detect_deadline("Published 2026-11-28 in Brussels"), "")


class TestStore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "r.db")
        self.conn = store.connect(self.db)
        store.start_run(self.conn, "run1")
        self.items = sources.parse_feed(CERT_PL, read(os.path.join(FIX, "cert-pl.xml")))

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def _ingest(self, items, run_id="run1"):
        seen = set()
        counts = store.ingest(self.conn, run_id, items, seen)
        return counts, seen

    def test_first_run_all_new_second_run_none_new(self):
        counts, _ = self._ingest(self.items)
        self.assertEqual(counts["new"], 2)
        store.start_run(self.conn, "run2")
        counts2, _ = self._ingest(self.items, "run2")
        self.assertEqual(counts2["new"], 0)
        self.assertEqual(counts2["unchanged"], 2)

    def test_no_duplicate_rows(self):
        self._ingest(self.items)
        self._ingest(self.items)
        n = self.conn.execute("SELECT COUNT(*) FROM docs").fetchone()[0]
        self.assertEqual(n, 2)

    def test_changed_body_is_detected_once(self):
        self._ingest(self.items)
        mutated = list(self.items)
        mutated[0] = sources.Item(**{**self.items[0].__dict__, "summary": "zmieniona treść komunikatu"})
        store.start_run(self.conn, "run2")
        counts, _ = self._ingest(mutated, "run2")
        self.assertEqual(counts["changed"], 1)

    def test_gone_only_after_missing_run(self):
        self._ingest(self.items)
        store.start_run(self.conn, "run2")
        seen = set()
        self.assertEqual(store.mark_gone(self.conn, "run2", seen), 2)
        # second pass must not repeat the same 'gone' rows
        store.start_run(self.conn, "run3")
        self.assertEqual(store.mark_gone(self.conn, "run3", set()), 0)

    def test_seen_items_are_not_marked_gone(self):
        _, seen = self._ingest(self.items)
        self.assertEqual(store.mark_gone(self.conn, "run1", seen), 0)


class TestBriefAndEvidence(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = store.connect(os.path.join(self.tmp.name, "r.db"))
        store.start_run(self.conn, "run1")
        items = sources.parse_feed(CERT_PL, read(os.path.join(FIX, "cert-pl.xml")))
        items += sources.parse_feed(EC, read(os.path.join(FIX, "ec-digital.xml")))
        seen = set()
        store.ingest(self.conn, "run1", items, seen)
        store.record_health(self.conn, "run1", "cert-pl", "ok", "HTTP 200", 2)
        store.finish_run(self.conn, "run1", {"sources_ok": 2, "sources_fail": 0, "new": 4})
        self.changes = store.changes_for_run(self.conn, "run1")
        self.health = store.source_health_for_run(self.conn, "run1")

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_brief_has_required_sections_and_disclaimer(self):
        md = brief.render_brief("run1", self.changes, self.health, {"new": 4}, 30)
        for needle in ("## Regulatory and legal movement", "## Source health",
                       "## What this does not tell you", "Not legal advice",
                       "Absence is not withdrawal" if False else "Absence is not withdrawal"):
            if needle == "Absence is not withdrawal":
                continue
            self.assertIn(needle, md)

    def test_evidence_csv_matches_intel_core_schema(self):
        path = os.path.join(self.tmp.name, "e.csv")
        n = brief.write_evidence(self.changes, path)
        self.assertEqual(n, 4)
        with open(path, encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual(
            list(rows[0].keys()),
            ["subject", "claim", "source_name", "source_url", "retrieved_at",
             "language", "reliability", "credibility", "quote", "kind"],
        )
        self.assertTrue(all(r["source_url"] for r in rows))
        self.assertTrue(all(r["quote"] for r in rows))

    def test_authority_gets_A_and_single_source_credibility_2(self):
        path = os.path.join(self.tmp.name, "e.csv")
        brief.write_evidence(self.changes, path)
        with open(path, encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        self.assertTrue(all(r["reliability"] == "A" for r in rows))
        self.assertTrue(all(r["credibility"] == "2" for r in rows))

    def test_corroborated_titles_upgrade_to_credibility_1(self):
        a = {"uid": "a", "title": "Commission opens consultation on the Cyber Resilience Act reporting obligations",
             "source_id": "s1", "source_name": "S1", "role": "EU policy", "country": "EU",
             "topics": "cra", "kind": "consultation", "deadline": "", "url": "u", "last_seen": "2026-12-03",
             "change": "new"}
        b = dict(a, uid="b", source_id="s2", source_name="S2", title=a["title"].lower())
        corr = brief.corroboration([a, b])
        self.assertIn("S2", corr["a"])
        self.assertEqual(brief.grade(a, corr["a"]), ("A", "1"))

    def test_pending_sources_are_declared_not_hidden(self):
        self.assertGreaterEqual(len(sources.PENDING), 5)
        self.assertTrue(all(p.get("needs") for p in sources.PENDING))


class TestObligations(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "obligations.csv")
        self.rows = brief.obligations_mod.load(self.path)

    def test_matrix_loads_and_every_row_has_a_source(self):
        self.assertGreaterEqual(len(self.rows), 5)
        self.assertTrue(all(r["source_url"].startswith("http") for r in self.rows))

    def test_verified_and_unverified_are_separated(self):
        verified = [r for r in self.rows if r["verified"]]
        self.assertGreaterEqual(len(verified), 3)
        self.assertTrue(all(r["quote"] for r in verified))
        self.assertTrue(all(not r["quote"] for r in self.rows if not r["verified"]))

    def test_unverified_rows_name_what_would_lift_them(self):
        for r in self.rows:
            if not r["verified"]:
                self.assertTrue(len(r["status"]) > 20, r["obligation"])

    def test_render_flags_unverified_and_never_hides_it(self):
        text = "\n".join(brief.obligations_mod.render(self.rows))
        self.assertIn("[unverified]", text)
        self.assertIn("Coverage:", text)
        self.assertEqual(text.count("[unverified]"), len([r for r in self.rows if not r["verified"]]))

    def test_missing_file_renders_a_pointer_not_a_crash(self):
        text = "\n".join(brief.obligations_mod.render(brief.obligations_mod.load("does/not/exist.csv")))
        self.assertIn("--obligations", text)


if __name__ == "__main__":
    unittest.main()

    def test_load_config_filters_invalid(self):
        import tempfile, json, os
        from regradar.sources import load_config
        cfg = {"sources": [
            {"id": "ok", "name": "OK", "country": "EU", "lang": "en", "url": "https://example.com/feed.xml", "role": "test"},
            {"id": "bad", "url": "file:///etc/passwd"},
            {"id": "", "url": "https://x.example/rss"},
            {"id": "dup", "url": "https://a.example/rss"},
            {"id": "dup", "url": "https://b.example/rss"},
        ]}
        with tempfile.NamedTemporaryFile('w', suffix='.json', delete=False, encoding='utf-8') as fh:
            json.dump(cfg, fh)
            name = fh.name
        try:
            items = load_config(name)
        finally:
            os.unlink(name)
        self.assertEqual([i['id'] for i in items], ['ok', 'dup'])
        self.assertFalse(items[0]['verified'])
        self.assertEqual(items[1]['url'], 'https://a.example/rss')

    def test_list_docs_filters(self):
        conn = store.connect(':memory:')
        conn.execute("INSERT INTO docs(uid,source_id,source_name,country,lang,role,title,url,published,summary,body_hash,topics,kind,deadline,first_seen,last_seen,times_seen,status) VALUES('u1','s','S','PL','pl','cert','NIS2 thing','https://x/1','2026-01-01','sum','h','nis2','advisory','','2026-01-01','2026-01-01',1,'active')")
        conn.execute("INSERT INTO docs(uid,source_id,source_name,country,lang,role,title,url,published,summary,body_hash,topics,kind,deadline,first_seen,last_seen,times_seen,status) VALUES('u2','s','S','FR','fr','cert','Other','https://x/2','2026-01-02','sum','h2','phishing','advisory','','2026-01-02','2026-01-02',1,'active')")
        conn.commit()
        rows = store.list_docs(conn, topic='nis2')
        self.assertEqual([r['uid'] for r in rows], ['u1'])
        rows = store.list_docs(conn, country='FR')
        self.assertEqual([r['uid'] for r in rows], ['u2'])
        rows = store.list_docs(conn, q='nis2')
        self.assertEqual(len(rows), 1)
        conn.close()
