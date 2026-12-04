# CSV Apply security threat model and architecture decision

- Status: Accepted for the current release
- Decision date: 2026-12-01
- Scope: CSV import preview and any future database-apply capability
- Current implementation baseline: `d67a0e280529ddc726d23ac5a254088a19c03c3a`

## 1. Decision

The supported CSV workflow is **read-only preview only**.

No CSV write API is shipped in the runtime `cpu_data` package, and the CLI exposes no apply command. The existing apply implementation is retained exclusively as a test harness under `backend/tests/support/` so transaction, rollback, stale-preview, schema, and idempotency behavior can be regression-tested against disposable SQLite databases.

The test harness is not a production security boundary. Its path, link, and file-identity checks are defense-in-depth regression checks only. They must not be cited as proof that a production Apply feature is safe.

A production Apply feature is **not approved by this decision**. It must remain absent until the requirements in section 6 are implemented and independently reviewed.

## 2. Assets and trust boundaries

| Asset | Required protection |
| --- | --- |
| Configured user database (`cpu.db`) | Must never be modified by CSV preview or test harness |
| CPU records and identity keys | No partial batch writes; no silent overwrite of unrelated records |
| CSV source bytes | Treat as untrusted; enforce byte, row, and column limits; preserve source hash |
| Preview snapshot | Reject stale updates and ambiguous/invalid rows |
| Provenance | Keep source name, retrieval time, profile, and SHA-256 distinguishable from verified facts |
| Test databases | Disposable, isolated from the configured application database |

Trust boundaries:
- CSV bytes, headers, values, and provenance supplied by a caller are untrusted.
- Existing application database contents are trusted only after the read-only schema and identity checks required by the preview path.
- The operating system temporary directory is shared mutable storage and is not a suitable production staging boundary.
- A process running as the same OS user, administrator, or root can generally modify that user's files or interfere with that user's process. Protection against a fully compromised same-user account is outside the current application's threat model.

## 3. Threat scenarios and current disposition

| Threat | Current control | Status |
| --- | --- | --- |
| Oversized or pathological CSV input | 50 MiB, 100,000 data-row, and 128-column limits; strict decoding and CSV parsing | Implemented for preview |
| Malformed values, duplicate identities, ambiguous matches | Mapper validation and explicit row statuses | Implemented for preview |
| Preview becomes stale before an apply | Existing-record fingerprint and stale-preview checks in test harness | Test-only regression coverage |
| Partial batch update after a row fails | SQLite transaction and rollback in test harness | Test-only regression coverage |
| Symlink/reparse-point or hard-link target substitution | Best-effort path and link checks in test harness | Not a production security guarantee |
| Path replacement between validation and SQLite open | Before/after path identity comparison in test harness | Detects some races only; residual TOCTOU remains |
| Replacement after SQLite opens, or path swapped back during open | Python sqlite3 public API does not expose the native SQLite file handle for identity comparison | Not solved |
| Another local user modifying a shared temporary directory | Current harness uses OS temporary storage for disposable tests | Not a production isolation design |
| Same-user malicious process / administrator / root | Not defended against | Out of scope |

## 4. TOCTOU analysis

The current test harness performs lexical path checks, rejects observed symbolic links and Windows reparse points, rejects multi-link files, and compares device/inode identity before and after SQLite opens the path.

This detects several deterministic substitution cases, but it does not make the check and SQLite open atomic. In particular:
- the target can be replaced after the pre-open check;
- the target can be swapped during SQLite open and the original path restored before the post-open check;
- path metadata is not proof of the identity of the file object held by SQLite;
- platform-specific identity fields may have different guarantees, and a zero or unstable inode value is not a portable security primitive.

Therefore, the current checks are useful regression tests but **must not be described as complete TOCTOU protection**.

## 5. Why production Apply remains disabled

A safe production implementation needs a security boundary that is stronger than a path under the OS temporary directory. Merely adding more `lstat`, `samefile`, inode, or reparse-point checks leaves a race between validation and SQLite opening the path.

Python's standard `sqlite3.connect(path)` API opens by pathname and does not accept an already-validated OS file handle. Consequently, portable Python-level checks cannot prove that SQLite is using the exact file object previously inspected.

Keeping Apply out of the runtime package is currently safer and simpler than shipping a write path whose core file-identity guarantee cannot be established.

## 6. Mandatory requirements before any production Apply proposal

All items below are release gates, not optional hardening suggestions.

