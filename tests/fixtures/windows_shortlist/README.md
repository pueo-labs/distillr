# Windows shortlist native qualification (held test artifacts)

These exact generated-fixture sources are intentionally not imported by the
Distillr package or released as a native backend. They use .py.txt to keep
the standalone, frozen native ABI experiment separate from importable test
support and production code; the discovered pytest wrapper verifies both
artifact hashes before executing them as isolated Python source. No lint or
type-check configuration is modified. Do not enable production behavior
based on this fixture.

The existing Windows smoke job already runs the ordinary pytest suite.
The wrapper runs only on x64 Windows (the subprocess also verifies the
native, non-emulated process architecture), on the actual temporary
filesystem, with a 120-second subprocess timeout. It uses only fresh
generated temp paths and a narrow process environment. No admin, developer
mode changes, downloads, network, models, user data, or new CI jobs are
required. The host must provide a fixed local NTFS volume. An unavailable
symlink privilege or junction fixture is reported as HOLD/skip; any actual
failure/error remains a failing test. A skipped fixture is not a pass.
Linux/macOS and ARM64 are explicitly not evidence for this native adapter.
The harness returns an explicit synthetic-only receipt; the adapter cannot
turn production shortlist replay on.

Candidate source contracts to test:
- fixed drive/volume identity, local NTFS, parent-handle relative
  NtCreateFile, no reparse, exact file-ID/link/size, bounded EOF;
- exclusive temporary create and no-replace immutable native rename,
  exact reuse only, confined mutable pointer replacement;
- actual cross-process byte-zero lock interoperability in both directions,
  plus ledger append/rejection and generated sentinel checks.

Remaining before production Windows parity: actual native ABI/test results,
independent repeated mixed-reparse/concurrent ancestor and pointer attacks,
private ACL/owner qualification, secure missing-root and child creation with
exact preflight identity, compatible legacy-ledger refusal and shared strict
JSON/cost receipt integration, actual bounded native I/O cancellation and
cleanup/recovery (the fixture timeout is not a product cancellation proof),
and native ARM64 qualification. Pointer replacement does not implement an
expected-target-ID compare-and-swap, and no cross-pointer transaction or
power-loss durability is claimed. NTFS filters and unusual filesystem
policies must fail closed. Exact production POSIX path remains unchanged;
Windows preview/replay remains explicitly held.

Source references: [NtCreateFile](https://learn.microsoft.com/windows-hardware/drivers/ddi/ntifs/nf-ntifs-ntcreatefile),
[OBJECT_ATTRIBUTES](https://learn.microsoft.com/windows/win32/api/ntdef/ns-ntdef-_object_attributes),
[FILE_RENAME_INFORMATION](https://learn.microsoft.com/windows-hardware/drivers/ddi/ntifs/ns-ntifs-_file_rename_information),
[LockFileEx](https://learn.microsoft.com/windows/win32/api/fileapi/nf-fileapi-lockfileex).

To run just the fixture on an authorized native x64 Windows host:

    uv run --frozen pytest -q -rs tests/unit/pipeline/test_windows_shortlist_native_held.py

No automatic production activation is provided.
