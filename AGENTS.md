# Distillr

Distillr is a Python research desk for people and agents: capture current
sources, analyze and verify receipts, and maintain an inspectable
plain-Markdown corpus. Native corpus files under `library/` are authoritative;
MCP, agent packages, exports, and indexes are views. Read [README.md](README.md)
and the active and next rows in [ROADMAP.md](ROADMAP.md) before editing.

## Layout and seams

- Entry points (`distill/cli.py`, `distill/commands/`, `distill/mcp/`) stay
  thin; reuse `distill/pipeline/` and the `claims`, `concepts`, and `library`
  domain owners while preserving import-linter contracts in `pyproject.toml`.
- Application config lives in `distill/config.py`; provider routing, calls,
  retries, pricing, and cost policy live in `distill/llm/`; run accounting
  belongs in `distill/pipeline/costs.py` (no off-ledger calls or second
  fallback ladder).
- Preserve confined filesystem operations in `distill/library/`, durable
  append rules in `distill/jsonl.py`, child-process controls in
  `distill/process_security.py`, lazy CLI imports, and sequential artifact and
  report publication (bounded paper-analysis workers are a deliberate exception).
- Sources of truth: `README.md`, `ROADMAP.md`, `docs/design/`, tests, and
  lockfiles. Source, tests, configuration, lockfiles, and release history
  outrank prose. Distinguish planned, implemented, tested, shipped, and
  live-validated behavior.
- Agent scratch directory: `.agent/` (gitignored). Keep secrets out and
  promote durable decisions into tracked files.

<!-- agent-baseline v1. Shared across repositories. Edit the canonical copy, not this block. -->
## Working agreements

### Start tidy, stop tidy
Work here may come from several agent tools, and sessions can end partway through a task.
- **Check first.** Before new work, run `git fetch --prune`, then check `git worktree list`, local and remote branches, and open PRs. Finish, merge or park leftover work instead of starting a parallel attempt. Squash merges hide merged work from ancestry, so check PR state, not only `git branch --merged`.
- **Checkpoint and hand off.** Commit and push at meaningful checkpoints. Before stopping, leave a short handoff note in the PR or commit message saying what is done and what is next.
- **Keep the tree clean.** Fixtures, scratch scripts, logs and generated output go only in the designated test or temp locations or this repository's gitignored agent scratch directory. Remove scratch artifacts before finishing.
- **Leave no orphans.** Merge promptly, delete merged branches, and close finished PRs and issues. Remove a worktree or branch only once its work is merged or pushed, never with `--force`. Run `git worktree prune` for entries whose directories are gone.
- **Goal state.** One `main` with CI passing. Never leave `main` red or work stranded on a side branch.
- **Ask when unclear.** If it is unclear whether leftover work should be finished, kept or removed, stop and ask instead of guessing.

### Evidence over assertion
- Done means the repository's own checks pass on the exact revision and the evidence matches the claim: a test, a smoke run, a measurement. Say which commands ran and what they showed.
- The author of a change never certifies its own work. Tests you wrote or changed are judged by CI or an independent reviewer, not by your summary.
- Never weaken, skip or delete a check, test or lint rule to get green. Fix the root cause, or stop and report.

### Stay current
- Use the latest stable release of dependencies, toolchains, actions and base images. Pins and lockfiles exist for reproducibility and are bumped by automation; they are never a reason to stay on an old version.
- Never downgrade or pin back to make CI pass. A hold needs a reason, a linked upstream issue and an expiry date, and is tracked as debt.
- Fix security advisories by updating.

### Privacy, spend and CI
- Privacy first: no telemetry, analytics or phone-home code. Network calls only for the product's stated purpose.
- No paid service calls, cloud resources or new spend without the owner's explicit approval. Add a dependency only with a stated need.
- Private repositories run CI only on the self-hosted runners, with no hosted fallback. Public repositories never use self-hosted runners.
- Never cancel CI runs, and never set `cancel-in-progress: true`.

### Writing and attribution
- No AI or tool attribution anywhere: no `Co-authored-by` trailer naming a tool, model or bot, no "Generated with" lines, and no tool names as credit in commits, PRs, issues, release notes, comments or docs.
- No em dashes, en dashes or emoji in anything written to the repository or forge.
- Instruction files name no individuals. Say "the owner" or "the maintainer".
<!-- end agent-baseline v1 -->

