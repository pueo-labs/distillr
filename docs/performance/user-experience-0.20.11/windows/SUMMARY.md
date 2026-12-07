# Cross-platform user-experience evidence

- Repository: `pueo-labs/distillr`
- Commit: `70629e4362f72a5d5645a79177514050301bf0ca`
- Project version: `0.20.11`
- Runner: `Windows` / `X64` / `GitHub Actions 1000013284`
- Workflow run: `47924547855` attempt `1`
- Clean install: local wheel, PyPI dependencies, cache disabled
- Fresh-process and export samples: 20 measured plus 1 warmup
- Timings: advisory

## Installation and artifacts

| Measurement | Value |
|---|---:|
| Clean install | 14.18 s |
| Installed environment | 215.97 MiB |
| Installed distributions | 75 |
| Wheel | 1.29 MiB |
| Sdist | 1.09 MiB |

## Fresh-process and export operations

| Operation | First start | p50 wall | p95 wall | Peak RSS |
|---|---:|---:|---:|---:|
| cli_version | 2.63 s | 634.5 ms | 660.4 ms | 85.59 MiB |
| cli_help | 683.9 ms | 636.9 ms | 692.2 ms | 84.66 MiB |
| export_bundle | 1.80 s | 1.85 s | 1.95 s | 117.61 MiB |
| export_okf | 30.88 s | 29.96 s | 39.61 s | 115.54 MiB |
