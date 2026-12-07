# Cross-platform user-experience evidence (0.20.11)

This record publishes the three-OS hosted clean-install, artifact-size,
fresh-process startup, and 1,000-source export receipts for `distillr 0.20.11`
(`commit 70629e4362f72a5d5645a79177514050301bf0ca`). Every measured operation
ran 20 samples after 1 warmup in a fresh child process with fail-closed network
isolation and zero metered API calls.

Timings from public hosted runners remain advisory. Clean installation,
uninstallation, source integrity, authoritative-corpus immutability, operation
completion, and deterministic output digest stability are the validated claims.

## Provenance

- Release: `distillr==0.20.11`
- Commit: [`70629e4362f72a5d5645a79177514050301bf0ca`](https://github.com/pueo-labs/distillr/commit/70629e4362f72a5d5645a79177514050301bf0ca)
- Workflow: [`User-experience evidence` run 47924547855](https://github.com/pueo-labs/distillr/actions/runs/47924547855), attempt 1
- Profile: seed `20260711`, export scale `1000`, 20 measured samples, 1 warmup, Python `3.15.2`
- Normalized source fingerprint SHA-256: `6b804dabea5673f14bfe3931b2d4efd6d668dce52b83954aaeb2c4de70c82392`

| Host | Runner | Manifest | Summary | Raw receipt |
|---|---|---|---|---|
| Linux (X64) | `GitHub Actions 1000013285` | [`MANIFEST.json`](user-experience-0.20.11/linux/MANIFEST.json) | [`SUMMARY.md`](user-experience-0.20.11/linux/SUMMARY.md) | [`user-experience.json`](user-experience-0.20.11/linux/user-experience.json) |
| macOS (ARM64) | `GitHub Actions 1000013283` | [`MANIFEST.json`](user-experience-0.20.11/macos/MANIFEST.json) | [`SUMMARY.md`](user-experience-0.20.11/macos/SUMMARY.md) | [`user-experience.json`](user-experience-0.20.11/macos/user-experience.json) |
| Windows (X64) | `GitHub Actions 1000013284` | [`MANIFEST.json`](user-experience-0.20.11/windows/MANIFEST.json) | [`SUMMARY.md`](user-experience-0.20.11/windows/SUMMARY.md) | [`user-experience.json`](user-experience-0.20.11/windows/user-experience.json) |

Archived manifest SHA-256 digests:

- Linux: `1725c65a09c308f40a72e343d636136248fc987deaf06e3ab993f5c9005df621`
- macOS: `89c6306b3484e98529c0b760a747442fb7288f075837f4979a8ccfee0589d39b`
- Windows: `8f435e79757c6493a098f95d4c25bfdecb4ffd6047c2e71a371305d57170e1b9`

## Clean install and artifact sizes

| Host | Clean install | Installed env | Distributions | Wheel | Sdist |
|---|---:|---:|---:|---:|---:|
| Linux (X64) | 1.40 s | 375.66 MiB | 73 | 1.28 MiB | 1.08 MiB |
| macOS (ARM64) | 2.37 s | 263.00 MiB | 73 | 1.28 MiB | 1.08 MiB |
| Windows (X64) | 14.18 s | 215.97 MiB | 75 | 1.29 MiB | 1.09 MiB |

## Fresh-process startup and 1,000-source export timings (advisory)

| Operation | Linux p50 / p95 | macOS p50 / p95 | Windows p50 / p95 |
|---|---:|---:|---:|
| `cli_version` | 558.1 ms / 589.2 ms | 504.8 ms / 551.3 ms | 634.5 ms / 660.4 ms |
| `cli_help` | 550.1 ms / 568.8 ms | 461.1 ms / 540.5 ms | 636.9 ms / 692.2 ms |
| `export_bundle` (1,000 sources) | 1.16 s / 1.21 s | 1.37 s / 1.67 s | 1.85 s / 1.95 s |
| `export_okf` (1,000 sources) | 5.24 s / 5.37 s | 5.17 s / 6.65 s | 29.96 s / 39.61 s |

## Comparison against 0.20.9 hosted baseline

- Hosted Windows 1,000-source `export_okf` median improved from `34.47 s` in
  `0.20.9` (`run 47271327716`) to `29.96 s` in `0.20.11` (`-13.1%` median wall
  time) following the `0.20.10` no-follow stat reuse in Windows confined reads,
  while retaining all confinement checks, atomic publication, and stable output
  digests across all 20 samples.
- Hosted Linux `export_okf` median moved from `5.48 s` to `5.24 s`; macOS was
  `5.17 s`.
- All 4 operations recorded `all_result_digests_stable = true`,
  `authoritative_corpus_unchanged = true`, and
  `source_integrity_unchanged = true` on every host, with byte-identical Linux
  and macOS output digests across all 4 operations.

## Scope limits

These receipts cover clean wheel installation, uninstallation, artifact size,
cold-start CLI invocations, and 1,000-source deterministic bundle and OKF
exports. Onboarding, assistive-technology review, and live paper/video/site
journeys remain tracked separately in [`ROADMAP.md`](../../ROADMAP.md).
