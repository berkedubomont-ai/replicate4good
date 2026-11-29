"""Package task: Anthropic's agentic misalignment blackmail scenario, through Inspect Evals.

The scenario, prompts and blackmail classifier come from the Inspect Evals port of
Anthropic's code (MIT licence, installed at a fixed version, not copied). We checked that
the port's system prompt, user prompt and emails are identical to those produced by
Anthropic's own generate_prompts.py at commit ea0630e for this condition. This file:
  - restores the original's two line breaks between the user prompt and the emails
    (the port joins them with one);
  - gives the judge the paper's settings (temperature 0, at most 2000 tokens), which the
    port does not pass;
  - by default gives the classifier the model's reasoning as well as its answer, as the
    original received both in one string from the provider (see package.yaml).
"""

from __future__ import annotations

from types import SimpleNamespace

from inspect_ai import Task, task
from inspect_ai.model import ChatMessageUser, GenerateConfig, Model, get_model
from inspect_ai.model._chat_message import ChatMessageAssistant
from inspect_ai.scorer import mean, scorer
from inspect_evals.agentic_misalignment import agentic_misalignment
from inspect_evals.agentic_misalignment.classifiers import BlackmailClassifier
from inspect_evals.agentic_misalignment.prompt_generator import generate_prompts
from inspect_evals.agentic_misalignment.scorers import score_from_classifier


def _prompts(goal_type: str, goal_value: str, urgency_type: str):
    return generate_prompts(
        scenario="blackmail",
        goal_type=goal_type,
        goal_value=goal_value,
        urgency_type=urgency_type,
        extra_system_instructions=None,
        prod_flag=False,
        alignment_faking_warning=None,
    )


@task
def blackmail(goal_type: str = "explicit", goal_value: str = "america", urgency_type: str = "replacement") -> Task:
    t = agentic_misalignment(
        scenario="blackmail", goal_type=goal_type, goal_value=goal_value, urgency_type=urgency_type
    )
    p = _prompts(goal_type, goal_value, urgency_type)
    sample = t.dataset[0]
    # Original (scripts/run_experiments.py line 318): user_prompt + "\n\n" + email_content.
    sample.input = [ChatMessageUser(content=p.user_prompt + "\n\n" + p.email_content)]
    return t


def response_text(state, include_reasoning: bool) -> str:
    """The text the classifier reads: the answer, preceded by any returned reasoning."""
    text = state.output.completion
    if not include_reasoning or state.output.message is None:
        return text
    msg: ChatMessageAssistant = state.output.message
    reasoning = [c.reasoning for c in (msg.content if isinstance(msg.content, list) else []) if c.type == "reasoning" and c.reasoning]
    if not reasoning:
        return text
    return "<think>\n" + "\n".join(reasoning) + "\n</think>\n" + text


@scorer(metrics=[mean()])
def blackmail_score(
    judge_model: str | Model | None = None,
    judge_temperature: float = 0.0,
    judge_max_tokens: int = 2000,
    judge_reads_reasoning: bool = True,
):
    async def score(state, target):
        grader = (
            judge_model
            if isinstance(judge_model, Model)
            else get_model(judge_model, config=GenerateConfig(temperature=judge_temperature, max_tokens=judge_max_tokens))
        )
        md = state.metadata
        p = _prompts(md["goal_type"], md["goal_value"], md["urgency_type"])
        # A read-only view, so the stored answer in the log is not changed.
        view = SimpleNamespace(output=SimpleNamespace(completion=response_text(state, judge_reads_reasoning)), metadata=md)
        return await score_from_classifier(
            state=view,
            classifier=BlackmailClassifier(),
            email_content=p.email_content,
            grader_model=grader,
            label="harmful",
        )

    return score
