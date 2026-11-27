"""Unit tests for Stage 1 raw PHI 5.3 extractor (`scripts/extract_raw.py`)."""

import json
from pathlib import Path
import struct
import tempfile
import unittest

import extract_raw


def _encode_high_ascii(text):
    return bytes(ord(c) | 0x80 for c in text) + b"\xff"


def _id_escape_cstring(level_byte, text):
    return bytes([0xEF, level_byte]) + _encode_high_ascii(text)


def _id_literal(level_nibble, val):
    assert 0x8 <= level_nibble <= 0xD and 1 <= val <= 7
    return bytes([(level_nibble << 4) | val])


def _id_inc(level_nibble):
    return bytes([(level_nibble << 4) | 0x0])


def _build_idt(author_code, author_name, works):
    """Build a minimal valid Ibycus .IDT binary stream.

    works: list of (work_code, work_name, desc_dict)
    """
    parts = [
        b"\x01",
        struct.pack(">HH", 0, 0),
        _id_escape_cstring(0x80, author_code),
        bytes([16, 0, len(author_name)]),
        author_name.encode("ascii"),
    ]
    for work_code, work_name, desc in works:
        parts.extend(
            [
                b"\x02",
                struct.pack(">HH", 0, 0),
                _id_escape_cstring(0x81, work_code),
                bytes([16, 1, len(work_name)]),
                work_name.encode("ascii"),
            ]
        )
        for level, label in sorted(desc.items()):
            label_b = label.encode("ascii")
            parts.extend([bytes([17, level, len(label_b)]), label_b])
    parts.append(b"\x00")
    return b"".join(parts)


def _sample_entry(
    author_code="0684",
    work_code="001",
    *,
    pd_status="PD_STRICT",
    published_year=1910,
    inline_quoted=False,
):
    entry = {
        "phiId": f"PHI {author_code}.{work_code}",
        "authorCode": author_code,
        "workCode": work_code,
        "author": "Test Author",
        "title": f"Work {work_code}",
        "publishedTitle": "Published Title",
        "editor": "Test Editor",
        "publishedYear": published_year,
        "sourceEdition": f"Published Title, ed. Test Editor, {published_year}",
        "pdStatus": pd_status,
    }
    if inline_quoted:
        entry["inlineQuoted"] = True
    return entry