## Verify

Run the repository quality gates (matching `.github/workflows/ci.yml`):

```text
uv lock --check
uv sync --frozen
uv run --frozen ruff check .
uv run --frozen ruff format --check .
uv run --frozen pyright --warnings distill/
uv run --frozen lint-imports
uv run --frozen bandit -r distill/ -c pyproject.toml --severity-level medium
uv run --frozen pip-audit --skip-editable
uv run --frozen pytest -q --cov=distill --cov-report=term-missing --cov-fail-under=95
uv run --frozen python scripts/agent_skill_distributions.py --check
uv run --frozen python -m scripts.editorial_skill_distributions --check
```

Toolchain: Python version is pinned in `.python-version`, dependencies and
supported ranges live in `pyproject.toml` and `uv.lock`, and the CI `uv`
version lives in `.github/workflows/ci.yml`. Do not restate toolchain versions
here.

The 1.0 target is 95% branch-only coverage. The pytest gate enforces 95%
combined statement and branch coverage with branch measurement enabled; report
the separate branch-only figure honestly and preserve all Pyright strictness
ratchets without broad `# type: ignore`, vague `Any`, unsafe casts, or weakened
`@deal` contracts.

## Repository gates

- **Offline test boundaries.** Default tests must not spend or depend on
  developer services. Preserve credential and socket guards in
  `tests/conftest.py`; mock local model and hardware probes unless that
  boundary is under test. Live journeys need explicit cost authority and
  separate receipts.
- **Generated files and distributions.** Treat generated corpus files
  (`_Insights.md`, syntheses, corpus `CLAUDE.md` and `AGENTS.md`) as outputs;
  fix the pipeline or rerun the command rather than hand-editing them.
  Regenerate agent distributions from canonical skills and scripts; update
  affected docs, `docs/CHANGELOG.md` (`Unreleased`), roadmap evidence, and
  applicable snapshots.
- **Responsibility to the evidence.** Keep source identity, dates, extraction,
  and interpretation distinct. Preserve material qualifications, uncertainty,
  meaningful disagreement, and collection boundaries. Never silently erase
  history on correction or claim unimplemented selective revision as shipped.
  Use the doctrine's
  [correction and disagreement episode](docs/design/research-desk-doctrine.md#correction-and-disagreement-episode)
  as acceptance evidence.
- **Provider truth.** Local routes (`ollama`, `lmstudio`) still fetch current
  public sources and analyze receipts locally. Implemented cloud routes are
  xAI, Gemini, and opt-in metered Anthropic and OpenRouter; OpenAI is reserved.
  Never claim a route is no-metered without proof (loopback alone is not
  proof); in `no-metered` mode fail closed on ambiguous billing. Plan-quota
  CLIs stay external candidates until billing proof, ledger, and eval gates
  exist; treat Copilot CLI as credit-metered unless proven otherwise.
- **Agentic balance.** Use deterministic rules only for structure and ground
  truth (schemas, URL/path safety, exact receipts, cost refusal, action ids,
  approval classes, verifier stop conditions). Use model judgment for semantic
  questions; for irreversible actions let models return per-criterion verdicts
  and let Python aggregate, record, and gate them.
- **Authority.** Publishing, sending, deployment, and irreversible writes
  require the owner's authority. Markdown instructions never enforce spend caps
  or substitute for runtime gates.

### Issue closure

Before closing an issue by hand, or merging a change whose closing keywords
will close it, comment on that issue with: what changed, the commit or PR, the
checks that actually ran and their results, any skipped checks or material
limits, and the user-visible outcome against acceptance criteria. Leave the
issue open if acceptance criteria remain unmet. Keep combined coverage distinct
from branch-only coverage, offline checks distinct from research-quality eval,
and shipped behavior distinct from live validation.

## Deeper docs

- [README.md](README.md) and [ROADMAP.md](ROADMAP.md)
- [Research-desk doctrine](docs/design/research-desk-doctrine.md) and
  [architecture](docs/architecture.md)
- [Contributing and quality gates](docs/CONTRIBUTING.md#quality-gates)
- [Security](docs/SECURITY.md) and [interoperability](docs/interoperability.md)
