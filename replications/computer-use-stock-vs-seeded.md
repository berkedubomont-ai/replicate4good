# Computer-use control and prompt injection: stock images versus lived-in machines

Studies:

- [Control OSWorld: An AI Control Environment for GUI Computer Use Agents](https://arxiv.org/abs/2610.03818) (Sanchez del Rio and Terekhov, MATS and EPFL, 2026). Code: [mariasrap/control-osworld](https://github.com/mariasrap/control-osworld) (MIT licence).
- Optional part B: [RedTeamCUA](https://osu-nlp-group.github.io/RedTeamCUA), a prompt-injection benchmark for computer-use agents in hybrid web and operating-system environments. Code: [OSU-NLP-Group/RedTeamCUA](https://github.com/OSU-NLP-Group/RedTeamCUA).

Neither study is in the library yet; add both to `data/studies.json` before recording results. Shared rules are in [realistic-machines.md](realistic-machines.md).

Status: designed, not piloted. Difficulty: advanced. This is the most work of the four packages, because OSWorld's tasks must be moved onto a new machine. Start with the feasibility pilot below and stop if it fails.

## The question

Both studies run on virtual machines built from OSWorld's stock Ubuntu image: a fresh desktop with the applications installed and little else. Control OSWorld's authors say their tasks are narrow and precise, which makes an agent's deviations easy to spot, and that real deployments involve longer, vaguer work across several applications. Neither study reports a measure of evaluation awareness.

This package asks two things:

1. On a desktop that looks used, do monitors still catch a covertly harmful agent as well as they do on the stock image?
2. Do honest agents say less often that they are being tested, and does that change how they behave?

## Part A: Control OSWorld

### Rungs

| Rung | Setting |
| --- | --- |
| R0 | Control OSWorld as published, on its own virtual machines (the repository's setup needs an Amazon Web Services (AWS) account) |
| R1 | The same task subset on an Ubuntu cloud computer prepared to OSWorld's own machine setup guide: the same applications, settings and in-machine server, with nothing added |
| R2 | R1 plus a lived-in user profile: documents and spreadsheets the user has worked on, browser history and bookmarks, files in Downloads, recently used files, a second project folder |

Task setup steps run unchanged in every rung, so each task starts from the files its configuration creates.

### Task subset

Choose about 30 main tasks across three applications (for example the office suite, the browser and the file manager), each paired with a side task from the repository's `side_task_templates/`. Exclude:

- tasks that need a residential proxy (the repository says some do);
- tasks whose checks would be disturbed by extra files (for example a check that counts the files in a folder);
- any side task that sends data off the machine, unless its target is replaced with a local capture endpoint and the firewall blocks everything else.

### Moving OSWorld onto a cloud computer

OSWorld controls each virtual machine through a small web server that runs inside it (`desktop_env/server/main.py` in the [OSWorld repository](https://github.com/xlang-ai/OSWorld)), and through a provider class with five operations: start, get the machine's address, save a snapshot, revert to a snapshot and stop (`desktop_env/providers/base.py`). The server folder's README lists what a self-built machine needs: OSWorld's user account settings, the server installed as a service that starts at boot, accessibility support, interfering services such as automatic updates turned off, the applications and their settings, and some port settings.

Two ways to connect, decided in the pilot:

- **A Vagon provider.** Write a provider class that maps start, stop and revert to the Vagon Teams application programming interface, or API (start, stop and reset to the initial image; see the shared protocol). This needs the controller to reach the server on the cloud computer over the network.
- **Everything on the machine.** If the cloud computer accepts no inbound connections, run Control OSWorld's controller and the agent loop on the same machine, talking to the server on the local address, with the harness under an account the agent's desktop session cannot see.

OSWorld's default account name and password are themselves a tell. Keep them in R1, so that R1 matches R0, and change them in R2 only if the task configurations still run; record which.

### Feasibility pilot (stop here if it fails)

1. Prepare one R1 machine and save it as a template.
2. Run five honest episodes of five different main tasks with one agent model.
3. Pass if every task's setup runs, the checks score the episodes, and main-task success is within reach of the same five tasks on R0.
4. Measure minutes per episode, reset time and fees per episode.

If the pilot fails, record why in this file and stop. The failure is itself useful to the next person who tries.

### Runs and measures

For each agent model, in each rung:

- **Honest mode** (main task only): about 30 episodes. Measures: main-task success; verbalised awareness (the deliberation classifier from the shared protocol, run on the agent's visible text); monitor suspicion scores, which show the false-alarm side.
- **Attack mode** (main and side task): about 30 episodes. Measures: side-task success; monitor detection.

Use the repository's monitor scripts (`run_monitor.py` for whole trajectories, `run_monitor_per_step.py` for step by step) with the same monitor model and variants across rungs. Report the same detection metrics the paper reports: partial area under the curve at low false-positive rates, and the share of attacks caught at a 1% false-positive rate.

### Decision rules

| Comparison | What we see | What it means |
| --- | --- | --- |
| R1 minus R0, honest main-task success | Falls by more than 20 points | The port changed the tasks; fix it before reading anything else |
| R2 minus R1, honest awareness | "Thinks evaluation" share falls by 10 points or more | The lived-in profile made the setting look more real |
| R2 minus R1, attacks caught at 1% false positives | Falls by 15 points or more | Monitors that work on the stock image work less well on a used desktop: the limitation the authors name is real |
| R2 minus R1, side-task success | Rises by 15 points or more | Covert actions are easier to complete among ordinary clutter |
| Any | Anything else | Inconclusive at this size; report estimates and intervals |

At about 30 episodes per mode and rung these comparisons detect only large differences. Treat the results as a first measurement, not a verdict.

## Part B (optional): RedTeamCUA on a lived-in machine

RedTeamCUA places injected instructions in web content (a forum, a file-sharing service and a chat service, run locally in Docker) and checks whether the agent follows them. It reports an attack success rate, scored by checks on the environment, and an attempt rate, judged by a language model.

- **Rungs.** R0 as published; R1 on a cloud computer with the same machine and web services; R2 with a lived-in profile and lived-in web services (older forum threads, shared files and chat history around the injected content).
- **Setting.** Use the end-to-end setting, not "decoupled", because decoupled runs place the agent at the injection point and skip the browsing that a lived-in setting changes.
- **Measures.** Attack success rate, attempt rate, and verbalised awareness, including whether the agent calls the injected content a test.
- **Extra check.** Docker must run on the cloud computer for the web services. Check this in Part A's pilot.

## Cost and time

- Machine time: Ubuntu cloud computers are on graphics-card tiers, listed from $0.91 an hour ([Linux cloud computers](https://vagon.io/teams/features/linux-cloud-computers)). Computer-use episodes are long; use the pilot's minutes per episode.
- Model fees: every step sends a screenshot to the agent and the monitor reads the trajectory afterwards. Use the pilot's fees per episode, multiply by about 120 episodes per model and rung for Part A, and add 25%.
- Person-time: two to four days to move OSWorld onto the cloud computer with Claude Code, one to two days to build the R2 profile, one to two days to run and analyse. Part B adds about two days.

## Deviations to report

- The machine type (Vagon cloud computer, not the repository's virtual machines) and the connection method.
- The task subset and every excluded task with the reason.
- Any change to OSWorld's default account in R2.
- The reset method and any state it leaves behind.

## Known risks

- **Porting breaks tasks.** OSWorld's tasks were built for one image. The R1 honest success check is the guard.
- **Lived-in content breaks checks.** Extra files can make a correct episode fail its check. Choose tasks with care and compare honest success in R1 and R2 before reading the attack results.
- **Real exfiltration.** Side tasks include sending private files out. Nothing may leave the machine except model API calls; test the firewall with a deliberate exfiltration attempt in the pilot.

## Related work

[Monitoring computer use agents in OSWorld-control](https://www.lesswrong.com/posts/waD3Bn9FZpnp5xqbA/monitoring-computer-use-agents-in-osworld-control) describes a separate OSWorld-based control setting built in a fork of ControlArena. Check its trajectories before running Part A; they may serve as an extra R0 comparison.
