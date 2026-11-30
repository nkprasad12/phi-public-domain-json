# PHI 5.3 Extraction & Decoding Pipeline

## Stage 1: Raw Extractor (`extract_raw.py`)

`extract_raw.py` extracts lossless raw Beta Code JSON (`schemaVersion: 2`, `layer: "raw"`) for strictly allowlisted public-domain (`<= 1930`) works directly from a local PHI 5.3 CD-ROM directory into the local, gitignored `raw/` directory and writes `manifest.json`.

> **Note:** `raw/` is not committed to this repository (see `.gitignore`). To verify that your local extraction matches the inputs used to build `works/`, run `sha256sum -c checksums/raw_sha256.txt` after Stage 1.

### Quick Start (Personal Machine with PHI 5.3 CD-ROM)

```bash
python3 scripts/extract_raw.py \
  --cd-dir /path/to/PHI5_CD \
  --pybycus /path/to/pybycus

# Verify byte-for-byte match against recorded Stage 1 checksums
sha256sum -c checksums/raw_sha256.txt
```

By default this runs in strict PD mode (`396` `PD_STRICT` works with `publishedYear <= 1930`, skipping `10` `PD_REPRINT` works and inline-quoted `1017.017`).

### Useful Flags

- `--works 0684.001,1348.001 --manifest /tmp/partial.json` — extract a specific subset of allowlisted works for quick spot-checking (requires an explicit `--manifest` path so the repo's `manifest.json` is not overwritten).
- `--include-reprints --out-dir /tmp/reprints --manifest /tmp/reprints.json` — include the `10` `PD_REPRINT` works after verifying their editions (requires explicit non-default `--out-dir` and `--manifest`).
- `--include-inline-quoted` — include `1017.017` (Seneca _Ex Cleanthe versus_).
- `--allow-missing-bib` — proceed even if `LAT9999.TXT` is absent (default: fail loudly).
- `--out-dir` / `--manifest` / `--allowlist` — override default output and allowlist paths.

## Stage 2: Deterministic Decoder (`decode_works.py`)

`decode_works.py` decodes every locally extracted `raw/latAAAA.WWW.json` into `works/latAAAA.WWW.json` (`schemaVersion: 2`, `layer: "work"`) using `pybycus.beta.BetaCode(default="l")` in strict mode (`strict=True`), and updates the `"decode"` section of `manifest.json`.

```bash
python3 scripts/decode_works.py --pybycus /path/to/pybycus
```

`--pybycus` is optional if `pybycus` is installed on `PYTHONPATH`, pointed to by `PYBYCUS_DIR`, or located at `../pybycus`.

### Reproducibility & Dirty-Tree Guard

- `--check` — regenerates all works in memory from local `raw/` and verifies byte-for-byte identity against `works/*.json` AND `manifest.json` (`"decode"`), exiting non-zero on any drift.
- By default, `decode_works.py` refuses to write if `pybycus` has uncommitted changes (`git status --porcelain`). Pass `--allow-dirty` during local iteration (recorded as `"pybycusDirty": true` in `manifest.json`).

## Running Unit Tests

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/path/to/pybycus \
  python3 -m unittest discover -s scripts -v
```
