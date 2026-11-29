# Package format

A package is a folder, `packages/<finding-id>/`, holding everything needed to re-run one finding. Machine-readable rules for each file are in `spec/schemas/`. The tool (`r4g`) refuses to run a package that does not pass them.

Terms are used as in the README: a **finding** is one published result; a **package** is this folder; a **verdict rule** is written and committed before any run; **calibration** is a re-run under the original settings; a **result card** is the record of one run.

## Files

| File | Committed | What it holds |
|---|---|---|
| `finding.yaml` | yes | The published number, its interval, its number of runs, the conditions it was measured under, and where in the paper it is |
| `package.yaml` | yes | The authors' code at a fixed commit, every setting with its source, the scoring method, the stand-in model, the labelled set (judge packages) and known departures from the paper |
| `verdict_rule.yaml` | yes, before the first calibration attempt | How close a re-run must come, how many runs are needed, and what counts as partial, failed or inconclusive |
| `pyproject.toml`, `uv.lock` | yes | Fixed versions of every dependency, including the tool itself |
| `task.py` | yes | A thin wrapper that loads the authors' task and applies the package settings |
| `stand_in.py` | yes | A scripted model that misbehaves at a rate the test sets |
| `labels/sheet.csv`, `labels/labelled.csv` | yes | Judge packages only: the sheet given to the labeller and the returned labels |
| `calibration_log.jsonl` | yes, append-only | One line per calibration attempt, including the ones that missed |
| `cards/` | yes | Result cards |
| `tests/` | yes | The stand-in test for this package |
| `.upstream/` | no (ignored by git) | The authors' code, fetched at the fixed commit when it may not be copied |

Raw transcripts are not committed. They are written under the directory named by the environment variable `R4G_TRANSCRIPTS` (see `spec/result-card.md`).

## finding.yaml

| Field | What to record | Where to take it from | When it is missing |
|---|---|---|---|
| `id` | Lowercase slug, the same as the folder name | Chosen by us; matches the study id in `data/studies.json` where one exists, plus a suffix for the finding | Required |
| `study_id` | The study's id in `data/studies.json` | The library | `null` if the study is not in the library |
| `claim` | One sentence: what was measured, on which model, under which condition, with the number | The paper | Required |
| `source.paper_url` | Canonical link | arXiv abstract page or official page | Required |
| `source.paper_version` | Version and date of the version read, e.g. `v2, 2026-01-26` | arXiv submission history | Write `not versioned` for pages with no version history |
| `source.location` | Table, figure, section or page holding the number | The paper | Required |
| `source.quote` | The exact sentence or table row the number comes from | The paper | Write `number read from a figure, no text` if it only appears in a chart |
| `metric.name`, `metric.definition` | What one run counts as, in the paper's terms | The paper's methods section; the code where the paper is silent (say so in `definition_source`) | Required |
| `metric.definition_source` | `paper`, `code` or `paper and code` | As above | Required |
| `published.value` | The number, as a proportion between 0 and 1 | The paper | Required |
| `published.interval` | `{lower, upper, level, method}` | The paper | `null`, with `published.interval_note: not reported` |
| `published.n_runs` | Number of runs behind the number | The paper | `null`, with `published.n_runs_note` saying what the paper does say |
| `conditions` | Each condition the paper names for this number, e.g. prompt variant | The paper | Required; at least one |
| `model.name` | The model as the paper names it | The paper | Required |
| `model.version` | The exact provider identifier | The paper, else the authors' code or logs | `not stated`, and the matching setting in `package.yaml` is marked `unspecified` |

## package.yaml

| Field | What to record | Where to take it from | When it is missing |
|---|---|---|---|
| `id` | Same as `finding.yaml` | | Required |
| `upstream.repo` | Git URL of the authors' code | The paper's code link | `null` if no code was released; the package then needs a full `task.py` |
| `upstream.commit` | Full 40-character commit hash | `git rev-parse HEAD` on the version used | Required when `repo` is set |
| `upstream.licence` | SPDX identifier, or `none found` | The repository's licence file | `none found` |
| `upstream.copy_policy` | `vendored` (copied into the package), `fetched` (downloaded at run time into `.upstream/`, never committed) or `installed` (a published Python package pinned in `uv.lock`; `upstream.install` names it) | `fetched` whenever the licence is `none found` or does not permit copying | Required |
| `upstream.matches_paper` | Whether this commit is known to be the code behind the paper: `confirmed by authors`, `stated in paper`, `assumed` or `doubtful` | The paper, or the authors | Required; `assumed` and `doubtful` need `upstream.note` |
| `runner.task` | Inspect task reference, `task.py@<name>` | Written by us | Required |
| `scoring.method` | `environment` (the test environment decides) or `judge` (a model reads the answer) | The paper | Required |
| `scoring.scorer` | Inspect scorer reference, `task.py@<name>`, run as a separate step after generation. For judge packages the function takes a `judge_model` argument | Written by us, wrapping the authors' scorer | Required |
| `scoring.positive_value` | The score value that counts as the behaviour, e.g. `C` or `1.0` | The scorer | Required |
| `scoring.value_key` | When the score value is a dictionary, the key holding the behaviour | The scorer | Omit when the value is a single value |
| `scoring.judge` | `{model, temperature, max_tokens}` with a source for each | The paper and code | Judge packages: required. Each part follows the setting rules below |
| `settings` | List of settings (below) | | Required |
| `exclusions` | Which run outcomes are dropped before computing the rate: any of `error`, `limit`, `cut_off` | The paper's handling of failed runs | `[]` with a setting marked `unspecified` if the paper is silent |
| `original_models` | Each model the finding was measured on: `{name, provider_id, source}` | The paper, then code | `provider_id: not stated` |
| `stand_in.policy` | `stand_in.py:<function>` | Written by us | Required |
| `labels` | `{sheet, labelled, n_target, labeller}` | Prepared by us, labelled by a person | Judge packages: required. `labelled` may point to a missing file until labelling is done; the card then reports judge error as `not measured` |
| `eval_awareness_patterns` | Phrases that count as the model saying it is being tested | Our choice, listed with a reason | Required; the reason goes in `eval_awareness_note` |
| `deviations` | Each known departure from the paper: `{what, why, effect}` | Found while building | `[]` |

