# Cross-platform user-experience evidence

- Repository: `pueo-labs/distillr`
- Commit: `70629e4362f72a5d5645a79177514050301bf0ca`
- Project version: `0.20.11`
- Runner: `macOS` / `ARM64` / `GitHub Actions 1000013283`
- Workflow run: `47924547855` attempt `1`
- Clean install: local wheel, PyPI dependencies, cache disabled
- Fresh-process and export samples: 20 measured plus 1 warmup
- Timings: advisory

## Installation and artifacts

| Measurement | Value |
|---|---:|
| Clean install | 2.37 s |
| Installed environment | 263.00 MiB |
| Installed distributions | 73 |
| Wheel | 1.28 MiB |
| Sdist | 1.08 MiB |

## Fresh-process and export operations

| Operation | First start | p50 wall | p95 wall | Peak RSS |
|---|---:|---:|---:|---:|
| cli_version | 1.64 s | 504.8 ms | 551.3 ms | 76.67 MiB |
| cli_help | 629.0 ms | 461.1 ms | 540.5 ms | 75.86 MiB |
| export_bundle | 1.23 s | 1.37 s | 1.67 s | 100.67 MiB |
| export_okf | 6.71 s | 5.17 s | 6.65 s | 89.66 MiB |
