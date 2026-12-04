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

## Guarded production enrichment

The separate `apply_passmark_csv_enrichment.py` command applies the complete
13-column PassMark Mega List export to exact-matched existing CPU records. It is
not the staging utility above and does not insert new CPUs.

Preview only (default):

```powershell
python .\tools\apply_passmark_csv_enrichment.py "D:\ダウンロード\cpu_benchmarks.csv"
```

Apply after reviewing the preview:

```powershell
python .\tools\apply_passmark_csv_enrichment.py "D:\ダウンロード\cpu_benchmarks.csv" --apply
```

The apply path requires the exact confirmation phrase shown by the program.
Before writing, it creates a non-overwriting SQLite online backup and verifies
that the backup matches the active database snapshot.

Rules:

- Matches only canonical CPU names or exact aliases in the `passmark` source namespace; no fuzzy matching.
- Applies Number of Sockets, Cores, Price, CPU Mark, CPU Value, Thread Mark,
  Thread Value, TDP (W), Power Perf., Test Date, Socket, and Category.
- Blank, NA, and Unknown-like values preserve the existing database value.
- Populated CSV values replace the corresponding field, including CPU Mark.
- Never inserts new CPU rows, changes canonical names, or reassigns source aliases.
- Rejects ambiguous/error rows and stale previews; applies all eligible changes in one transaction.
- Verifies SQLite integrity, foreign keys, and unchanged CPU count before commit and verifies the database after commit.
- A backup remains available if post-apply verification reports a problem.

The CSV does not provide CPU thread count, base/boost clock, family, process
node, memory-support, or iGPU fields. Those attributes remain unchanged.


## CPUVault normalization and read-only comparison

Normalize the repository's CPUVault export into a stable interchange CSV:

```powershell
python .\tools\normalize_cpuvault_csv.py --csv .\cpuvault_cpu_database.csv
```

The default output is `cpuvault_cpu_database_normalized.csv`, with a companion
`cpuvault_cpu_database_normalized_summary.json`. The source CSV is not changed.

Compare the normalized data with the local CPU database:

```powershell
python .\tools\compare_cpuvault_csv.py --csv .\cpuvault_cpu_database_normalized.csv
```

The comparison opens the configured CPU database read-only and writes review
reports only. It does not apply any CPUVault values to the database.

Important mapping rules:

- The original CPU model name and model-identifying suffixes are preserved.
- Numeric columns are preferred over their display-text counterparts.
- P-core / E-core composition is retained separately as `core_configuration`.
- CPUVault's `SCORE_NUM` is stored as `cpuvault_score`; it is not PassMark CPU Mark.
- CPUVault tier, release year, L3 cache, MSRP, score-per-dollar, and score-per-watt
  remain source-specific fields and are not silently mapped to unrelated DB fields.
- No fuzzy match is automatically accepted.


## AMD official processor catalogue acquisition

Fetch the public AMD processor specification table into a staging CSV:

```powershell
python .\tools\fetch_amd_official_catalog.py
```

The default source is AMD's official desktop/laptop/workstation processor
specification catalogue. Additional official AMD catalogue pages can be supplied
with repeated `--url` arguments. Each URL must use HTTPS on `amd.com`.
The tool makes one GET request per supplied catalogue page; it does not crawl
individual product pages.

The output CSV is suitable for the existing read-only import preview:

```powershell
cpu-lookup csv preview .\amd_official_catalog.csv --source-name amd --profile amd-official --retrieved-at "<ISO-8601 timestamp>"
```

The source-specific product ID is retained in the CSV; the retrieval timestamp
and per-page row counts are recorded in the summary JSON for audit. The tool never opens, migrates, or writes the
configured CPU database. Output
files are never overwritten; choose new paths if they already exist.
