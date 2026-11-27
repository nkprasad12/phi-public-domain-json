# PHI 5.3 Stage 1 Raw Extractor

`extract_raw.py` extracts lossless raw Beta Code JSON (`schemaVersion: 2`, `layer: "raw"`) for strictly allowlisted public-domain (`<= 1930`) works directly from a local PHI 5.3 CD-ROM directory into `raw/` and writes `manifest.json`.

## Quick Start (Personal Machine with PHI 5.3 CD-ROM)

```bash
python3 scripts/extract_raw.py \
  --cd-dir /path/to/PHI5_CD \
  --pybycus /path/to/pybycus
```

By default this runs in strict PD mode (`396` `PD_STRICT` works with `publishedYear <= 1930`, skipping `10` `PD_REPRINT` works and inline-quoted `1017.017`).

### Useful Flags

- `--works 0684.001,1348.001 --manifest /tmp/partial.json` — extract a specific subset of allowlisted works for quick spot-checking (requires an explicit `--manifest` path so the repo's `manifest.json` is not overwritten).
- `--include-reprints --out-dir /tmp/reprints --manifest /tmp/reprints.json` — include the `10` `PD_REPRINT` works after verifying their editions (requires explicit non-default `--out-dir` and `--manifest`).
- `--include-inline-quoted` — include `1017.017` (Seneca _Ex Cleanthe versus_).
- `--allow-missing-bib` — proceed even if `LAT9999.TXT` is absent (default: fail loudly).
- `--out-dir` / `--manifest` / `--allowlist` — override default output and allowlist paths.

## Running Unit Tests

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/path/to/pybycus \
  python3 -m unittest discover -s scripts -v
```
