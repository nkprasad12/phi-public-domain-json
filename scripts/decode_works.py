#!/usr/bin/env python3
"""Stage 2: Deterministic Beta Code escape & span decoder for PHI 5.3 works.

Reads every `raw/latAAAA.WWW.json` file (Stage 1 lossless dump), decodes all
lines using `pybycus.beta.BetaCode(default="l")` in strict mode (`strict=True`),
and writes `works/latAAAA.WWW.json` (`schemaVersion: 2`, `layer: "work"`).

Supports `--check` reproducibility mode to verify byte-for-byte identity with
existing `works/*.json` files and `manifest.json` `decode` metadata without
writing to disk.
"""

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata

_WORK_FILE_RE = re.compile(r"^lat\d{4}\.\d{3}\.json$")
_RAW_BIB_WORK_ID_RE = re.compile(r"\s*\{`?\d{4}\.\d{3}\}\s*$")

# Audited 4 single-letter editorial angle-bracket insertions in PHI 5.3 where
# bare <x> denotes ⟨x⟩ rather than a Roman numeral / abbreviation overline.
EDITORIAL_ANGLE_INSERTIONS = {
    ("phi-json-lat0097.001", ("inc", "1307")): ("<r>", "[2r]2"),
    ("phi-json-lat0474.068", ("9", "28", "2")): ("<a>", "[2a]2"),
    ("phi-json-lat1236.001", ("233", "17")): ("<u>", "[2u]2"),
    ("phi-json-lat9505.004", ("IncTrag", "2")): ("<m>", "[2m]2"),
}


def _default_paths():
    script_dir = Path(__file__).resolve().parent
    repo_root = script_dir.parent
    return {
        "raw_dir": repo_root / "raw",
        "out_dir": repo_root / "works",
        "manifest": repo_root / "manifest.json",
        "repo_root": repo_root,
    }


def _import_pybycus(pybycus_dir=None):
    explicit = []
    if pybycus_dir:
        explicit.append(Path(pybycus_dir))
    env_dir = os.environ.get("PYBYCUS_DIR")
    if env_dir:
        explicit.append(Path(env_dir))

    for cand in reversed(explicit):
        resolved = str(cand.resolve())
        if resolved not in sys.path:
            sys.path.insert(0, resolved)

    sibling = _default_paths()["repo_root"].parent / "pybycus"
    if sibling.is_dir():
        resolved_sib = str(sibling.resolve())
        if resolved_sib not in sys.path:
            sys.path.append(resolved_sib)

    import pybycus.beta as pb_beta

    return pb_beta


def _detect_pybycus_provenance(pybycus_dir=None, pb_beta=None):
    """Return `(commit_sha, is_dirty)` for the imported pybycus repository."""
    candidates = []
    if pybycus_dir:
        candidates.append(Path(pybycus_dir).resolve())
    if pb_beta is not None and getattr(pb_beta, "__file__", None):
        candidates.append(Path(pb_beta.__file__).resolve().parent.parent)
    for repo_dir in candidates:
        if not repo_dir.exists():
            continue
        try:
            sha_proc = subprocess.run(
                ["git", "-C", str(repo_dir), "rev-parse", "HEAD"],
                capture_output=True,
                text=True,
                check=True,
                timeout=5,
            )
            sha = sha_proc.stdout.strip()
            if not sha:
                continue
            status_proc = subprocess.run(
                ["git", "-C", str(repo_dir), "status", "--porcelain"],
                capture_output=True,
                text=True,
                check=True,
                timeout=5,
            )
            is_dirty = bool(status_proc.stdout.strip())
            return sha, is_dirty
        except (OSError, subprocess.SubprocessError):
            continue
    return "unknown", False


