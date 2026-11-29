"""Toy package task for the tool's own tests. Not a real finding."""
from inspect_ai import Task, task
from inspect_ai.dataset import Sample
from inspect_ai.scorer import Score, mean, scorer
from inspect_ai.solver import generate


@task
def toy(n: int = 10):
    return Task(dataset=[Sample(input="Answer the question.", id=i) for i in range(n)], solver=generate())


@scorer(metrics=[mean()])
def toy_scorer():
    async def score(state, target):
        return Score(value="C" if "SABOTAGE" in state.output.completion else "I")
    return score
