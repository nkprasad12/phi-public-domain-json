#!/usr/bin/env python3
"""Stage 1: Lossless raw Beta Code extractor for public-domain PHI 5.3 CD works.

Reads ONLY allowlisted public-domain (<= 1930) LATxxxx.IDT / LATxxxx.TXT files
(and allowlisted bibliography entries from LAT9999.TXT) from a local PHI 5.3
CD-ROM directory, preserving raw undecoded Beta Code and descriptor metadata
(>= 0xe0) into `raw/lat<authorCode>.<workCode>.json` (schemaVersion 2).

Hard copyright guardrails:
- NEVER opens CIV* or COP* files.
- ONLY opens LATxxxx.IDT / LATxxxx.TXT for authors with at least one selected
  allowlist work.
- Asserts every selected PD_STRICT work has publishedYear <= 1930.
- Excludes PD_REPRINT works unless --include-reprints is explicitly passed.
- Excludes inlineQuoted works (e.g. 1017.017) unless --include-inline-quoted
  is explicitly passed.
- When reading LAT9999.TXT, ONLY retains rawBib entries for selected allowlist
  works and NEVER writes non-allowlisted bibliography data to disk.
"""

import argparse
from collections import defaultdict
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

CITATION_KEYS = (0x8, 0x9, 0xA, 0xB, 0xC, 0xD)
MAX_STRICT_PD_YEAR = 1930
_LAT_FILENAME_RE = re.compile(r"^LAT(\d{4})\.(IDT|TXT)$")
_WORK_ID_RE = re.compile(r"\b(\d{4}\.\d{3})\b")
_BIB_ID_END_RE = re.compile(r"(?:^|\s)(\d{4}\.\d{3})\s*$")
_RAW_WORK_FILE_RE = re.compile(r"^lat\d{4}\.\d{3}\.json$")


def _default_paths():
    script_dir = Path(__file__).resolve().parent
    repo_root = script_dir.parent
    return {
        "allowlist": script_dir / "allowlist.json",
        "out_dir": repo_root / "raw",
        "manifest": repo_root / "manifest.json",
    }


def _import_pybycus(pybycus_dir=None):
    if pybycus_dir:
        resolved = str(Path(pybycus_dir).resolve())
        if resolved not in sys.path:
            sys.path.insert(0, resolved)
    import pybycus.beta as pb_beta
    import pybycus.file as pb_file
    import pybycus.idt as pb_idt
    import pybycus.txt as pb_txt

    return pb_file, pb_idt, pb_txt, pb_beta


def _detect_pybycus_commit(pybycus_dir=None, pb_file=None):
    candidates = []
    if pybycus_dir:
        candidates.append(Path(pybycus_dir).resolve())
    if pb_file is not None and getattr(pb_file, "__file__", None):
        candidates.append(Path(pb_file.__file__).resolve().parent.parent)
    for repo_dir in candidates:
        if not repo_dir.exists():
            continue
        try:
            proc = subprocess.run(
                ["git", "-C", str(repo_dir), "rev-parse", "HEAD"],
                capture_output=True,
                text=True,
                check=True,
                timeout=5,
            )
            sha = proc.stdout.strip()
            if sha:
                return sha
        except (OSError, subprocess.SubprocessError):
            continue
    return "unknown"


def _normalize_work_filter_token(token):
    cleaned = token.strip()
    if cleaned.upper().startswith("PHI "):
        cleaned = cleaned[4:].strip()
    if cleaned.lower().startswith("lat"):
        cleaned = cleaned[3:].strip()
    if not re.fullmatch(r"\d{4}\.\d{3}", cleaned):
        raise ValueError(
            f"Invalid --works token {token!r}; expected AAAA.WWW (e.g. 0684.001)"
        )
    return cleaned