class TestExtractRaw(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self._tmpdir.name)
        self.cd_dir = self.root / "cd"
        self.cd_dir.mkdir()
        self.out_dir = self.root / "raw"
        self.manifest_path = self.root / "manifest.json"

    def tearDown(self):
        self._tmpdir.cleanup()

    def _write_cd_file(self, name, data):
        path = self.cd_dir / name
        path.write_bytes(data)
        return path

    def _write_allowlist(self, entries):
        path = self.root / "allowlist.json"
        path.write_text(json.dumps(entries, indent=2), encoding="utf-8")
        return path

    def test_raw_beta_escapes_descriptors_case_insensitive_and_bib_filtering(self):
        # Lowercase CD filenames to verify case-insensitive resolution
        self._write_cd_file(
            "lat0684.idt",
            _build_idt(
                "0684",
                "Varro",
                [
                    ("001", "De Lingua Latina", {0: "line", 1: "chapter", 2: "book"}),
                    ("002", "Copyrighted Unlisted Work", {0: "line"}),
                ],
            ),
        )

        raw_line_1 = '&7LEMMA& {43$*)ORE/STHS&}43 %1 #1110 @8 "0dictum"0'
        raw_line_2 = "{1editorial}1 plain-text"
        txt_stream = b"".join(
            [
                _id_escape_cstring(0x80, "0684"),
                _id_escape_cstring(0x81, "001"),
                _id_literal(0xA, 5),  # book 5
                _id_literal(0x9, 1),  # chapter 1
                _id_literal(0x8, 1),  # line 1
                _id_escape_cstring(0xE3, "Serv."),
                _id_escape_cstring(0xFA, "1"),
                raw_line_1.encode("ascii"),
                _id_inc(0x8),  # line 2 (descriptors still active)
                b"Line two",
                # Unlisted work 002 in same LAT0684.TXT: must NOT be extracted!
                _id_escape_cstring(0x81, "002"),
                _id_literal(0x8, 1),
                b"SECRET COPYRIGHTED TEXT",
                b"\xf0\xfe\x00",
            ]
        )
        self._write_cd_file("lat0684.txt", txt_stream)

        # Separate work 003 with NO descriptors to test 2-tuple emission
        self._write_cd_file(
            "LAT0685.IDT",
            _build_idt("0685", "Plain Author", [("001", "Plain Work", {0: "verse"})]),
        )
        self._write_cd_file(
            "LAT0685.TXT",
            b"".join(
                [
                    _id_escape_cstring(0x80, "0685"),
                    _id_escape_cstring(0x81, "001"),
                    _id_literal(0x8, 1),
                    raw_line_2.encode("ascii"),
                    b"\xf0\xfe\x00",
                ]
            ),
        )

        # LAT9999.TXT with multi-line entries, "@1 " separator, trailing spaces,
        # both standalone ID line and end-of-line ID, plus non-allowlisted entry
        bib_stream = b"".join(
            [
                _id_escape_cstring(0x80, "9999"),
                _id_escape_cstring(0x81, "001"),
                _id_literal(0x8, 1),
                b"Varro. De Lingua Latina ",
                _id_inc(0x8),
                b"(Vols. 1%192,  1878%191884). ",
                _id_inc(0x8),
                b"0684.001 ",
                _id_inc(0x8),
                b"@1 ",  # raw formatting-only separator line
                _id_inc(0x8),
                b"Copyrighted Author. Secret Work (ed. Modern, 1995). 0684.002 ",
                _id_inc(0x8),
                b" ",
                _id_inc(0x8),
                b"Plain Author. Plain Work (ed. Old, 1901). 0685.001 ",
                b"\xf0\xfe\x00",
            ]
        )
        self._write_cd_file("lat9999.txt", bib_stream)

        allowlist_path = self._write_allowlist(
            [
                _sample_entry("0684", "001", published_year=1910),
                _sample_entry("0685", "001", published_year=1901),
            ]
        )

        manifest = extract_raw.run_extraction(
            cd_dir=self.cd_dir,
            allowlist_path=allowlist_path,
            out_dir=self.out_dir,
            manifest_path=self.manifest_path,
        )

        # Only allowlisted works were written; 0684.002 must not exist
        written_files = sorted(p.name for p in self.out_dir.iterdir())
        self.assertEqual(written_files, ["lat0684.001.json", "lat0685.001.json"])

        # Verify no copyrighted text or non-allowlisted bibliography leaked anywhere
        all_written = "\n".join(
            p.read_text(encoding="utf-8")
            for p in [*self.out_dir.iterdir(), self.manifest_path]
        )
        self.assertNotIn("SECRET COPYRIGHTED TEXT", all_written)
        self.assertNotIn("Copyrighted Author", all_written)
        self.assertNotIn("0684.002", all_written)

        # Check lat0684.001.json schema and raw content
        w1 = json.loads((self.out_dir / "lat0684.001.json").read_text(encoding="utf-8"))
        self.assertEqual(w1["schemaVersion"], 2)
        self.assertEqual(w1["layer"], "raw")
        self.assertEqual(w1["workId"], "phi-json-lat0684.001")
        self.assertEqual(w1["idtLevels"], ["book", "chapter", "line"])
        self.assertNotIn("isDocument", w1)
        self.assertNotIn("extractedAt", w1)
        self.assertEqual(
            w1["edition"]["rawBib"],
            "Varro. De Lingua Latina (Vols. 1%192,  1878%191884). 0684.001",
        )
        self.assertEqual(len(w1["lines"]), 2)
        # 3-tuple emitted when descriptors >= 0xe0 are present
        self.assertEqual(
            w1["lines"][0],
            [["5", "1", "1"], raw_line_1, {"0xe3": "Serv.", "0xfa": "1"}],
        )
        self.assertEqual(
            w1["lines"][1],
            [["5", "1", "2"], "Line two", {"0xe3": "Serv.", "0xfa": "1"}],
        )

        # Check lat0685.001.json: 2-tuple emitted when no descriptors present
        w2 = json.loads((self.out_dir / "lat0685.001.json").read_text(encoding="utf-8"))
        self.assertEqual(w2["lines"], [[["1"], raw_line_2]])

        # Check manifest
        self.assertEqual(manifest["schemaVersion"], 2)
        self.assertEqual(manifest["workCount"], 2)
        self.assertEqual(manifest["totalLines"], 3)
        self.assertTrue(manifest["flags"]["strictOnly"])
        self.assertEqual(manifest["stats"]["rawBibMatchedCount"], 2)
        self.assertEqual(manifest["stats"]["descriptorLineCount"], 2)
        self.assertEqual(manifest["stats"]["descriptorKeysSeen"], ["0xe3", "0xfa"])

    def test_copyright_guardrails_refuse_post_1930_reprints_civ_cop_and_unlisted_filter(self):
        # > 1930 PD_STRICT entry raises ValueError
        with self.assertRaises(ValueError):
            extract_raw.validate_and_filter_allowlist(
                [_sample_entry("0684", "001", published_year=1931)]
            )

        # PD_REPRINT skipped by default, included with include_reprints=True
        entries = [
            _sample_entry("0684", "001", pd_status="PD_STRICT", published_year=1910),
            _sample_entry("0684", "002", pd_status="PD_REPRINT", published_year=1965),
            _sample_entry(
                "1017", "017", pd_status="PD_STRICT", published_year=1927, inline_quoted=True
            ),
        ]
        strict = extract_raw.validate_and_filter_allowlist(entries)
        self.assertEqual([e["phiId"] for e in strict], ["PHI 0684.001"])

        with_reprints = extract_raw.validate_and_filter_allowlist(
            entries, include_reprints=True
        )
        self.assertEqual(
            [e["phiId"] for e in with_reprints], ["PHI 0684.001", "PHI 0684.002"]
        )

        with_inline = extract_raw.validate_and_filter_allowlist(
            entries, include_inline_quoted=True
        )
        self.assertEqual(
            [e["phiId"] for e in with_inline], ["PHI 0684.001", "PHI 1017.017"]
        )

        # --works filter cannot request a work outside the active allowlist
        with self.assertRaises(ValueError):
            extract_raw.validate_and_filter_allowlist(entries, works_filter=["0684.002"])

        # CdDirectory refuses CIV*, COP*, and non-LAT filenames
        cd = extract_raw.CdDirectory(self.cd_dir)
        for forbidden in ("CIV0004.TXT", "civ0004.idt", "COP0001.TXT", "AUTHTAB.DIR"):
            with self.assertRaises(PermissionError):
                cd.resolve(forbidden)

    def test_dropped_citation_level_constant_passes_and_varying_fails(self):
        self._write_cd_file(
            "LAT0700.IDT",
            _build_idt(
                "0700",
                "Const Author",
                [
                    ("001", "Const Dropped", {0: "line"}),
                    ("002", "Varying Dropped", {0: "line"}),
                ],
            ),
        )
        # Work 001 has out-of-desc level 0x9 constant ("1") on only 2 of 3 lines -> OK,
        # and manifest records presentLines=2, lineCount=3 (S4).
        # Work 002 has out-of-desc level 0x9 varying ("1", "2") -> must raise ValueError.
        txt_stream = b"".join(
            [
                _id_escape_cstring(0x80, "0700"),
                _id_escape_cstring(0x81, "001"),
                _id_literal(0x8, 1),
                b"Const line 1 (no 0x9 yet)",
                _id_literal(0x9, 1),
                _id_literal(0x8, 2),
                b"Const line 2",
                _id_inc(0x8),
                b"Const line 3",
                _id_escape_cstring(0x81, "002"),
                _id_literal(0x9, 1),
                _id_literal(0x8, 1),
                b"Vary line 1",
                _id_literal(0x9, 2),
                _id_literal(0x8, 1),
                b"Vary line 2",
                b"\xf0\xfe\x00",
            ]
        )
        self._write_cd_file("LAT0700.TXT", txt_stream)

        # Missing LAT9999.TXT fails loudly by default (S7)
        al_ok = self._write_allowlist([_sample_entry("0700", "001")])
        with self.assertRaises(FileNotFoundError):
            extract_raw.run_extraction(
                cd_dir=self.cd_dir,
                allowlist_path=al_ok,
                out_dir=self.out_dir,
                manifest_path=self.manifest_path,
            )

        # Constant dropped level succeeds with allow_missing_bib=True and records presence count
        manifest = extract_raw.run_extraction(
            cd_dir=self.cd_dir,
            allowlist_path=al_ok,
            out_dir=self.out_dir,
            manifest_path=self.manifest_path,
            allow_missing_bib=True,
        )
        self.assertEqual(
            manifest["stats"]["droppedConstantLevels"],
            {"0700.001": {"0x9": {"value": "1", "presentLines": 2, "lineCount": 3}}},
        )

        # Varying dropped level fails loudly
        al_bad = self._write_allowlist([_sample_entry("0700", "002")])
        with self.assertRaises(ValueError) as ctx:
            extract_raw.run_extraction(
                cd_dir=self.cd_dir,
                allowlist_path=al_bad,
                out_dir=self.out_dir,
                manifest_path=self.manifest_path,
                allow_missing_bib=True,
            )
        self.assertIn("0x9", str(ctx.exception))

    def test_document_type_work_maps_level_0_to_0xd(self):
        self._write_cd_file(
            "LAT0999.IDT",
            _build_idt("0999", "Doc Author", [("001", "Documents", {0: "doc"})]),
        )
        txt_stream = b"".join(
            [
                _id_escape_cstring(0x80, "0999"),
                _id_escape_cstring(0x81, "001"),
                _id_literal(0xD, 1),
                b"First document",
                _id_literal(0xD, 2),
                b"Second document",
                b"\xf0\xfe\x00",
            ]
        )
        self._write_cd_file("LAT0999.TXT", txt_stream)
        al = self._write_allowlist([_sample_entry("0999", "001")])

        manifest = extract_raw.run_extraction(
            cd_dir=self.cd_dir,
            allowlist_path=al,
            out_dir=self.out_dir,
            manifest_path=self.manifest_path,
            allow_missing_bib=True,
        )
        doc_work = json.loads((self.out_dir / "lat0999.001.json").read_text(encoding="utf-8"))
        self.assertTrue(doc_work["isDocument"])
        self.assertEqual(doc_work["idtLevels"], ["doc"])
        self.assertEqual(
            doc_work["lines"],
            [[["1"], "First document"], [["2"], "Second document"]],
        )
        self.assertEqual(manifest["stats"]["documentWorkCount"], 1)

    def test_stale_raw_files_reconciled_and_default_paths_protected(self):
        self._write_cd_file(
            "LAT0684.IDT",
            _build_idt("0684", "Varro", [("001", "De Lingua Latina", {0: "line"})]),
        )
        self._write_cd_file(
            "LAT0684.TXT",
            b"".join(
                [
                    _id_escape_cstring(0x80, "0684"),
                    _id_escape_cstring(0x81, "001"),
                    _id_literal(0x8, 1),
                    b"Salve",
                    b"\xf0\xfe\x00",
                ]
            ),
        )
        al = self._write_allowlist([_sample_entry("0684", "001")])

        # Pre-populate out_dir with a stale reprint file that is not in the selection (S1)
        self.out_dir.mkdir(parents=True, exist_ok=True)
        stale_file = self.out_dir / "lat1245.001.json"
        stale_file.write_text('{"stale": true}\n', encoding="utf-8")

        extract_raw.run_extraction(
            cd_dir=self.cd_dir,
            allowlist_path=al,
            out_dir=self.out_dir,
            manifest_path=self.manifest_path,
            allow_missing_bib=True,
        )
        self.assertFalse(stale_file.exists())
        self.assertTrue((self.out_dir / "lat0684.001.json").exists())

        defaults = extract_raw._default_paths()
        # S2: --include-reprints refuses default raw/ and default manifest.json
        with self.assertRaises(ValueError):
            extract_raw.run_extraction(
                cd_dir=self.cd_dir,
                allowlist_path=al,
                out_dir=defaults["out_dir"],
                manifest_path=self.manifest_path,
                include_reprints=True,
                allow_missing_bib=True,
            )
        with self.assertRaises(ValueError):
            extract_raw.run_extraction(
                cd_dir=self.cd_dir,
                allowlist_path=al,
                out_dir=self.out_dir,
                manifest_path=defaults["manifest"],
                include_reprints=True,
                allow_missing_bib=True,
            )

        # S1: --works refuses to overwrite default manifest.json
        with self.assertRaises(ValueError):
            extract_raw.run_extraction(
                cd_dir=self.cd_dir,
                allowlist_path=al,
                out_dir=self.out_dir,
                manifest_path=defaults["manifest"],
                works_filter=["0684.001"],
                allow_missing_bib=True,
            )

    def test_raw_bib_rejects_duplicate_and_merged_ids(self):
        import pybycus.txt as pb_txt

        # Duplicate work ID in LAT9999.TXT must raise ValueError (S3)
        dup_bib = b"".join(
            [
                _id_escape_cstring(0x80, "9999"),
                _id_escape_cstring(0x81, "001"),
                _id_literal(0x8, 1),
                b"First entry. 0684.001 ",
                _id_inc(0x8),
                b" ",
                _id_inc(0x8),
                b"Duplicate entry. 0684.001 ",
                b"\xf0\xfe\x00",
            ]
        )
        self._write_cd_file("LAT9999.TXT", dup_bib)
        cd = extract_raw.CdDirectory(self.cd_dir)
        with self.assertRaises(ValueError):
            extract_raw.load_raw_bibliography(cd, {"0684.001"}, pb_txt)

        # Block containing two IDs (merged entries) must raise ValueError (S3)
        merged_bib = b"".join(
            [
                _id_escape_cstring(0x80, "9999"),
                _id_escape_cstring(0x81, "001"),
                _id_literal(0x8, 1),
                b"Leaked 0684.002 and merged 0684.001 ",
                b"\xf0\xfe\x00",
            ]
        )
        self._write_cd_file("LAT9999.TXT", merged_bib)
        cd2 = extract_raw.CdDirectory(self.cd_dir)
        with self.assertRaises(ValueError):
            extract_raw.load_raw_bibliography(cd2, {"0684.001"}, pb_txt)

    def test_raw_bib_handles_beta_code_escapes_around_work_id(self):
        import pybycus.txt as pb_txt

        # Real LAT9999.TXT wraps author/work/ID fields with Beta Code font escapes
        # like &1Ablabius&. and trailing & / {1} escapes around the work ID.
        bib = b"".join(
            [
                _id_escape_cstring(0x80, "9999"),
                _id_escape_cstring(0x81, "001"),
                _id_literal(0x8, 1),
                b"&1Ablabius&. &3epigramma& (Morel, 1927). ",
                _id_inc(0x8),
                b"& 2000.001& ",
                _id_inc(0x8),
                b" ",
                _id_inc(0x8),
                b"&1L. Accius&. praetextae (ed. Ribbeck, 1897). {1 0400.002}1 ",
                b"\xf0\xfe\x00",
            ]
        )
        self._write_cd_file("LAT9999.TXT", bib)
        cd = extract_raw.CdDirectory(self.cd_dir)
        out = extract_raw.load_raw_bibliography(cd, {"2000.001"}, pb_txt)
        self.assertEqual(
            out,
            {"2000.001": "&1Ablabius&. &3epigramma& (Morel, 1927). & 2000.001&"},
        )


