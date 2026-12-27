# Finding a passage after a source has already been selected

The current selector included the expected text in **17 of 20** long
documentation receipts. The earlier selector found it in **8 of 20**.
Nine questions gained a match and none lost one. Three still missed.
This is a check of [issue 145](https://github.com/pueo-labs/distillr/issues/145)
on [22d1668c](https://github.com/pueo-labs/distillr/commit/22d1668c902fc48bc310b347b2e3c57850b09430),
separate from [ranking the sources](ask-retrieval-147.md).

## What to do with the misses

The Windows update question selected the Privr introduction, the question
about disagreement selected the Distill quickstart, and the no-argument
command question selected Ledgerbol's overview. Keep these three as
regression cases when testing section scoring. A reader should still open
the linked source when the excerpt does not resolve a question.

## Documentation sample

Take the first 20 qualifying original projects from the two public account
inventories reviewed on 26 December 2026, sorted case-insensitively by
owner and repository. Require at least 6,500 characters of README text.
The links below pin the exact revisions. Use the raw Markdown, with CRLF
normalized to LF, in the existing site receipt renderer. These are real
project documents rendered locally. No private library or model was used.

Each question and literal target was chosen from a passage toward the
end of the document before running either selector. This deliberately
favors questions about later sections. It is a small convenience sample,
with related projects and no independent human grading. A link or a
number can match even if its explanation is missing. Repeated markers
can match in more than one place. Compare exact case-sensitive substrings
in the two excerpts. A match does not establish answer quality.

| Source | Question | Literal target | Earlier | Current |
| --- | --- | --- | --- | --- |
| [fartapp](https://github.com/blisspixel/fartapp/blob/7d74e6eebf8f7dba311c0322e599cbb830bc4e01/README.md) | What median latency did the persistent NDJSON worker measure? | 3.13 ms | no | yes |
| [fitr](https://github.com/blisspixel/fitr/blob/a48fd8492032d8c1fea68049b4505a161d3691d1/README.md) | Where are memory specifications for roles documented? | docs/roles.md | no | yes |
| [noter](https://github.com/blisspixel/noter/blob/fa98027fd3b8691dbc91a8d6e30c28b001a9636a/README.md) | Which document covers release readiness and native checks? | docs/RELEASE_READINESS.md | no | yes |
| [numinous](https://github.com/blisspixel/numinous/blob/02bf9dc50cfb0485492a71638f9ff83922c407c1/README.md) | Which document explains where the project is heading? | docs/NORTH_STAR.md | no | yes |
| [privr](https://github.com/blisspixel/privr/blob/f78922698bd1b13f617d6c0e1fbddc0c4b8a4917/README.md) | How do users update from the Windows desktop preview? | manual CLI updates | no | no |
| [sealr](https://github.com/blisspixel/sealr/blob/0a49a5f61d7c9d87e590e8ec9d0a59cd7c6914f8/README.md) | How many bounded libFuzzer targets are there? | &#96;16&#96; bounded | no | yes |
| [sealr-validation](https://github.com/blisspixel/sealr-validation/blob/3e417ae4b201d314dddd5baecd3450dc518d92e6/README.md) | Can recorded provenance be checked without contacting GitHub? | without contacting GitHub | no | yes |
| [unpackr](https://github.com/blisspixel/unpackr/blob/09bda23f3eeed1013f4a0cb93dce852cc8b687e6/README.md) | Which flag rechecks the duplicate audit? | &#96;--recheck&#96; | yes | yes |
| [VibeSnake](https://github.com/blisspixel/VibeSnake/blob/48dfaa7483bc1d43cd629ac5ec6e05d4e2822e4f/README.md) | Which keyboard key toggles fullscreen? | F11 | no | yes |
| [when-apes-attack](https://github.com/blisspixel/when-apes-attack/blob/2abdcabad05b87cc15df000f9b6101833962b776/README.md) | Where are physical hardware checks tracked? | docs/PLAYTESTING.md | no | yes |
| [baudtrail](https://github.com/pueo-labs/baudtrail/blob/d5fc4eff58d674852bafc64287712a80c22fde63/README.md) | Which tool verifies all history lab cards? | tools/verify_history.mjs | yes | yes |
| [distillr](https://github.com/pueo-labs/distillr/blob/22d1668c902fc48bc310b347b2e3c57850b09430/README.md) | What should evidence preserve when sources disagree? | unresolved disagreement | no | no |
| [fortransformer](https://github.com/pueo-labs/fortransformer/blob/93f9132cf9c9df69e8ec8a3a5022c4a48412e6b4/README.md) | What construct do the parallel loops use? | do concurrent | yes | yes |
| [homeworky](https://github.com/pueo-labs/homeworky/blob/7aab409f9b841072c446411dad787340cb696e87/README.md) | Which document lists CLI and desktop commands? | docs/cli-and-surfaces.md | yes | yes |
| [ledgerbol](https://github.com/pueo-labs/ledgerbol/blob/a47f971f7b599d281a7599ea11ea9423b84b9e3b/README.md) | What happens if the executable is launched without a command? | safe front-door CLI help | no | no |
| [makey](https://github.com/pueo-labs/makey/blob/1e93b23e1b50ca740ec1d6cfec100e3d0a4c5580/README.md) | Where is the experiment backlog? | docs/experiments.md | yes | yes |
| [qbarrage](https://github.com/pueo-labs/qbarrage/blob/2a3064beed5559d3e49f570bd724652c313f4d2c/README.md) | Is telnet-style play encrypted? | play is cleartext | yes | yes |
| [recon](https://github.com/pueo-labs/recon/blob/a460fe5a49d97716bf498aeaf52d219466cbf4ea/README.md) | Where is the supply chain verification guide? | docs/supply-chain.md | yes | yes |
| [scribe](https://github.com/pueo-labs/scribe/blob/d594297c75b6e320e7c73b8c7122fc91790f53a4/README.md) | Where is the resident voice tray documented? | docs/VOICE.md | yes | yes |
| [SeeFi](https://github.com/pueo-labs/SeeFi/blob/9724e945987f3257401e913c0437b1070740f204/README.md) | Is this certified for safety or medical use? | isn't certified | no | yes |

## Paper check

The [versioned arXiv HTML](https://arxiv.org/html/2605.16562v1) produced
17,023 Markdown characters via `fetch_paper_html("2605.16562v1")`.
The four new questions below reached three targets with the earlier
selector and all four with the current one. The issue reports a 2/4
baseline but does not give those exact questions. This is an independent
check on the same paper. See also the [live answer test](live-validation-0.20.28.md).

| Section selected | Question | Literal target | Earlier | Current |
| --- | --- | --- | --- | --- |
| 5 Corpus coverage and LaTeXML v0.9 | What fraction of arXiv submissions produce at least some HTML? | 97% | no | yes |
| 5 Corpus coverage and LaTeXML v0.9 | What did the largest structural change to LaTeXML improve? | raw LaTeX 3 interpretation | yes | yes |
| 6 A Rust reimplementation of LaTeXML | How many cases did the executable test suite for the Rust reimplementation contain? | 332 cases | yes | yes |
| 6 A Rust reimplementation of LaTeXML | How often did a senior maintainer review residual failures after the seven guardrails? | hourly review | yes | yes |

## Replay details

Use [build_page_document](../../distill/ingestors/sites/_site_render.py)
with the repository name as title, the linked URL for all URL fields,
site name `GitHub`, page type `documentation`, depth zero and the original
README as text. Leave all other strings and lists empty and video off.
For the paper, use the converted Markdown directly.

Create one [LongReceiptProbe](../../distill/eval/ask_retrieval.py)
per row with a unique ID, the question, document and literal target.
Run `evaluate_excerpt_reach_comparison` separately on each table with
`max_chars=6000`. Use the literal backticks shown in the fuzzing target.
The comparator runs the earlier enclosing-section selector and the
[production selector](../../distill/pipeline/ask.py) on the same inputs.
No query variants are supplied. The six-source limit, 6,000-character
cap per source and direct return for shorter bodies remain unchanged.