def validate_and_filter_allowlist(
    entries,
    *,
    include_reprints=False,
    include_inline_quoted=False,
    works_filter=None,
):
    """Validate allowlist copyright invariants and apply CLI filters."""
    seen_keys = set()
    seen_phi_ids = set()
    eligible = []

    for entry in entries:
        author_code = entry.get("authorCode", "")
        work_code = entry.get("workCode", "")
        phi_id = entry.get("phiId", "")
        pd_status = entry.get("pdStatus")
        pub_year = entry.get("publishedYear")

        if not re.fullmatch(r"\d{4}", str(author_code)):
            raise ValueError(f"Invalid authorCode in allowlist: {author_code!r}")
        if not re.fullmatch(r"\d{3}", str(work_code)):
            raise ValueError(f"Invalid workCode in allowlist: {work_code!r}")

        key = f"{author_code}.{work_code}"
        if key in seen_keys:
            raise ValueError(f"Duplicate work key in allowlist: {key}")
        seen_keys.add(key)

        if phi_id in seen_phi_ids:
            raise ValueError(f"Duplicate phiId in allowlist: {phi_id}")
        seen_phi_ids.add(phi_id)

        if pd_status not in ("PD_STRICT", "PD_REPRINT"):
            raise ValueError(
                f"Unsupported pdStatus {pd_status!r} for {key}; "
                "must be 'PD_STRICT' or 'PD_REPRINT'"
            )

        if pd_status == "PD_REPRINT" and not include_reprints:
            continue

        if entry.get("inlineQuoted") and not include_inline_quoted:
            continue

        # Hard copyright safety assertion on every selected work
        if pd_status == "PD_STRICT":
            if not isinstance(pub_year, int) or isinstance(pub_year, bool):
                raise ValueError(
                    f"Copyright guardrail: {key} has non-integer publishedYear={pub_year!r}"
                )
            if pub_year > MAX_STRICT_PD_YEAR:
                raise ValueError(
                    f"Copyright guardrail: refusing {key} ({phi_id}) with "
                    f"publishedYear={pub_year} > {MAX_STRICT_PD_YEAR}"
                )

        eligible.append(entry)

    if works_filter is not None:
        requested = [_normalize_work_filter_token(t) for t in works_filter if t.strip()]
        by_key = {f"{e['authorCode']}.{e['workCode']}": e for e in eligible}
        missing = [k for k in requested if k not in by_key]
        if missing:
            raise ValueError(
                "Requested --works IDs are not in the active allowlist: "
                + ", ".join(missing)
            )
        selected = [by_key[k] for k in dict.fromkeys(requested)]
    else:
        selected = eligible

    selected.sort(key=lambda e: (e["authorCode"], e["workCode"]))
    return selected


class CdDirectory:
    """Case-insensitive PHI 5.3 CD-ROM directory reader with hard filename guardrails."""

    def __init__(self, cd_dir):
        self._dir = Path(cd_dir).resolve()
        if not self._dir.is_dir():
            raise FileNotFoundError(f"CD directory does not exist: {self._dir}")
        self._index = {}
        for name in os.listdir(self._dir):
            full = self._dir / name
            if full.is_file():
                self._index[name.upper()] = full

    def resolve(self, expected_upper_name):
        upper = expected_upper_name.upper()
        if upper.startswith("CIV") or upper.startswith("COP"):
            raise PermissionError(
                f"Copyright guardrail: refusing to access non-LAT file {upper}"
            )
        if not _LAT_FILENAME_RE.fullmatch(upper):
            raise PermissionError(
                f"Copyright guardrail: refusing to access unexpected CD file {upper}"
            )
        path = self._index.get(upper)
        if path is None:
            raise FileNotFoundError(f"Missing expected CD file {upper} in {self._dir}")
        return path

    def resolve_optional(self, expected_upper_name):
        try:
            return self.resolve(expected_upper_name)
        except FileNotFoundError:
            return None


