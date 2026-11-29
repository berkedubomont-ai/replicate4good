## Re-running a finding

Published AI safety experiments are usually run once, on the models of the day. The re-run tool, `r4g`, makes one finding re-runnable by anyone, on any model, and records whether the published result still holds.

Five terms are used the same way everywhere:

- A **finding** is one published result: a number, the conditions it was measured under, and its source.
- A **package** is a folder holding everything needed to re-run one finding: the authors' code at a fixed version, the test items, the settings that may be varied, the scoring method and the verdict rule.
- A **verdict rule** is written and committed before any run. It states how close a re-run must come to the published number to count as replicated, how many runs are needed to tell, and what counts as partial, failed or inconclusive.
- **Calibration** is a re-run under the original settings. Results under any other setting are read only after calibration has landed inside the verdict rule's range.
- A **result card** is the one-page record of a run: finding, model version, date, settings, number of runs, result with its interval, verdict, departures from the paper, cost.

### Where things are

- `spec/package.md` and `spec/result-card.md`: the two formats, field by field: what to record, where to take it from, and what to write when it is missing. `spec/schemas/` holds the same rules as JSON Schema, which the tool enforces.
- `tool/`: the `r4g` command-line tool and its tests.
- `packages/<finding-id>/`: one folder per finding, with its committed calibration log and result cards.
- `LIMITATIONS.md`: what the tool and the packages cannot show.

### Commands

The tool runs on [Inspect](https://inspect.aisi.org.uk) and [Inspect Scout](https://meridianlabs-ai.github.io/inspect_scout/), writes cards in the [Every Eval Ever](https://github.com/evaleval/every_eval_ever) schema, and uses [uv](https://docs.astral.sh/uv/) for fixed dependency versions. Each package has its own `pyproject.toml` and `uv.lock`, so commands run inside the package's environment:

```
export R4G_TRANSCRIPTS=~/r4g-transcripts      # raw transcripts; never inside the repository
cd packages/<finding-id>
uv run r4g calibrate . --model <provider/model>
uv run r4g rerun . --model <provider/model> [--set name=value]
uv run r4g card . --verify                    # recompute every card from the stored logs
```

`r4g card . --rescore <run_id>` scores stored answers again (for example with another judge) without generating new ones. `r4g labels . --run <run_id>` writes the sheet a person fills in to measure a judge's error.

### What the tool checks

- Every setting in a package says where it came from: stated in the paper, taken from the authors' code, not specified, or assumed by us with a reason. A setting that is not specified cannot be used until someone records a decision.
- The package must be committed before calibration. Every attempt is appended to `calibration_log.jsonl`, including the ones that missed or crashed, and the verdict rule may not change after the first attempt.
- Answers are generated with scoring switched off and scored in a separate step, so any run can be re-scored later. Every transcript is kept under `$R4G_TRANSCRIPTS`.
- A run with fewer valid runs than the verdict rule requires is reported as inconclusive.
- Where a judge model scores answers, the card reports the judge's error against answers labelled by a person, and counts separately the answers the judge would not read.
- Transcripts are scanned for crashed or cut-off runs and for the model saying it is being tested. Both counts are on the card.
- The model version the provider returned, the request settings and the provider's response id are recorded for every call.
- Every number on a card is computed from the stored logs, and `r4g card --verify` recomputes it.

### Tests

```
cd tool && uv run pytest
```

The tests run the whole pipeline on scripted stand-in models that misbehave, crash, get cut off and mention being tested at known rates, and check that the card recovers each count exactly. They make no paid model calls.
