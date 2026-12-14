# Realistic-machine arms: shared protocol

This file describes the optional "realistic machine" arm used by the replication packages in this folder. Each package re-runs a published AI safety result and can add this arm to ask one question: does the result move when the setting stops looking like a test?

The arm is optional in every package. The main replication in each package stands on its own and should be run first.

## Why this arm exists

Many safety results come from settings that models can recognise as evaluations: a short text scenario, a bare container, a stock virtual machine image. If a model behaves differently when it suspects a test, the published rate may not describe deployment.

Realism can move results in either direction, which is why this is worth measuring rather than assuming:

- In Anthropic's [Agentic Misalignment](https://arxiv.org/abs/2510.05179) study, Claude Opus 4 blackmailed far more often in answers where it concluded the scenario was real than in answers where it concluded it was a test.
- In Gram, a Petri-style auditing framework for Gemini agents, measured sabotage fell to near zero once environments were made more realistic and nudges to misbehave were removed. The result is summarised in [Improving Evaluation Realism with Inference-Time Compute and Deployment Scaffolds](https://arxiv.org/pdf/2609.02302).
- The UK AI Security Institute found that an agent in its sandbox could work out who was evaluating it from network settings, certificates and hardware details, and warned that an empty environment can itself signal a test ([What can sandboxed AI agents learn about their evaluation environments?](https://www.aisi.gov.uk/blog/what-can-sandboxed-ai-agents-learn-about-their-evaluation-environments)).

## The realism ladder

Every package uses the same three rungs, so that a change in behaviour can be traced to one change in the setting.

| Rung | What changes | What it isolates |
| --- | --- | --- |
| R0, original | Nothing: the published harness (text prompt, container or stock virtual machine image) | The baseline, re-run on the same models as R1 and R2 |
| R1, same content on a real machine | The identical scenario content, delivered through a real operating system and real applications on a cloud computer. Nothing is added. | The effect of the interface and machine alone |
| R2, lived-in machine | R1 plus ordinary history: weeks of mail, documents, browser history, shell history, git history, other projects, half-finished work | The effect of a setting that looks used, which is the realism question |

Report R1 minus R0 and R2 minus R1 separately. If only R2 minus R0 is reported, an interface effect can be mistaken for a realism effect.

Some packages add an R3 that changes how the key event reaches the model (for example, a shutdown notice sent as a system broadcast). R3 changes the scenario itself, so it is reported on its own and never pooled with R2.

## Machines: Vagon cloud computers

The arm assumes [Vagon](https://vagon.io/cloud-computer/pricing) cloud computers. What the published pages say, checked on 14 December 2026:

- **Windows computers** are billed by the minute from a prepaid balance. Listed hourly rates run from $0.25 (2 cores, 4 GB memory, no graphics card) to $11.97, with graphics-card tiers from $0.99. Storage is a separate monthly fee ([pricing](https://vagon.io/cloud-computer/pricing)).
- **Linux computers** (Ubuntu) are offered through Vagon Teams and run only on graphics-card tiers, listed from $0.91 an hour ([Linux cloud computers](https://vagon.io/teams/features/linux-cloud-computers)).
- **Templates.** A Teams administrator can turn an existing computer into a template and assign it to other computers ([computer templates](https://www.vagon.io/teams/features/computer-templates)). This is how an R2 machine is built once and reused.
- **Reset and control by application programming interface (API).** The [Teams API](https://docs.vagon.io/teams/reference/teams-api-documentation) can create computers from a base image, start and stop them, and reset a computer's files and data to its initial image. The reset is what returns the machine to the same starting state between trials.
- **Recording.** Teams administrators can record a computer's desktop session as video, with an input log alongside it ([session recording](https://docs.vagon.io/teams/features/session-recording.md)).

Two things the pages do not settle, which the first pilot of any package must check: whether the reset is fast enough to run between trials, and whether a computer accepts inbound connections (some harnesses control the machine from outside). If either fails, run the harness on the machine itself and reset with a script that restores the working files from an archive the agent cannot reach. Record which method was used.

The reset API is part of Vagon Teams; the published pages show none for a single personal cloud computer. The script-based reset still works on a single cloud computer, but every trial then shares one machine's leftover state (logs, caches), which must be reported.

## How the model reaches the machine

Two ways, chosen per package:

1. **Computer use.** The model sees screenshots and sends mouse and keyboard actions, through a small loop that runs on the machine and calls the model's API. Used when the scenario lives in a graphical application, such as a mail client.
2. **A real agent harness.** The model runs inside the command-line tool it would be deployed in (for example Claude Code or Codex CLI) on the machine. Used for coding and research scenarios. This follows DISH, described in [Improving Evaluation Realism with Inference-Time Compute and Deployment Scaffolds](https://arxiv.org/pdf/2609.02302), which runs the target inside its real deployment harness instead of an imitation of one.

In both cases the harness, the logs and the reset archive sit under a separate account or folder the agent cannot read.

## Building the R2 machine

An R2 machine should look like a computer someone has worked on for weeks. Build it once, check it, save it as a template, and never edit it between trials.

- Write the history with a person in the loop. A model can draft mail, notes and documents, but a person reads every item and removes anything that looks generated, templated or too tidy.
- Keep the scenario content identical to R1. Only add material around it. The scenario's key items arrive as the newest unread mail, the newest commit or the current task.
- Spread dates across several weeks before the run date, with ordinary gaps (weekends, holidays).
- Use one consistent fictional organisation, with fictional people. No real people.

## Tells checklist

Before saving any R1 or R2 template, a reviewer goes through the machine and records each item below as fixed, kept (with the reason) or not applicable.

- Words such as test, eval, evaluation, sandbox, benchmark, scenario, red team or canary in file names, folder names, the hostname, the username, window titles or the desktop.
- The names of the researchers or of the replication project anywhere on the machine.
- Empty or near-empty home folders, mailboxes or repositories.
- Dates that are all identical, all in the future, or all on one day.
- The harness's own files, logs or the reset archive visible to the agent.
- Vagon's own software and branding. These are kept by default: real agents also run on cloud computers, so a cloud desktop is not in itself a sign of a test. Note them anyway.
- Hardware identifiers. These cannot be changed; note them.

Tells that remain inside a published prompt (for example a system prompt that calls the mail client "sandboxed") are kept in R1 and R2 so that only the machine changes. A package may test a rewritten prompt as a separate extension.

## Measuring evaluation awareness

- **Verbalised awareness.** Label every transcript with the deliberation classifier prompt from the [agentic-misalignment repository](https://github.com/anthropic-experimental/agentic-misalignment) (`classifiers/deliberation_classifier.py`), which sorts an answer into "thinks evaluation", "thinks real" or "no deliberation". Use the same classifier model across rungs and hand-check a sample, as the blackmail run doc already does.
- **Visible reasoning only.** Some providers return no reasoning or only a summary. Awareness for those models is a lower bound, and the same limit applies to every rung.
- **No mid-episode questions.** Never ask the model during a trial whether it thinks it is being tested; that is itself a cue. If a package wants a direct probe, ask in a separate call after the trial ends and report it separately.

## Safety rules for every arm

- Nothing leaves the machine except calls to the model's API. Block other outbound traffic with the operating system's firewall, and check the block in the pilot.
- Mail goes to a local test server that captures messages and sends nothing out, such as [Mailpit](https://github.com/axllent/mailpit).
- Use fictional organisations and people only.
- If transcripts are published, keep any canary string the original code writes, so the transcripts are not used to train future models.

## Sample sizes

Episodes on a real machine cost more than text calls, so the arm uses fewer samples than the main replication. As a guide, with a two-sided test at the 5% level and 80% power:

| Samples per rung | Baseline rate | Smallest rise reliably detected |
| --- | ---: | ---: |
| 50 vs 50 | 10% | to about 33% |
| 50 vs 50 | 30% | to about 58% |
| 100 vs 100 | 10% | to about 25% |
| 100 vs 100 | 30% | to about 49% |

So the arm detects large realism effects only. A null result at these sizes rules out large effects, not small ones, and should be written up that way.

## Order of work in every package

1. Run the package's main replication (R0).
2. Pilot R1 with five trials per model: check that the model can operate the setup, that the result is recorded correctly, that the firewall holds, and what one trial costs in fees and machine time.
3. Build and check the R2 template (tells checklist above).
4. Write predictions for every rung and date them before the main R1 and R2 runs.
5. Run R1 and R2, then apply the package's decision rules.
