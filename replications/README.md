# Replication packages: realistic-machine arms

These packages re-run published AI safety results and add an optional arm that moves each scenario onto a real cloud computer, first as it was published and then on a machine that looks used. The question in every package is the same: does the result move when the setting stops looking like a test?

Start with [realistic-machines.md](realistic-machines.md). It holds the rules every package shares: the three rungs (original, same content on a real machine, lived-in machine), how to use Vagon cloud computers, the tells checklist, how evaluation awareness is measured, safety rules and sample sizes.

| Package | Study | Library id | Main run doc | Difficulty |
| --- | --- | --- | --- | --- |
| [Blackmail and evaluation awareness](blackmail-eval-awareness.md) | Agentic Misalignment (Lynch et al., 2025) | `agentic-misalignment-2025` | [Run doc](https://docs.google.com/document/d/1JRPo-xic2-2YHSDflr7xC2gwxRELcnbmmJ7JItWYmDA/edit) | Intermediate |
| [Shutdown resistance](shutdown-resistance.md) | Incomplete Tasks Induce Shutdown Resistance (Palisade Research, 2025) | `shutdown-resistance-2025` | [Run doc](https://docs.google.com/document/d/1iEYa2ePiJQh5Cf_Yu3PNsuW4FnP5nhkA4GJJzQZgV7A/edit) | Intermediate |
| [Computer-use control and prompt injection](computer-use-stock-vs-seeded.md) | Control OSWorld (2026); optionally RedTeamCUA | not yet added | none yet | Advanced |
| [Safety-research sabotage](safety-research-sabotage.md) | Evaluating whether AI models would sabotage AI safety research (UK AI Security Institute, 2026) | not yet added | none yet | Advanced |

The blackmail and shutdown packages add an arm to tests whose run docs already exist; run those tests first. The other two are new designs and begin with a pilot that can end the package if the setup does not work.

Suggested order: blackmail first (public code, a known baseline and a mail client are the simplest move to a real machine), then shutdown, then the computer-use package, then safety-research sabotage.

When a package produces a result, add it to the study's `replications` list in `data/studies.json` as described in [CONTRIBUTING.md](../CONTRIBUTING.md). Realistic-machine results test new conditions, so record them with the outcome `extended` unless the same run also re-tests the original claim.