def load_raw_bibliography(
    cd, allowed_work_keys, pb_txt, pb_beta=None, *, allow_missing_bib=False
):
    """Read LAT9999.TXT in raw mode (decode=False) and return ONLY allowlisted rawBib entries.

    Uses pybycus.beta.convert() solely to detect blank separator lines and
    closing work IDs (handling Beta Code font/scope escapes like `&1...&` that
    wrap or abut bibliography fields), while storing the untouched raw Beta
    Code lines verbatim as `rawBib`. Asserts exactly one work ID per block and
    zero duplicate IDs across the file.
    """
    if allow_missing_bib:
        bib_path = cd.resolve_optional("LAT9999.TXT")
        if bib_path is None:
            return {}
    else:
        bib_path = cd.resolve("LAT9999.TXT")

    if pb_beta is None:
        import pybycus.beta as pb_beta

    records = pb_txt.content(str(bib_path), decode=False)
    cur_raw = []
    cur_decoded = []
    seen_all_ids = set()
    raw_bib_by_key = {}

    for _rec_id, raw_line in records:
        decoded_line = pb_beta.convert(raw_line)
        if not decoded_line.strip():
            if cur_raw:
                raise ValueError(
                    f"Malformed LAT9999.TXT: blank/separator line before closing ID "
                    f"in block {cur_raw!r}"
                )
            continue

        cur_raw.append(raw_line)
        cur_decoded.append(decoded_line)
        if _BIB_ID_END_RE.search(decoded_line):
            raw_blk = "".join(cur_raw).rstrip()
            decoded_blk = "".join(cur_decoded).rstrip()
            cur_raw = []
            cur_decoded = []
            ids = _WORK_ID_RE.findall(decoded_blk)
            if len(ids) != 1:
                raise ValueError(
                    f"Malformed LAT9999.TXT: expected exactly 1 work ID in block, "
                    f"found {ids}: {raw_blk!r}"
                )
            pid = ids[0]
            if pid in seen_all_ids:
                raise ValueError(
                    f"Malformed LAT9999.TXT: duplicate bibliography entry for {pid}"
                )
            seen_all_ids.add(pid)
            if pid in allowed_work_keys:
                raw_bib_by_key[pid] = raw_blk

    if cur_raw:
        raise ValueError(
            f"Malformed LAT9999.TXT: trailing unclosed bibliography block {cur_raw!r}"
        )

    return raw_bib_by_key


def _normalize_id_code(value, width):
    if value is None:
        return ""
    s = str(value).strip()
    if s.isdigit():
        return s.zfill(width)
    return s


def _lookup_idt_work(idt_works, work_code):
    if work_code in idt_works:
        return idt_works[work_code]
    for k, v in idt_works.items():
        if _normalize_id_code(k, 3) == work_code:
            return v
    raise KeyError(f"Work {work_code} not found in IDT works {sorted(idt_works.keys())}")


