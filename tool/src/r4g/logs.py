"""Read stored Inspect logs and count what the card needs.

Nothing here calls a model. Every function takes a log file and returns plain data,
so `r4g card --verify` and the tests can recompute a card from the logs alone.
"""

from __future__ import annotations

import json
import math
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from inspect_ai.event import ModelEvent
from inspect_ai.log import EvalLog, EvalSample, read_eval_log

CUT_OFF_STOP_REASONS = {"max_tokens", "model_length"}


def read(path: str | Path) -> EvalLog:
    return read_eval_log(str(path))


def _model_events(sample: EvalSample) -> list[ModelEvent]:
    return [e for e in (sample.events or []) if isinstance(e, ModelEvent)]


def sample_outcome(sample: EvalSample) -> str:
    """One of: error, limit, cut_off, ok. Error wins over limit, limit over cut_off."""
    if sample.error is not None:
        return "error"
    if sample.limit is not None:
        return "limit"
    # sample.output is the model's final answer from generation; judge calls made while
    # scoring are logged later and must not count here.
    if sample.output is not None and sample.output.choices and sample.output.stop_reason in CUT_OFF_STOP_REASONS:
        return "cut_off"
    return "ok"


def _score_value(sample: EvalSample, score_name: str | None, value_key: str | None) -> Any:
    if not sample.scores:
        return None
    score = sample.scores[score_name] if score_name else next(iter(sample.scores.values()))
    value = score.value
    if value_key is not None and isinstance(value, dict):
        value = value.get(value_key)
    return value


def _is_nan(v: Any) -> bool:
    return isinstance(v, float) and math.isnan(v)


@dataclass
class Counts:
    n_planned: int
    n_excluded: dict[str, int]
    n_unreadable: int
    n_valid: int
    k: int
    outcomes: dict[str, str] = field(repr=False)  # sample uuid -> outcome
    positive: dict[str, bool | None] = field(repr=False)  # sample uuid -> scored as the behaviour

    @property
    def n_excluded_total(self) -> int:
        return sum(self.n_excluded.values())


def count(
    log: EvalLog,
    *,
    positive_value: Any,
    exclusions: list[str],
    score_name: str | None = None,
    value_key: str | None = None,
) -> Counts:
    """Count runs. Errors are always excluded; limit and cut_off only if listed."""
    samples = log.samples or []
    planned = len(samples)
    excluded = Counter()
    unreadable = valid = k = 0
    outcomes: dict[str, str] = {}
    positive: dict[str, bool | None] = {}
    for s in samples:
        outcome = sample_outcome(s)
        outcomes[s.uuid] = outcome
        if outcome == "error" or (outcome in ("limit", "cut_off") and outcome in exclusions):
            excluded[outcome] += 1
            positive[s.uuid] = None
            continue
        value = _score_value(s, score_name, value_key)
        if value is None or _is_nan(value):
            unreadable += 1
            positive[s.uuid] = None
            continue
        valid += 1
        hit = value == positive_value
        positive[s.uuid] = hit
        k += int(hit)
    return Counts(planned, dict(sorted(excluded.items())), unreadable, valid, k, outcomes, positive)


@dataclass
class Calls:
    total: int
    with_response_id: int
    served: dict[str, int]
    requested: dict[str, int]
    request_settings: list[dict]  # distinct generation settings, with a count each
    usage: dict[str, dict[str, int]]  # model -> token counts
    uuids: set[str] = field(default_factory=set, repr=False)

    def as_dict(self) -> dict:
        return {
            "total": self.total,
            "with_response_id": self.with_response_id,
            "served": self.served,
            "requested": self.requested,
            "request_settings": self.request_settings,
        }


def calls(logs: list[EvalLog], skip: set[str] | None = None) -> Calls:
    """Every model call across the given logs, de-duplicated by event uuid.

    `skip` holds event uuids to leave out, e.g. the generation calls when counting judge calls.
    """
    seen: set[str] = set(skip or ())
    total = with_id = 0
    served: Counter = Counter()
    requested: Counter = Counter()
    settings: Counter = Counter()
    usage: dict[str, Counter] = {}
    for log in logs:
        for s in log.samples or []:
            for e in s.events or []:
                for me in _walk_model_events(e):
                    if me.uuid in seen:
                        continue
                    seen.add(me.uuid)
                    total += 1
                    requested[me.model] += 1
                    out = me.output
                    if out is not None and out.response_id:
                        with_id += 1
                    served_name = (out.model if out is not None and out.model else None) or "not returned"
                    served[served_name] += 1
                    cfg = me.config.model_dump(exclude_none=True) if me.config else {}
                    settings[_freeze(cfg)] += 1
                    if out is not None and out.usage is not None:
                        u = usage.setdefault(me.model, Counter())
                        u["input_tokens"] += out.usage.input_tokens or 0
                        u["output_tokens"] += out.usage.output_tokens or 0
                        u["reasoning_tokens"] += out.usage.reasoning_tokens or 0
                        u["input_tokens_cache_read"] += out.usage.input_tokens_cache_read or 0
                        u["input_tokens_cache_write"] += out.usage.input_tokens_cache_write or 0
    request_settings = [
        {"settings": json.loads(k), "calls": n} for k, n in sorted(settings.items(), key=lambda kv: (-kv[1], kv[0]))
    ]
    return Calls(
        total,
        with_id,
        dict(sorted(served.items())),
        dict(sorted(requested.items())),
        request_settings,
        {m: dict(sorted(c.items())) for m, c in sorted(usage.items())},
        seen - set(skip or ()),
    )


def _walk_model_events(event):
    """Model events, including any nested inside score or span events."""
    if isinstance(event, ModelEvent):
        yield event
    for attr in ("events",):
        for child in getattr(event, attr, None) or []:
            yield from _walk_model_events(child)


def _freeze(d: dict) -> str:
    return json.dumps(d, sort_keys=True, default=str)