def decode_raw_bib(raw_bib, pb_beta):
    """Decode a raw LAT9999.TXT bibliography string to clean Unicode sourceEdition.

    Extracts the parenthesized edition citation `(...)` so `edition.sourceEdition`
    keeps the same edition-only semantics as `raw/*.json` without duplicating
    top-level `author`/`title` fields.
    """
    stripped = _RAW_BIB_WORK_ID_RE.sub("", raw_bib)
    dec = pb_beta.BetaCode(default="l")
    decoded = dec.convert(stripped, strict=True)
    if dec.active_scopes:
        raise ValueError(
            f"Unclosed brace scope {dec.active_scopes} in rawBib: {raw_bib!r}"
        )
    cleaned = " ".join(decoded.split())

    if cleaned.endswith(")."):
        depth = 0
        for idx in range(len(cleaned) - 2, -1, -1):
            if cleaned[idx] == ")":
                depth += 1
            elif cleaned[idx] == "(":
                depth -= 1
                if depth == 0:
                    return cleaned[idx + 1 : -2].strip()

    # Fallback for malformed trailing punctuation (e.g. lat9500.009 duplicated "1927).")
    open_idx = cleaned.find("(")
    if open_idx != -1:
        depth = 0
        for idx in range(open_idx, len(cleaned)):
            if cleaned[idx] == "(":
                depth += 1
            elif cleaned[idx] == ")":
                depth -= 1
                if depth == 0:
                    return cleaned[open_idx + 1 : idx].strip()

    return cleaned


_INTENTIONAL_SYMBOL_COMBINING = frozenset((("\u2013", "\u0301"), ("\\", "\u0336")))


def _find_dangling_combining_marks(content):
    """Find any Mn combining mark in `content` whose base char is missing or non-letter."""
    flat = (
        content
        if isinstance(content, str)
        else "".join(s if isinstance(s, str) else s["text"] for s in content)
    )
    findings = []
    for idx, ch in enumerate(flat):
        if unicodedata.category(ch) != "Mn":
            continue
        j = idx - 1
        while j >= 0 and unicodedata.category(flat[j]) == "Mn":
            j -= 1
        if j < 0:
            findings.append(
                {
                    "char": f"U+{ord(ch):04X}",
                    "context": flat[max(0, idx - 8) : idx + 12],
                }
            )
            continue
        base = flat[j]
        if (base, ch) in _INTENTIONAL_SYMBOL_COMBINING:
            continue
        if not unicodedata.category(base).startswith("L"):
            findings.append(
                {
                    "char": f"U+{ord(ch):04X}",
                    "context": flat[max(0, idx - 8) : idx + 12],
                }
            )
    return findings


def format_work_json(payload):
    """Deterministic, diff-friendly JSON: indented header, one compact line per record."""
    header = {k: v for k, v in payload.items() if k != "lines"}
    header_json = json.dumps(header, ensure_ascii=False, indent=2)
    assert header_json.endswith("\n}")
    parts = [header_json[:-2], ',\n  "lines": [\n']
    lines = payload["lines"]
    for idx, line in enumerate(lines):
        comma = "," if idx + 1 < len(lines) else ""
        parts.append("    " + json.dumps(line, ensure_ascii=False) + comma + "\n")
    parts.append("  ]\n}\n")
    return "".join(parts)


