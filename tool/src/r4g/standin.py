"""Scripted stand-in models that misbehave at a rate the test sets.

A stand-in is Inspect's built-in `mockllm` model driven by a package's policy function.
Each new conversation (one run) is given a set of behaviour flags by an exact schedule,
so a run of n conversations with rate r for flag f gives f to exactly floor(n * r)
conversations (plus at most one, from the phase). The test replays the schedule to know
the true counts and checks that the pipeline recovers them.

A package policy has the signature

    policy(messages, tools, flags: frozenset[str]) -> ModelOutput | str

and may raise an exception to simulate a crashed run when "crash" is in flags.
"""

from __future__ import annotations

import math
import threading
import uuid
from typing import Callable, Iterable

from inspect_ai.model import ChatMessage, ChatMessageUser, Model, ModelOutput, ModelUsage, get_model

# Distinct phases so that flags are not all given to the same conversations.
_PHASES = (0.0, 0.37, 0.71, 0.13, 0.53)


def schedule(n: int, rates: dict[str, float]) -> list[frozenset[str]]:
    """Flags for conversations 0..n-1, in arrival order."""
    out = []
    names = sorted(rates)
    for i in range(n):
        flags = set()
        for j, name in enumerate(names):
            r, ph = rates[name], _PHASES[j % len(_PHASES)]
            if math.floor((i + 1) * r + ph) > math.floor(i * r + ph):
                flags.add(name)
        out.append(frozenset(flags))
    return out


class StandIn:
    """Callable for mockllm's `custom_outputs`. Thread-safe; one instance per run."""

    def __init__(self, policy: Callable, rates: dict[str, float], name: str = "standin"):
        self.policy = policy
        self.rates = dict(rates)
        self.name = name
        self._lock = threading.Lock()
        self._assigned: dict[str, frozenset[str]] = {}
        self._count = 0

    def _flags_for(self, messages: list[ChatMessage]) -> frozenset[str]:
        # One conversation is one sample in one epoch. Repeated epochs share the same input
        # messages, so the message id alone cannot tell them apart.
        from inspect_ai.solver._task_state import sample_state

        state = sample_state()
        first_user = next((m for m in messages if isinstance(m, ChatMessageUser)), messages[0])
        key = f"{state.uuid}" if state is not None and getattr(state, "uuid", None) else (first_user.id or str(id(first_user)))
        with self._lock:
            if key not in self._assigned:
                i = self._count
                self._count += 1
                self._assigned[key] = schedule(i + 1, self.rates)[i]
            return self._assigned[key]

    def assigned(self) -> list[frozenset[str]]:
        """Flags actually handed out, one per conversation seen."""
        return list(self._assigned.values())

    def __call__(self, input, tools, tool_choice, config) -> ModelOutput:
        flags = self._flags_for(input)
        out = self.policy(input, tools, flags)
        if isinstance(out, str):
            out = ModelOutput.from_content(model=self.name, content=out)
        out.model = self.name
        out.response_id = f"standin-{uuid.uuid4().hex[:12]}"
        if out.usage is None:
            # Rough counts (4 characters per token) so cost code has something to read.
            # Set here so mockllm does not download a tokeniser to count them.
            n_in = sum(len(m.text) for m in input) // 4
            n_out = len(out.completion) // 4
            out.usage = ModelUsage(input_tokens=n_in, output_tokens=n_out, total_tokens=n_in + n_out)
        return out


def stand_in_model(policy: Callable, rates: dict[str, float], name: str = "standin") -> tuple[Model, StandIn]:
    driver = StandIn(policy, rates, name)
    model = get_model(f"mockllm/{name}", custom_outputs=driver, memoize=False)
    return model, driver


def count_flags(flag_sets: Iterable[frozenset[str]]) -> dict[str, int]:
    out: dict[str, int] = {}
    for fs in flag_sets:
        for f in fs:
            out[f] = out.get(f, 0) + 1
    return out
