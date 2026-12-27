# Official dataset provenance

This project was populated from the challenge-provided `twiggy_genie_v1.zip`.

- 120 restaurants (`R001` to `R120`)
- 3,000 dishes (`D0001` to `D3000`)
- 40 user intents

Untouched source files are stored in `source_official/`. Runtime files in `data/` are normalized for the SQLite schema. IDs and the original intent profile/text/expect values are preserved. The importer is `import_dataset.py`.