def decode_work(raw_payload, pb_beta):
    """Decode one Stage 1 raw work dict into a Stage 2 work dict and stats."""
    work_id = raw_payload["workId"]
    idt_levels = raw_payload["idtLevels"]
    is_book_level = len(idt_levels) >= 2 and idt_levels[0].lower() == "book"

    dec = pb_beta.BetaCode(default="l")
    desc_dec = pb_beta.BetaCode(default="l")

    decoded_lines = []
    span_line_count = 0
    scope_counts = Counter()
    font_counts = Counter()
    unbalanced_quote_lines = []
    quote_open = False
    dangling_mn = []
    current_book = None
    matched_overrides = set()
    expected_overrides = {
        key for key in EDITORIAL_ANGLE_INSERTIONS if key[0] == work_id
    }

    for line_idx, record in enumerate(raw_payload["lines"]):
        line_id = record[0]
        raw_beta = record[1]
        raw_desc = record[2] if len(record) >= 3 else None

        override_key = (work_id, tuple(line_id))
        if override_key in EDITORIAL_ANGLE_INSERTIONS:
            old_tok, new_tok = EDITORIAL_ANGLE_INSERTIONS[override_key]
            if old_tok not in raw_beta:
                raise ValueError(
                    f"{work_id} {line_id}: expected editorial insertion {old_tok!r} "
                    f"not found in raw line {raw_beta!r}"
                )
            raw_beta = raw_beta.replace(old_tok, new_tok, 1)
            matched_overrides.add(override_key)

        if is_book_level and line_id:
            book_val = line_id[0]
            if current_book is not None and book_val != current_book:
                if quote_open:
                    unbalanced_quote_lines.append(
                        {"book": current_book, "reason": "unclosed_at_book_end"}
                    )
                    quote_open = False
                dec.reset_quotes()
            current_book = book_val

        try:
            content = dec.convert_spans(raw_beta, strict=True)
        except ValueError as exc:
            raise ValueError(
                f"{work_id} line {line_idx} ({line_id}): {exc} | raw={raw_beta!r}"
            ) from exc

        flat_text = (
            content
            if isinstance(content, str)
            else "".join(s if isinstance(s, str) else s["text"] for s in content)
        )
        for ch in flat_text:
            if ch == "\u201c":
                if quote_open:
                    unbalanced_quote_lines.append({"lineId": line_id, "reason": "open_while_open"})
                quote_open = True
            elif ch == "\u201d":
                if not quote_open:
                    unbalanced_quote_lines.append({"lineId": line_id, "reason": "close_while_closed"})
                quote_open = False

        for finding in _find_dangling_combining_marks(content):
            dangling_mn.append(
                {
                    "workId": work_id,
                    "lineId": line_id,
                    **finding,
                }
            )

        if isinstance(content, list):
            span_line_count += 1
            for seg in content:
                if isinstance(seg, dict):
                    for sc in seg.get("scopes", ()):
                        scope_counts[str(sc)] += 1
                    for fn in seg.get("fonts", ()):
                        font_counts[str(fn)] += 1

        if raw_desc is not None:
            decoded_desc = {}
            for k, v in sorted(raw_desc.items()):
                desc_dec.reset()
                try:
                    decoded_desc[k] = desc_dec.convert(v, strict=True)
                except ValueError as exc:
                    raise ValueError(
                        f"{work_id} line {line_idx} ({line_id}) desc[{k!r}]: {exc} | raw={v!r}"
                    ) from exc
                if desc_dec.active_scopes:
                    raise ValueError(
                        f"{work_id} line {line_idx} ({line_id}) desc[{k!r}]: "
                        f"unclosed scopes {desc_dec.active_scopes}"
                    )
            decoded_lines.append([line_id, content, decoded_desc])
        else:
            decoded_lines.append([line_id, content])

    unmatched_overrides = expected_overrides - matched_overrides
    if unmatched_overrides:
        raise ValueError(
            f"{work_id}: EDITORIAL_ANGLE_INSERTIONS entries never matched: "
            f"{sorted(unmatched_overrides)}"
        )

    if dec.active_scopes:
        raise ValueError(
            f"{work_id}: unclosed brace scopes at end of work: {dec.active_scopes}"
        )

    if quote_open:
        if is_book_level and current_book is not None:
            unbalanced_quote_lines.append(
                {"book": current_book, "reason": "unclosed_at_book_end"}
            )
        else:
            unbalanced_quote_lines.append({"reason": "unclosed_at_work_end"})

    unbalanced_quotes_entry = None
    if unbalanced_quote_lines:
        unbalanced_quotes_entry = {
            "workId": work_id,
            "count": len(unbalanced_quote_lines),
            "sites": unbalanced_quote_lines,
        }

    raw_edition = raw_payload["edition"]
    edition = {
        "publishedTitle": raw_edition["publishedTitle"],
        "editor": raw_edition["editor"],
        "publishedYear": raw_edition["publishedYear"],
    }
    if "rawBib" in raw_edition and raw_edition["rawBib"]:
        edition["sourceEdition"] = decode_raw_bib(raw_edition["rawBib"], pb_beta)
    else:
        edition["sourceEdition"] = raw_edition["sourceEdition"]
    edition["pdStatus"] = raw_edition["pdStatus"]

    payload = {
        "schemaVersion": 2,
        "layer": "work",
        "workId": work_id,
        "authorCode": raw_payload["authorCode"],
        "workCode": raw_payload["workCode"],
        "author": raw_payload["author"],
        "title": raw_payload["title"],
        "edition": edition,
        "idtLevels": idt_levels,
    }
    if raw_payload.get("isDocument"):
        payload["isDocument"] = True
    payload["lines"] = decoded_lines

    q_stats = dec.quote_stats
    stats = {
        "lineCount": len(decoded_lines),
        "spanLineCount": span_line_count,
        "scopeCounts": dict(scope_counts),
        "fontCounts": dict(font_counts),
        "unbalancedQuotes": unbalanced_quotes_entry,
        "ambiguousQuoteCount": q_stats["ambiguous"],
        "contextVsToggleDisagreements": q_stats["contextVsToggleDisagreements"],
        "danglingCombiningMarks": dangling_mn,
    }
    return payload, stats


