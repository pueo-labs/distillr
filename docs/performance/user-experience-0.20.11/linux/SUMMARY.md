# Cross-platform user-experience evidence

- Repository: `pueo-labs/distillr`
- Commit: `70629e4362f72a5d5645a79177514050301bf0ca`
- Project version: `0.20.11`
- Runner: `Linux` / `X64` / `GitHub Actions 1000013285`
- Workflow run: `47924547855` attempt `1`
- Clean install: local wheel, PyPI dependencies, cache disabled
- Fresh-process and export samples: 20 measured plus 1 warmup
- Timings: advisory

## Installation and artifacts

| Measurement | Value |
|---|---:|
| Clean install | 1.40 s |
| Installed environment | 375.66 MiB |
| Installed distributions | 73 |
| Wheel | 1.28 MiB |
| Sdist | 1.08 MiB |

## Fresh-process and export operations

| Operation | First start | p50 wall | p95 wall | Peak RSS |
|---|---:|---:|---:|---:|
| cli_version | 1.63 s | 558.1 ms | 589.2 ms | 78.62 MiB |
| cli_help | 548.2 ms | 550.1 ms | 568.8 ms | 77.73 MiB |
| export_bundle | 1.19 s | 1.16 s | 1.21 s | 98.50 MiB |
| export_okf | 4.97 s | 5.24 s | 5.37 s | 89.97 MiB |