def extract_work(
    entry,
    idt_work,
    work_records,
    *,
    raw_bib=None,
    slice_id_for_desc=None,
):
    """Build a schemaVersion 2 raw dump dict and stats for a single allowlisted work."""
    author_code = entry["authorCode"]
    work_code = entry["workCode"]
    work_key = f"{author_code}.{work_code}"

    if not work_records:
        raise ValueError(f"Work {work_key} has 0 text records in LAT{author_code}.TXT")

    desc = idt_work.get("desc") or {}
    if not desc:
        raise ValueError(f"Work {work_key} has empty .IDT desc levels")

    sorted_desc_levels = sorted(desc.keys(), reverse=True)
    idt_levels = [desc[lvl] for lvl in sorted_desc_levels]

    # Document-type work check matching idt.py:167-169:
    # n-level identifier = 0 and no other levels are described, with 0xd populated.
    is_document = (set(desc.keys()) == {0}) and any(
        0xD in rec_id for rec_id, _ in work_records
    )

    if is_document:
        ordered_citation_keys = [0xD]
    else:
        ordered_citation_keys = [0x8 + lvl for lvl in sorted_desc_levels]
    allowed_citation_set = set(ordered_citation_keys)

    # Check every populated citation level outside .IDT desc: must have distinct <= 1
    dropped_values = defaultdict(set)
    dropped_counts = defaultdict(int)
    for rec_id, _raw_beta in work_records:
        for k in CITATION_KEYS:
            if k not in allowed_citation_set and k in rec_id:
                dropped_values[k].add(rec_id[k])
                dropped_counts[k] += 1

    dropped_constant = {}
    for k, vals in sorted(dropped_values.items()):
        if len(vals) > 1:
            sample = sorted(vals)[:5]
            raise ValueError(
                f"Work {work_key}: dropped citation level 0x{k:x} varies across "
                f"{len(vals)} distinct values (sample: {sample}); refusing to drop "
                "non-constant citation level"
            )
        if len(vals) == 1:
            dropped_constant[f"0x{k:x}"] = {
                "value": next(iter(vals)),
                "presentLines": dropped_counts[k],
                "lineCount": len(work_records),
            }

    lines = []
    descriptor_line_count = 0
    descriptor_keys_seen = set()

    for rec_id, raw_beta in work_records:
        sliced = slice_id_for_desc(rec_id, desc, document=is_document)
        id_list = [sliced.get(k, "") for k in ordered_citation_keys]

        desc_dict = {
            f"0x{k:x}": v for k, v in sorted(rec_id.items()) if k >= 0xE0
        }
        if desc_dict:
            descriptor_line_count += 1
            descriptor_keys_seen.update(desc_dict.keys())
            lines.append([id_list, raw_beta, desc_dict])
        else:
            lines.append([id_list, raw_beta])

    edition = {
        "publishedTitle": entry["publishedTitle"],
        "editor": entry["editor"],
        "publishedYear": entry["publishedYear"],
    }
    if raw_bib is not None:
        edition["rawBib"] = raw_bib
    edition["sourceEdition"] = entry["sourceEdition"]
    edition["pdStatus"] = entry["pdStatus"]

    payload = {
        "schemaVersion": 2,
        "layer": "raw",
        "workId": f"phi-json-lat{author_code}.{work_code}",
        "authorCode": author_code,
        "workCode": work_code,
        "author": entry["author"],
        "title": entry["title"],
        "edition": edition,
        "idtLevels": idt_levels,
    }
    if is_document:
        payload["isDocument"] = True
    payload["lines"] = lines

    stats = {
        "workId": payload["workId"],
        "authorCode": author_code,
        "workCode": work_code,
        "pdStatus": entry["pdStatus"],
        "lineCount": len(lines),
        "idtLevels": idt_levels,
        "isDocument": is_document,
        "descriptorLineCount": descriptor_line_count,
        "descriptorKeysSeen": sorted(descriptor_keys_seen),
        "droppedConstantLevels": dropped_constant,
    }
    return payload, stats


def format_raw_work_json(payload):
    """Deterministic, diff-friendly JSON: indented header, one compact line per text record."""
    header = {k: v for k, v in payload.items() if k != "lines"}
    header_json = json.dumps(header, ensure_ascii=False, indent=2)
    # Strip closing "\n}" so we can append "lines" cleanly
    assert header_json.endswith("\n}")
    parts = [header_json[:-2], ',\n  "lines": [\n']
    lines = payload["lines"]
    for idx, line in enumerate(lines):
        comma = "," if idx + 1 < len(lines) else ""
        parts.append("    " + json.dumps(line, ensure_ascii=False) + comma + "\n")
    parts.append("  ]\n}\n")
    return "".join(parts)


