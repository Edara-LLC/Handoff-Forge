# Devpost handoff

**Project name** · HandoffForge

**One-line summary** · A multi-agent harness that learns from communication mistakes by testing changes to its own instructions.

**Project description**

An AI team can lose critical information even when every message arrives. A specialist might change a confidence score, or the Coordinator might misidentify which sources disagree. HandoffForge makes those errors visible by tracing a claim from its original source through every handoff.

Our Coach sees the measured failure, proposes a targeted protocol edit, and leaves the selection decision to a deterministic controller. The controller compares the current and proposed versions on matched cases, checks for regressions and efficiency, and uses a qualifying edit as the starting point for the next cycle. Evidence Fidelity shows two successive autonomous edits. Conflict Detection demonstrates the same loop on a second task, with its independent evaluation limitations reported alongside the selection gain.

CoreWeave ran the models. Agent Lens stores records of their inputs, outputs, timing, and handoffs. The Studio replays those records with clickable previews. The local controller and evaluator handle the testing and version-selection decisions.

## Project asset fields

| Devpost field | What to use |
| --- | --- |
| Code | Repository URL after this folder is committed and pushed |
| Documentation | Repository README URL, with [results and verification](RESULTS.md) linked from it |
| Forge Link | [HandoffForge Agent Lens project](https://forge.coreweave.com/agent-lens/atharv1-edara/handoffforge) |
| Video | Published demo video URL |
| Presentation slides | Published deck URL |

Use the full project URL for the Forge field. The direct conversation links are listed in [Results and Forge verification](RESULTS.md). A Forge sign-in with access to the project may be required to open them.

For GitHub or another Git host, initialize the repository in the folder containing `README.md`, commit the files, push to the repository you choose, and paste that repository URL into Devpost’s **Code** field. The folder and ZIP are ready for this step. The repository URL, video URL, and slides URL are supplied by the project owner once published.
