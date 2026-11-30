# PHI Public-Domain Latin JSON

Decoded public-domain Latin texts in structured JSON (`works/`), derived from the Packard Humanities Institute (PHI) Latin Texts CD-ROM (PHI 5.3) and limited to critical editions published in or before 1930 (US public domain).

## Provenance & Scope

- **Source:** Texts in `works/` are derived from the [Packard Humanities Institute (PHI)](https://latin.packhum.org/) CD-ROM #5.3, credited as the source of the digital transcription.
- **Public-domain filter:** Only works whose underlying edition in PHI 5.3 was published in or before **1930** (`PD_STRICT` in `scripts/allowlist.json`, 396 works as of 2026) are included. Post-1930 editions and unverified reprints are excluded.
- **No raw PHI files redistributed:** Intermediate raw Beta Code dumps (`raw/`) are intentionally excluded from this repository and its git history (and gitignored in `.gitignore`). Only decoded, structured work texts (`works/`) and reproducible extraction/decoding tooling (`scripts/`) are published here.
- **Takedown / corrections:** If you believe any text in this repository is not in the public domain or has an attribution error, please open an issue or contact the repository maintainer.

## Reproducibility (Rebuild from Your Own PHI 5.3 CD-ROM)

Anyone with a local copy of the PHI 5.3 CD-ROM and [`pybycus`](https://github.com/nkprasad12/pybycus) (pinned in `manifest.json` under `pybycusCommit`) can reproduce both the intermediate `raw/` extraction and the decoded `works/` JSON byte for byte:

1. **Extract Stage 1 raw Beta Code locally** (writes to gitignored `raw/` and updates `manifest.json`):

   ```bash
   python3 scripts/extract_raw.py \
     --cd-dir /path/to/PHI5_CD \
     --pybycus /path/to/pybycus
   ```

2. **Verify the extracted `raw/` files against the recorded SHA-256 checksums** (`396` files):

   ```bash
   sha256sum -c checksums/raw_sha256.txt
   ```

3. **Run the Stage 2 deterministic decoder** (`raw/` → `works/`) and verify byte-for-byte identity against the committed `works/` files:

   ```bash
   python3 scripts/decode_works.py --pybycus /path/to/pybycus --check
   ```

   To regenerate `works/` in place instead of checking, omit `--check`.

See [`scripts/README.md`](scripts/README.md) for additional CLI flags and unit test instructions.
