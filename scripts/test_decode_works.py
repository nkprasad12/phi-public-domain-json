"""Unit tests for Stage 2 decoder (scripts/decode_works.py)."""

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

_env_pybycus = os.environ.get("PYBYCUS_DIR")
if _env_pybycus and Path(_env_pybycus).is_dir() and _env_pybycus not in sys.path:
    sys.path.insert(0, _env_pybycus)
_sib_pybycus = str(SCRIPT_DIR.parent.parent / "pybycus")
if Path(_sib_pybycus).is_dir() and _sib_pybycus not in sys.path:
    sys.path.append(_sib_pybycus)

import pybycus.beta as pb_beta
import decode_works


def _make_raw_work(
    *,
    author_code="2349",
    work_code="005",
    idt_levels=None,
    lines=None,
    raw_bib=None,
):
    edition = {
        "publishedTitle": "Test Edition",
        "editor": "G. Thilo",
        "publishedYear": 1881,
        "sourceEdition": "Fallback Edition",
        "pdStatus": "PD_STRICT",
    }
    if raw_bib is not None:
        edition["rawBib"] = raw_bib
    return {
        "schemaVersion": 2,
        "layer": "raw",
        "workId": f"phi-json-lat{author_code}.{work_code}",
        "authorCode": author_code,
        "workCode": work_code,
        "author": "Test Author",
        "title": "Test Work",
        "edition": edition,
        "idtLevels": idt_levels if idt_levels is not None else ["book", "verse", "line"],
        "lines": lines if lines is not None else [],
    }


class TestDecodeWork(unittest.TestCase):
    def test_spans_multiline_scopes_line_scoped_greek_and_desc(self):
        raw = _make_raw_work(
            raw_bib="&1L. Annaeus Seneca&. (&3Se/ne\\que&, Vols. 1%19`2, 1929). {`2349.005}",
            lines=[
                [["1", "1", "1"], "@@Plain line @8"],
                [["1", "1", "2"], "{43&7LEMMA& $*)ORE/STHS", {"0xe3": "Prisc. &3GL& 2.384K", "0xfa": "1"}],
                [["1", "1", "3"], "continuatio Latin}43 <30&7cccc&>30"],
            ],
        )
        work, stats = decode_works.decode_work(raw, pb_beta)

        self.assertEqual(work["layer"], "work")
        self.assertNotIn("rawBib", work["edition"])
        self.assertEqual(
            work["edition"]["sourceEdition"],
            "Sénèque, Vols. 1\u20132, 1929",
        )
        self.assertEqual(work["lines"][0], [["1", "1", "1"], "Plain line "])
        self.assertEqual(
            work["lines"][1],
            [
                ["1", "1", "2"],
                [
                    {"text": "LEMMA", "scopes": [43], "fonts": [7]},
                    {"text": " Ὀρέστης", "scopes": [43]},
                ],
                {"0xe3": "Prisc. GL 2.384K", "0xfa": "1"},
            ],
        )
        self.assertEqual(
            work["lines"][2],
            [
                ["1", "1", "3"],
                [
                    {"text": "continuatio Latin", "scopes": [43]},
                    " ",
                    {"text": "cccc", "fonts": [7, "overline"]},
                ],
            ],
        )
        self.assertEqual(stats["lineCount"], 3)
        self.assertEqual(stats["spanLineCount"], 2)
        self.assertEqual(stats["scopeCounts"], {"43": 3})
        self.assertEqual(stats["fontCounts"], {"7": 2, "overline": 1})
        self.assertEqual(stats["danglingCombiningMarks"], [])
        self.assertIsNone(stats["unbalancedQuotes"])

    def test_editorial_angle_insertion_override_emits_angle_brackets_not_overline(self):
        raw = _make_raw_work(
            author_code="0097",
            work_code="001",
            idt_levels=["satire", "verse"],
            lines=[
                [["inc", "1307"], "%conte<r> opimi"],
            ],
        )
        work, stats = decode_works.decode_work(raw, pb_beta)
        self.assertEqual(work["lines"][0][1], "\u2020conte\u27E8r\u27E9 opimi")
        self.assertEqual(stats["fontCounts"], {})

    def test_unmatched_editorial_angle_insertion_raises(self):
        raw = _make_raw_work(
            author_code="0097",
            work_code="001",
            idt_levels=["satire", "verse"],
            lines=[
                [["1", "1"], "no matching inc.1307 line"],
            ],
        )
        with self.assertRaises(ValueError):
            decode_works.decode_work(raw, pb_beta)

    def test_dangling_combining_mark_on_non_letter_is_reported(self):
        raw = _make_raw_work(
            lines=[
                [["1", "92", "13"], "$TO/T*) *)ODUSSH=OS&"],
            ],
        )
        _work, stats = decode_works.decode_work(raw, pb_beta)
        self.assertEqual(len(stats["danglingCombiningMarks"]), 1)
        self.assertEqual(stats["danglingCombiningMarks"][0]["lineId"], ["1", "92", "13"])
        self.assertEqual(stats["danglingCombiningMarks"][0]["char"], "U+0313")

    def test_book_level_quote_reset_isolates_odd_book(self):
        raw = _make_raw_work(
            idt_levels=["book", "verse", "line"],
            lines=[
                [["10", "73", "1"], 'ut "unclosed quote in book 10'],
                [["11", "1", "1"], '"balanced in book 11"'],
            ],
        )
        work, stats = decode_works.decode_work(raw, pb_beta)
        self.assertEqual(work["lines"][0][1], "ut \u201cunclosed quote in book 10")
        self.assertEqual(work["lines"][1][1], "\u201cbalanced in book 11\u201d")
        self.assertEqual(
            stats["unbalancedQuotes"],
            {
                "workId": "phi-json-lat2349.005",
                "count": 1,
                "sites": [{"book": "10", "reason": "unclosed_at_book_end"}],
            },
        )

    def test_page_level_work_does_not_reset_quotes_across_pages(self):
        raw = _make_raw_work(
            author_code="9999",
            work_code="001",
            idt_levels=["page", "line"],
            lines=[
                [["153", "1"], '"cross-page quote starts'],
                [["154", "1"], 'and ends on next page"'],
            ],
        )
        work, stats = decode_works.decode_work(raw, pb_beta)
        self.assertEqual(work["lines"][0][1], "\u201ccross\u2010page quote starts")
        self.assertEqual(work["lines"][1][1], "and ends on next page\u201d")
        self.assertIsNone(stats["unbalancedQuotes"])

    def test_unclosed_scope_raises(self):
        raw = _make_raw_work(
            lines=[[["1", "1", "1"], "{43unclosed scope"]],
        )
        with self.assertRaises(ValueError):
            decode_works.decode_work(raw, pb_beta)

    def test_unknown_escape_raises_in_strict_mode(self):
        raw = _make_raw_work(
            lines=[[["1", "1", "1"], "bad %999 escape"]],
        )
        with self.assertRaises(ValueError):
            decode_works.decode_work(raw, pb_beta)