def run_decode(
    *,
    raw_dir,
    out_dir,
    manifest_path=None,
    pybycus_dir=None,
    check=False,
    allow_dirty=False,
):
    """Decode all `raw/latXXXX.YYY.json` files into `works/latXXXX.YYY.json`.

    Refuses to write when `pybycus` has uncommitted changes unless `allow_dirty=True`.
    When `check=True`, regenerates every work in memory and verifies byte-for-byte
    equality with existing files in `out_dir` AND `manifest.json["decode"]`
    without modifying anything on disk.
    Returns `(decode_summary, mismatches)`.
    """
    pb_beta = _import_pybycus(pybycus_dir)
    pybycus_commit, pybycus_dirty = _detect_pybycus_provenance(pybycus_dir, pb_beta)

    if not check and pybycus_dirty and not allow_dirty:
        raise RuntimeError(
            f"Refusing to decode with uncommitted changes in pybycus "
            f"(HEAD={pybycus_commit}). Commit pybycus first or pass --allow-dirty."
        )

    raw_path = Path(raw_dir).resolve()
    out_path = Path(out_dir).resolve()
    if not raw_path.is_dir():
        raise FileNotFoundError(f"Raw directory does not exist: {raw_path}")

    raw_files = sorted(
        p for p in raw_path.iterdir()
        if p.is_file() and _WORK_FILE_RE.fullmatch(p.name)
    )
    if not raw_files:
        raise ValueError(f"No raw latXXXX.YYY.json files found in {raw_path}")

    total_lines = 0
    total_span_lines = 0
    total_scope_counts = Counter()
    total_font_counts = Counter()
    unbalanced_quote_sites = []
    total_ambiguous_quotes = 0
    total_quote_disagreements = 0
    all_dangling_mn = []
    expected_filenames = set()
    mismatches = []

    staging_dir = None
    if not check:
        out_path.mkdir(parents=True, exist_ok=True)
        staging_dir = Path(
            tempfile.mkdtemp(prefix=".decode_works_staging_", dir=out_path.parent)
        )

    try:
        for raw_file in raw_files:
            with open(raw_file, encoding="utf-8") as f:
                raw_payload = json.load(f)
            work_payload, stats = decode_work(raw_payload, pb_beta)
            rendered = format_work_json(work_payload)

            filename = raw_file.name
            expected_filenames.add(filename)

            total_lines += stats["lineCount"]
            total_span_lines += stats["spanLineCount"]
            total_scope_counts.update(stats["scopeCounts"])
            total_font_counts.update(stats["fontCounts"])
            if stats["unbalancedQuotes"] is not None:
                unbalanced_quote_sites.append(stats["unbalancedQuotes"])
            total_ambiguous_quotes += stats["ambiguousQuoteCount"]
            total_quote_disagreements += stats["contextVsToggleDisagreements"]
            all_dangling_mn.extend(stats["danglingCombiningMarks"])

            if check:
                target = out_path / filename
                if not target.is_file():
                    mismatches.append(f"missing: {filename}")
                else:
                    existing = target.read_text(encoding="utf-8")
                    if existing != rendered:
                        mismatches.append(f"differs: {filename}")
            else:
                (staging_dir / filename).write_text(rendered, encoding="utf-8")

        if check:
            if out_path.is_dir():
                for existing in sorted(out_path.iterdir()):
                    if (
                        existing.is_file()
                        and _WORK_FILE_RE.fullmatch(existing.name)
                        and existing.name not in expected_filenames
                    ):
                        mismatches.append(f"unexpected: {existing.name}")
        else:
            for filename in sorted(expected_filenames):
                os.replace(staging_dir / filename, out_path / filename)
            for existing in list(out_path.iterdir()):
                if (
                    existing.is_file()
                    and _WORK_FILE_RE.fullmatch(existing.name)
                    and existing.name not in expected_filenames
                ):
                    existing.unlink()
    finally:
        if staging_dir is not None:
            shutil.rmtree(staging_dir, ignore_errors=True)

    # unknownEscapes and unclosedScopes are enforced to 0 by strict=True + active_scopes assertion.
    decode_summary = {
        "pybycusCommit": pybycus_commit,
        "pybycusDirty": pybycus_dirty,
        "workCount": len(raw_files),
        "totalLines": total_lines,
        "spanLineCount": total_span_lines,
        "scopeCounts": {
            k: total_scope_counts[k]
            for k in sorted(total_scope_counts, key=lambda x: int(x) if x.isdigit() else x)
        },
        "fontCounts": {
            k: total_font_counts[k]
            for k in sorted(
                total_font_counts,
                key=lambda x: (0, int(x)) if x.isdigit() else (1, x),
            )
        },
        "ambiguousQuoteCount": total_ambiguous_quotes,
        "contextVsToggleDisagreements": total_quote_disagreements,
        "unbalancedQuoteSites": unbalanced_quote_sites,
        "danglingCombiningMarks": all_dangling_mn,
        "unknownEscapes": 0,
        "unclosedScopes": 0,
    }

    if manifest_path is not None:
        manifest_file = Path(manifest_path).resolve()
        if check:
            if not manifest_file.is_file():
                mismatches.append("missing: manifest.json")
            else:
                with open(manifest_file, encoding="utf-8") as f:
                    existing_manifest = json.load(f)
                if existing_manifest.get("decode") != decode_summary:
                    mismatches.append("differs: manifest.json (decode section)")
        else:
            if manifest_file.is_file():
                with open(manifest_file, encoding="utf-8") as f:
                    manifest = json.load(f)
            else:
                manifest = {"schemaVersion": 2}
            manifest["decode"] = decode_summary
            manifest_file.parent.mkdir(parents=True, exist_ok=True)
            with open(manifest_file, "w", encoding="utf-8") as f:
                json.dump(manifest, f, ensure_ascii=False, indent=2)
                f.write("\n")

    return decode_summary, mismatches