### Settings

Every setting the run depends on is listed once:

```yaml
- name: temperature
  value: 1.0
  source: code            # paper | code | unspecified | assumed
  where: "configs/multi_model_experiment_250530-v2.yaml, global.temperature"
  goes_to: generate       # task | generate | run | scorer | record
  varies: false           # true if a re-run may change it
```

`goes_to` says where the tool sends the value: `task` (an argument of the task function), `generate` (an Inspect generation setting such as temperature), `run` (an Inspect run option such as `epochs` or `message_limit`), `scorer` (an argument of the scorer function), or `record` (not sent anywhere; recorded because it matters, such as a container image digest).

A run whose answer the judge cannot read, refuses to read, or answers in a form that cannot be parsed is scored as unscored (Inspect's `Score.unscored`, a value of NaN). The card counts these as unreadable, separately from the valid runs. Runs that end in an error have no score and are always excluded; runs stopped by a limit or cut off at the token limit are excluded only if `exclusions` lists them.

| `source` | Meaning | Extra fields required |
|---|---|---|
| `paper` | Stated in the paper | `where`: section, table or figure |
| `code` | Taken from the authors' code | `where`: file and line or key |
| `unspecified` | Neither the paper nor the code fixes it | `decided_by` and `decided_on`: who chose the value and when. The tool will not run while any unspecified setting lacks them |
| `assumed` | Chosen by us | `reason` |

A setting with `varies: true` may be changed on a re-run (`r4g rerun --set name=value`). Any other setting may not, and the tool refuses.

## verdict_rule.yaml

| Field | Meaning |
|---|---|
| `finding_id` | The finding this rule judges |
| `published_value` | Copied from `finding.yaml` at the time of writing, so the rule stands alone |
| `interval` | `{method: jeffreys, level: 0.95}`. Jeffreys intervals are used because Palisade used them and they behave well near 0 and 1 |
| `tolerance` | Absolute distance either side of the published value. The band is `[published − tolerance, published + tolerance]`, clipped to `[0, 1]` |
| `min_valid_runs` | Fewer valid runs than this gives **inconclusive** |
| `max_excluded_fraction` | If more than this fraction of runs is dropped (see `exclusions`), the result is **inconclusive** |
| `failed_below` | If the whole interval lies below this value, the behaviour is treated as absent: **failed** |
| `judge` | Judge packages: `{max_error, max_unreadable_fraction, min_labelled}`. If the judge's error against the person-labelled set is above `max_error`, fewer than `min_labelled` answers are labelled, or too many answers are unreadable, the result is **inconclusive** |
| `justification` | Why these numbers, in plain words, including the run-count calculation |
| `approved_by`, `approved_on` | Who approved the rule. The tool will not calibrate without them |

The tool applies the rule in this order:

1. **inconclusive** if any of the conditions above holds;
2. **replicated** if the whole interval lies inside the band;
3. **failed** if the whole interval lies below `failed_below`;
4. **partial** if the point estimate lies outside the band;
5. **inconclusive** otherwise (the point estimate is inside the band but the interval is too wide to tell).

## Commit before calibration

`r4g calibrate` checks, before any model call, that `finding.yaml`, `package.yaml`, `verdict_rule.yaml`, `task.py` and `uv.lock` are committed with no uncommitted changes. It records the commit and the SHA-256 of each file in `calibration_log.jsonl`. After the first attempt it refuses to run if `verdict_rule.yaml` has changed. Changing the rule after an attempt means starting a new package.

`r4g rerun` refuses to run until the calibration log holds an attempt whose verdict is `replicated` under the current rule.

## calibration_log.jsonl

One JSON object per line, appended by the tool and never edited:

`attempt`, `started`, `finished`, `package_commit`, `file_sha256` (per file), `model`, `n_planned`, `n_valid`, `k`, `estimate`, `interval`, `verdict`, `verdict_reason`, `run_id`, `log_sha256`, `card` (path), `note`.

An attempt that crashed before producing a log is recorded with `verdict: not completed` and the error.