1. **Private staging location**
   - Use an application-owned directory under the user's private application-data area, never the shared system temporary directory.
   - Create it with restrictive owner-only permissions: POSIX mode equivalent to 0700; on Windows, an explicit DACL limited to the current user and required system principals.
   - Verify directory ownership, permissions, and reparse/symlink status at creation and use.
2. **Exclusive staging-file creation**
   - Create each staging database exclusively; never open or reuse an attacker-supplied pre-existing path.
   - Reject links, reparse points, unexpected file types, and unexpected hard-link counts.
   - Keep the staging directory and file inaccessible to other local user accounts.
3. **File-object identity**
   - The database open operation must be bound to the exact validated file object, not merely a pathname.
   - Use a reviewed native SQLite VFS or native helper that opens/validates the OS handle and guarantees SQLite operates on that same object. If this cannot be delivered and tested on every supported OS, production Apply remains disabled.
4. **Database safety**
   - Never target the configured live database directly.
   - Apply only to a disposable staging copy or a separately created candidate database.
   - Validate the full schema, constraints, identity uniqueness, foreign keys, and integrity before and after import.
   - Use one transaction for the complete batch; any failure must roll back all changes.
5. **Freshness and provenance**
   - Bind the preview to the exact source SHA-256, mapping profile, target database snapshot, and schema version.
   - Revalidate all expected existing-record fingerprints immediately before applying.
   - Persist provenance only through a separately reviewed schema migration; until then, do not imply it is durably stored.
6. **Publication**
   - Do not overwrite the live database in place.
   - Publish a fully validated candidate through an atomic, platform-reviewed replacement procedure with a recoverable backup and explicit recovery path.
   - Define behavior for open handles, concurrent application instances, power loss, and filesystem limitations.
7. **Operational controls**
   - Require explicit user confirmation showing source, row counts, target, and expected changes.
   - Provide dry-run, audit output, cancellation semantics, and clear failure reporting.
   - No network fetch or external source access may be hidden inside the apply operation.
8. **Verification**
   - Add adversarial tests for link/reparse substitution, directory replacement, file replacement before/during/after open, hard links, permissions, concurrent processes, crash/power-loss recovery, and all supported filesystems.
   - Test on Windows, macOS, and Linux locally. Do not use GitHub Actions for this project.
   - Have the native open/VFS boundary independently reviewed before enabling the runtime API.

## 7. Acceptance criteria for the current release

- Runtime `cpu_data.application.csv_import` exposes preview only.
- No runtime `apply_csv_import`, result type, or CLI apply command exists.
- Test-only apply code remains under `backend/tests/support/` and is excluded by the setuptools package finder (`where = ["src"]`, `include = ["cpu_data*"]`).
- CSV preview remains read-only and retains the existing resource limits.
- No production write to the user's configured database is performed.
- PR remains Draft until the user explicitly decides otherwise.

## 8. Revisit trigger

Revisit this decision only when there is a concrete requirement for users to apply CSV imports and an implementation can satisfy every mandatory gate in section 6. Until then, improving preview accuracy, provenance display, and diagnostics is preferred over enabling database writes.

---

確認日：2026-12-01。


## 9. Developer-side disposable CSV + PassMark staging utility (2026-12-03)

A separate repository tool, `tools/csv_passmark_batch.py`, may be used for a controlled local batch check. It does not change the production-Apply decision above.

- It reads the CSV through the existing bounded, strict CSV parser.
- It fetches the public PassMark `/cpu-list/all` page once and matches only exact normalized CPU names.
- A single exact match replaces the CSV `CPU Mark` with the fetched PassMark score. Missing matches, missing scores, or multiple PassMark matches preserve the CSV score and are reported. Duplicate CSV names and invalid rows are excluded from the staging database.
- It creates a new database in a `TemporaryDirectory`, redirects the database module to that generated path for the duration of the run, verifies the database, restores the configured database path, and deletes the temporary directory.
- The utility does not accept a database path, does not read or write the configured production database, does not publish or replace a database, and is not part of the installed `cpu_data` runtime package.
- It writes a separate JSON report with the source SHA-256 and row-level matching diagnostics. Existing report files are not overwritten.

This is a developer convenience for a disposable local staging run, not a production security boundary. The OS temporary directory is not treated as a private production staging location; protection against a malicious same-user process is not claimed. Do not retain, publish, or promote this temporary database as a production candidate. The runtime CSV preview-only acceptance criteria and all mandatory requirements for any future production Apply remain unchanged.

The new utility's regression tests must run locally on supported platforms. Until the user reports the test result, the implementation is not considered verified.

確認日：2026-12-03。