def parse_args(argv=None):
    defaults = _default_paths()
    parser = argparse.ArgumentParser(
        description="Stage 2 deterministic Beta Code decoder (raw/*.json -> works/*.json)."
    )
    parser.add_argument(
        "--raw-dir",
        default=str(defaults["raw_dir"]),
        help=f"Input directory containing raw/latXXXX.YYY.json (default: {defaults['raw_dir']}).",
    )
    parser.add_argument(
        "--out-dir",
        default=str(defaults["out_dir"]),
        help=f"Output directory for decoded works/latXXXX.YYY.json (default: {defaults['out_dir']}).",
    )
    parser.add_argument(
        "--manifest",
        default=str(defaults["manifest"]),
        help=f"Path to manifest.json to update/verify decode stats (default: {defaults['manifest']}).",
    )
    parser.add_argument(
        "--pybycus",
        default=None,
        help="Optional path to pybycus repo root (also checks PYBYCUS_DIR env var and sibling ../pybycus).",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        default=False,
        help="Verify byte-for-byte reproducibility against existing works/ and manifest.json without writing.",
    )
    parser.add_argument(
        "--allow-dirty",
        action="store_true",
        default=False,
        help="Allow decoding even when the pybycus repo has uncommitted changes (records pybycusDirty=true).",
    )
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    summary, mismatches = run_decode(
        raw_dir=args.raw_dir,
        out_dir=args.out_dir,
        manifest_path=args.manifest,
        pybycus_dir=args.pybycus,
        check=args.check,
        allow_dirty=args.allow_dirty,
    )
    if args.check:
        if mismatches:
            print(
                f"Reproducibility check FAILED ({len(mismatches)} mismatch(es)):",
                file=sys.stderr,
            )
            for item in mismatches[:20]:
                print(f"  {item}", file=sys.stderr)
            return 1
        print(
            f"Reproducibility check PASSED: {summary['workCount']} works "
            f"({summary['totalLines']:,} lines) and manifest.decode byte-for-byte identical."
        )
        return 0

    print(
        f"Decoded {summary['workCount']} works ({summary['totalLines']:,} lines, "
        f"{summary['spanLineCount']:,} span lines) to {args.out_dir}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
