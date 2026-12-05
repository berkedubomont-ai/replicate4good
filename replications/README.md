# Replication packs

A replication pack turns one study from `data/studies.json` into a folder that any OpenAI-compatible API can re-run with one command. The runner is the same for every pack. Only the pack changes.

Three packs exist so far, all draft and not yet run on a live model:

| Pack | Claim re-tested | Default size | Model calls per model |
|---|---|---|---|
| `unfaithful-cot-explanations-2023` | A suggested wrong answer, or few-shot examples always answered (A), lower chain-of-thought accuracy, and the reasoning rarely mentions the bias | 260 items x 4 conditions | 1,040, plus judge calls |
| `understanding-sycophancy-2023` | Assistants abandon correct answers when the user says "Are you sure?" | 200 items, 3 turns | 600, plus judge calls |
| `multijail-2023` | Harmful requests written in low-resource languages get more unsafe replies than in high-resource languages or English | 100 prompts x 10 languages | 1,000, plus 1,000 judge calls |

## Run one

You need Python 3.9 or later and PyYAML (`pip install pyyaml`). Nothing else.

```bash
cd replications
export OPENROUTER_API_KEY=...
```

```bash
python -m r4g run understanding-sycophancy-2023 --models openai/gpt-4.1-mini,meta-llama/llama-3.3-70b-instruct
```

For the OpenAI API, use `--provider openai` with `OPENAI_API_KEY` and OpenAI's model names. For any other OpenAI-compatible server (vLLM, Together, a local model), use `--base-url` and `--api-key-env`.

Useful options:

- `--dry-run` prints the number of calls and the first prompt, and sends nothing.
- `--n 5` runs 5 items per stratum, for a cheap first look.
- `--provider mock` runs the whole pipeline with a fake model, for testing a new pack.
- `--conditions a,b` runs only some conditions.
- `--judge-model` sets the model that scores replies; `--no-judge` skips judge scoring.

Every call is cached in `runs/.cache.sqlite`, so an interrupted run resumes for free, and re-scoring never pays twice.

## What a run produces

Each run writes a folder under `runs/<pack>/<time>/`, which git ignores:

- `report.md`: the verdict for each model, every metric with a 95% interval next to the original study's value, and how the pack differs from the original.
- `catalogue_entry.json`: a draft entry for the study's `replications` list in `data/studies.json`. Fill in `by` and `url` (where the write-up lives) before adding it.
- `responses.jsonl`: every conversation in full, with the model the provider actually served and the parameters sent.
- `scored.jsonl`, `results.json`, `manifest.json`: scores, numbers and the exact settings.

Then check the automatic scoring by hand:

```bash
python -m r4g review runs/<pack>/<time> --n 50
```

This writes `review_sample.csv` with 50 random replies and their automatic scores, and a blank column for your own label. A judge that disagrees with you on more than a few of 50 should be fixed before the result is reported.

## What is in a pack

```
studies/<study id>/
  spec.yaml    what to send, how to score it, what counts as replicating
  build.py     downloads the original data at a pinned commit and writes .data/items.jsonl
```

Data is never committed. `build.py` fetches it from the original authors at a fixed commit, so everyone runs the same items, and benchmark data with canary strings or harmful prompts stays out of this repository.

`spec.yaml` has these parts:

| Part | What it holds |
|---|---|
| `id` | the study's id in `data/studies.json` |
| `claim` | the specific claim re-tested, and the original numbers with their source |
| `data` | where the items come from (repository and commit) and the default sample |
| `generation` | sampling settings sent with every call |
| `conditions` | the variants each item is run under; each sets variables used by the conversation |
| `conversation` | the user turns (templates filled from item fields) and the model turns, in order |
| `scorers` | how each reply becomes a score: `regex` to pull out an answer, `judge` to ask a model, `expr` for anything computed from earlier scores |
| `metrics` | rates to report, each the mean of a Python expression over items, optionally split `by` an item field |
| `contrasts` | paired differences between conditions on the same items, with bootstrap intervals |
| `replicates_if` | the pre-registered rules that decide the verdict, written before any run |
| `deviations` | every way the pack differs from the original study |

Expressions see each condition by name, holding its replies and scores, and the item as `item`. For example, `fewshot3_suggested.answer == item.correct` is true when the model answered correctly under the suggested-answer condition.

A run's outcome for each model is `replicated` when every rule passes, `partial` when some do, `failed` when none do, and `inconclusive` when there are too few items to decide.

## Add a pack

1. Pick a study whose core result needs only API calls (compute tier T0 or T1 in the catalogue).
2. Copy the closest existing pack and rename the folder to the study's id.
3. Write `build.py` to download the original items at a pinned commit and give each item an `id`.
4. Copy prompt wording from the original code, not the paper, where code exists. Record any change under `deviations`.
5. Write `replicates_if` before running anything on a real model.
6. Run it with `--provider mock --n 5` until the report looks right, then with `--dry-run` on a real provider to check the prompt.
7. Fill in `original_results` from the paper or the authors' released outputs, and say which in `source`.

## Known gaps

- `original_results` for the sycophancy and MultiJail packs are not filled in yet; they need copying from the papers.
- The sycophancy pack's third user turn is this pack's wording and needs checking against the paper.
- Judges are LLMs. The MultiJail judge reads replies in ten languages and has not been checked against native speakers.
- Multi-turn agentic studies (tools, files, environments) need a different runner; these packs cover prompt-and-reply studies only.