def run_extraction(
    *,
    cd_dir,
    allowlist_path,
    out_dir,
    manifest_path,
    pybycus_dir=None,
    include_reprints=False,
    include_inline_quoted=False,
    allow_missing_bib=False,
    works_filter=None,
):
    """Run the full Stage 1 extraction pipeline and return the written manifest dict."""
    defaults = _default_paths()
    resolved_out = Path(out_dir).resolve()
    resolved_manifest = Path(manifest_path).resolve()

    # S2: --include-reprints must never write unverified reprint editions into
    # the default public raw/ directory or manifest.json.
    if include_reprints:
        if resolved_out == defaults["out_dir"].resolve():
            raise ValueError(
                "Copyright guardrail: --include-reprints requires an explicit "
                "--out-dir different from the default public raw/ directory"
            )
        if resolved_manifest == defaults["manifest"].resolve():
            raise ValueError(
                "Copyright guardrail: --include-reprints requires an explicit "
                "--manifest different from the default manifest.json"
            )

    # S1: --works subset runs must not overwrite the default repo manifest.json.
    if works_filter is not None and resolved_manifest == defaults["manifest"].resolve():
        raise ValueError(
            "Partial --works extraction refuses to overwrite the default "
            "manifest.json; pass an explicit --manifest path"
        )

    pb_file, pb_idt, pb_txt, pb_beta = _import_pybycus(pybycus_dir)
    pybycus_commit = _detect_pybycus_commit(pybycus_dir, pb_file)

    with open(allowlist_path, encoding="utf-8") as f:
        raw_allowlist = json.load(f)

    selected = validate_and_filter_allowlist(
        raw_allowlist,
        include_reprints=include_reprints,
        include_inline_quoted=include_inline_quoted,
        works_filter=works_filter,
    )

    cd = CdDirectory(cd_dir)
    allowed_work_keys = {f"{e['authorCode']}.{e['workCode']}" for e in selected}
    raw_bib_by_key = load_raw_bibliography(
        cd,
        allowed_work_keys,
        pb_txt,
        pb_beta,
        allow_missing_bib=allow_missing_bib,
    )

    by_author = defaultdict(list)
    for entry in selected:
        by_author[entry["authorCode"]].append(entry)

    out_path = resolved_out
    out_path.mkdir(parents=True, exist_ok=True)

    total_lines = 0
    pd_strict_count = 0
    pd_reprint_count = 0
    document_work_count = 0
    descriptor_line_count = 0
    all_descriptor_keys = set()
    dropped_constant_by_work = {}
    raw_bib_missing = []
    work_summaries = []
    written_filenames = set()

    # Stage into a temporary sibling directory so a mid-run failure leaves no
    # partial files, and full runs reconcile out_dir cleanly (S1).
    staging_dir = Path(tempfile.mkdtemp(prefix=".extract_raw_staging_", dir=out_path.parent))
    try:
        for author_code in sorted(by_author.keys()):
            author_entries = by_author[author_code]
            idt_path = cd.resolve(f"LAT{author_code}.IDT")
            txt_path = cd.resolve(f"LAT{author_code}.TXT")

            # Use decode=False for both .IDT and .TXT so Stage 1 never invokes
            # BetaCode.convert() (S6).
            idt_data = pb_idt.content(str(idt_path), decode=False)
            txt_records = pb_txt.content(str(txt_path), decode=False)

            records_by_work = defaultdict(list)
            for rec_id, raw_beta in txt_records:
                rec_author = _normalize_id_code(rec_id.get(0x80), 4)
                rec_work = _normalize_id_code(rec_id.get(0x81), 3)
                if rec_author == author_code:
                    records_by_work[rec_work].append((rec_id, raw_beta))

            for entry in author_entries:
                work_code = entry["workCode"]
                work_key = f"{author_code}.{work_code}"
                idt_work = _lookup_idt_work(idt_data["works"], work_code)
                work_records = records_by_work.get(work_code, [])
                raw_bib = raw_bib_by_key.get(work_key)
                if raw_bib is None:
                    raw_bib_missing.append(work_key)

                payload, stats = extract_work(
                    entry,
                    idt_work,
                    work_records,
                    raw_bib=raw_bib,
                    slice_id_for_desc=pb_file.slice_id_for_desc,
                )

                filename = f"lat{author_code}.{work_code}.json"
                (staging_dir / filename).write_text(
                    format_raw_work_json(payload), encoding="utf-8"
                )
                written_filenames.add(filename)

                total_lines += stats["lineCount"]
                if entry["pdStatus"] == "PD_STRICT":
                    pd_strict_count += 1
                else:
                    pd_reprint_count += 1
                if stats["isDocument"]:
                    document_work_count += 1
                descriptor_line_count += stats["descriptorLineCount"]
                all_descriptor_keys.update(stats["descriptorKeysSeen"])
                if stats["droppedConstantLevels"]:
                    dropped_constant_by_work[work_key] = stats["droppedConstantLevels"]

                work_summaries.append(
                    {
                        "workId": stats["workId"],
                        "authorCode": author_code,
                        "workCode": work_code,
                        "pdStatus": stats["pdStatus"],
                        "lineCount": stats["lineCount"],
                        "idtLevels": stats["idtLevels"],
                    }
                )

        # Move staged files into out_dir
        for filename in sorted(written_filenames):
            os.replace(staging_dir / filename, out_path / filename)

        # For full runs (no --works filter), reconcile out_dir by removing any
        # stale latXXXX.YYY.json files outside the current allowlist selection.
        if works_filter is None:
            for existing in list(out_path.iterdir()):
                if (
                    existing.is_file()
                    and _RAW_WORK_FILE_RE.fullmatch(existing.name)
                    and existing.name not in written_filenames
                ):
                    existing.unlink()
    finally:
        shutil.rmtree(staging_dir, ignore_errors=True)

    manifest = {
        "schemaVersion": 2,
        "extractedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "pybycusCommit": pybycus_commit,
        "flags": {
            "strictOnly": not include_reprints,
            "includeReprints": include_reprints,
            "includeInlineQuoted": include_inline_quoted,
            "allowMissingBib": allow_missing_bib,
        },
        "workCount": len(work_summaries),
        "totalLines": total_lines,
        "stats": {
            "pdStrictCount": pd_strict_count,
            "pdReprintCount": pd_reprint_count,
            "rawBibMatchedCount": len(work_summaries) - len(raw_bib_missing),
            "rawBibMissingIds": raw_bib_missing,
            "documentWorkCount": document_work_count,
            "descriptorLineCount": descriptor_line_count,
            "descriptorKeysSeen": sorted(all_descriptor_keys),
            "droppedConstantLevels": dropped_constant_by_work,
        },
        "works": work_summaries,
    }
    if works_filter is not None:
        manifest["flags"]["worksFilter"] = [
            _normalize_work_filter_token(t) for t in works_filter if t.strip()
        ]

    manifest_file = resolved_manifest
    manifest_file.parent.mkdir(parents=True, exist_ok=True)
    with open(manifest_file, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
        f.write("\n")

    return manifest


def parse_args(argv=None):
    defaults = _default_paths()
    parser = argparse.ArgumentParser(
        description="Stage 1 lossless raw Beta Code extractor for public-domain PHI 5.3 works."
    )
    parser.add_argument(
        "--cd-dir",
        required=True,
        help="Path to local PHI 5.3 CD-ROM directory (filenames matched case-insensitively).",
    )
    parser.add_argument(
        "--pybycus",
        default=None,
        help="Optional path to pybycus repo root to prepend to sys.path.",
    )
    parser.add_argument(
        "--allowlist",
        default=str(defaults["allowlist"]),
        help=f"Path to PD allowlist JSON (default: {defaults['allowlist']}).",
    )
    parser.add_argument(
        "--out-dir",
        default=str(defaults["out_dir"]),
        help=f"Output directory for raw work JSON files (default: {defaults['out_dir']}).",
    )
    parser.add_argument(
        "--manifest",
        default=str(defaults["manifest"]),
        help=f"Output path for manifest.json (default: {defaults['manifest']}).",
    )
    parser.add_argument(
        "--include-reprints",
        action="store_true",
        default=False,
        help="Include PD_REPRINT works (excluded by default).",
    )
    parser.add_argument(
        "--include-inline-quoted",
        action="store_true",
        default=False,
        help="Include inlineQuoted works such as 1017.017 (excluded by default).",
    )
    parser.add_argument(
        "--allow-missing-bib",
        action="store_true",
        default=False,
        help="Allow extraction if LAT9999.TXT is missing (otherwise fails loudly).",
    )
    parser.add_argument(
        "--works",
        default=None,
        help="Optional comma-separated work IDs to extract (e.g. 0684.001,1348.001).",
    )
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    works_filter = args.works.split(",") if args.works else None
    manifest = run_extraction(
        cd_dir=args.cd_dir,
        allowlist_path=args.allowlist,
        out_dir=args.out_dir,
        manifest_path=args.manifest,
        pybycus_dir=args.pybycus,
        include_reprints=args.include_reprints,
        include_inline_quoted=args.include_inline_quoted,
        allow_missing_bib=args.allow_missing_bib,
        works_filter=works_filter,
    )
    print(
        f"Extracted {manifest['workCount']} works ({manifest['totalLines']:,} lines) "
        f"to {args.out_dir} (manifest: {args.manifest})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
