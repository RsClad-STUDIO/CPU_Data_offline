# CSV + PassMark one-shot staging utility

This repository tool reads a CSV, fetches the public PassMark CPU list once
(`https://www.cpubenchmark.net/cpu-list/all`), and imports the CSV records into
a newly created disposable SQLite database for a batch validation run.

Run from the repository root after installing the backend in editable mode:

```powershell
python .\tools\csv_passmark_batch.py "D:\ダウンロード\cpu_benchmarks.csv" --report ".\cpu_passmark_report.json"
```

Optional input controls:

- `--encoding cp932` forces CP932 decoding when the file is known to use it.
- `--delimiter "\\t"` selects tab-separated input; comma is the default and semicolon is also supported.
- The report path must be new. Existing reports are never overwritten.

## Matching and score rules

- Only exact matches after the application's CPU-name normalization are eligible.
- A unique PassMark match replaces the CSV `CPU Mark` value with the fetched PassMark score.
- No match, a missing score, or multiple PassMark rows preserves the CSV score.
- Duplicate normalized CPU names inside the CSV and invalid CSV rows are excluded from the staging database and listed in the report.
- No fuzzy matching is performed.

## Safety boundary

- The utility does not accept a database path. It temporarily redirects the database module to a newly created SQLite file inside a `TemporaryDirectory`.
- The temporary database is schema/integrity-verified and deleted when the run ends.
- The configured production `cpu.db` is not read, changed, migrated, or replaced.
- This is a developer-side disposable staging workflow, not a production CSV Apply feature and not a database-publication mechanism.
- The only network operation is one fetch of the public PassMark `/cpu-list/all` page. It does not run the application's full updater or import the full PassMark catalogue.
- The JSON report records source SHA-256, row counts, exact matches, unmatched CPUs, ambiguous matches, and validation errors.