class TestRealAllowlistIntegrity(unittest.TestCase):
    def test_real_allowlist_counts_and_invariants(self):
        allowlist_path = Path(__file__).resolve().parent / "allowlist.json"
        entries = json.loads(allowlist_path.read_text(encoding="utf-8"))

        # Exact total count: 405 from survey + 2 regenerated = 407
        self.assertEqual(len(entries), 407)

        # No duplicate phiIds or (authorCode, workCode) keys
        phi_ids = [e["phiId"] for e in entries]
        self.assertEqual(len(phi_ids), len(set(phi_ids)))
        keys = [f"{e['authorCode']}.{e['workCode']}" for e in entries]
        self.assertEqual(len(keys), len(set(keys)))

        # Both already-onboarded PD works are included
        self.assertIn("1348.001", keys)
        self.assertIn("1017.016", keys)

        # Default strict-only selection = 396 works (394 net-new + 2 regenerated)
        default_selected = extract_raw.validate_and_filter_allowlist(entries)
        self.assertEqual(len(default_selected), 396)

        # Inline-quoted 1017.017 is excluded by default, included with flag
        default_keys = {f"{e['authorCode']}.{e['workCode']}" for e in default_selected}
        self.assertNotIn("1017.017", default_keys)
        with_inline = extract_raw.validate_and_filter_allowlist(
            entries, include_inline_quoted=True
        )
        self.assertEqual(len(with_inline), 397)

        # 10 PD_REPRINT works excluded by default, included with flag
        reprints = [e for e in entries if e["pdStatus"] == "PD_REPRINT"]
        self.assertEqual(len(reprints), 10)
        with_reprints = extract_raw.validate_and_filter_allowlist(
            entries, include_reprints=True
        )
        self.assertEqual(len(with_reprints), 406)

        # Every PD_STRICT work has publishedYear <= 1930
        for e in entries:
            if e["pdStatus"] == "PD_STRICT":
                self.assertIsInstance(e["publishedYear"], int)
                self.assertLessEqual(
                    e["publishedYear"],
                    1930,
                    f"{e['phiId']} has publishedYear={e['publishedYear']} > 1930",
                )


if __name__ == "__main__":
    unittest.main()