class TestRunDecodeAndCheck(unittest.TestCase):
    def test_run_decode_manifest_update_and_check_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw_dir = root / "raw"
            out_dir = root / "works"
            manifest_path = root / "manifest.json"
            raw_dir.mkdir()

            raw_work = _make_raw_work(
                author_code="1017",
                work_code="016",
                raw_bib="&1Seneca&. (&3Se/ne\\que& 1%19`2). {`1017.016}",
                lines=[
                    [["1", "1", "1"], "@@Salve %146 munde!"],
                    [["1", "1", "2"], "&7LEMMA& text"],
                ],
            )
            (raw_dir / "lat1017.016.json").write_text(
                json.dumps(raw_work), encoding="utf-8"
            )
            manifest_path.write_text(
                json.dumps({"schemaVersion": 2, "workCount": 1}) + "\n",
                encoding="utf-8",
            )

            summary, mismatches = decode_works.run_decode(
                raw_dir=raw_dir,
                out_dir=out_dir,
                manifest_path=manifest_path,
                check=False,
                allow_dirty=True,
            )
            self.assertEqual(mismatches, [])
            self.assertEqual(summary["workCount"], 1)
            self.assertEqual(summary["totalLines"], 2)
            self.assertEqual(summary["spanLineCount"], 1)
            self.assertEqual(summary["unknownEscapes"], 0)
            self.assertEqual(summary["unclosedScopes"], 0)
            self.assertIn("pybycusDirty", summary)

            # Existing Stage 1 manifest keys preserved alongside new "decode" section
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            self.assertEqual(manifest["workCount"], 1)
            self.assertEqual(manifest["decode"]["workCount"], 1)

            # --check passes byte-for-byte including manifest.decode
            _s2, mismatches2 = decode_works.run_decode(
                raw_dir=raw_dir,
                out_dir=out_dir,
                manifest_path=manifest_path,
                check=True,
            )
            self.assertEqual(mismatches2, [])

            # Modifying manifest.decode triggers drift in --check
            manifest["decode"]["pybycusCommit"] = "0000000"
            manifest_path.write_text(json.dumps(manifest) + "\n", encoding="utf-8")
            _s_man, mismatches_man = decode_works.run_decode(
                raw_dir=raw_dir,
                out_dir=out_dir,
                manifest_path=manifest_path,
                check=True,
            )
            self.assertIn("differs: manifest.json (decode section)", mismatches_man)

            # Restore manifest and test output file drift
            manifest["decode"] = summary
            manifest_path.write_text(json.dumps(manifest) + "\n", encoding="utf-8")
            out_file = out_dir / "lat1017.016.json"
            out_file.write_text(out_file.read_text(encoding="utf-8") + "\n", encoding="utf-8")
            _s3, mismatches3 = decode_works.run_decode(
                raw_dir=raw_dir,
                out_dir=out_dir,
                manifest_path=manifest_path,
                check=True,
            )
            self.assertEqual(mismatches3, ["differs: lat1017.016.json"])

            # Extra stale file triggers drift in --check
            (out_dir / "lat9999.999.json").write_text("{}", encoding="utf-8")
            _s4, mismatches4 = decode_works.run_decode(
                raw_dir=raw_dir,
                out_dir=out_dir,
                manifest_path=manifest_path,
                check=True,
            )
            self.assertIn("unexpected: lat9999.999.json", mismatches4)


if __name__ == "__main__":
    unittest.main()
