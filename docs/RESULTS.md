# Results and Forge verification

## Evidence Fidelity

The task is to preserve claims, verification status, confidence, and qualifications across handoffs. The controlled recovery experiment deliberately added a Logs rounding rule to create a repeatable failure. The Coach generated two successive instruction edits. The controller first selected an edit that repaired Logs rounding and then selected an edit for a separate Deployment error. Fresh selection comparisons improved from **32/48 to 42/48** for the first edit and from **42/48 to 46/48** for the second.

In the independent three-arm evaluation, the final child preserved **46/48** records, the original non-defective control preserved **43/48**, and the intentionally defective parent preserved **34/48**. All three frozen comparisons passed. Two Infrastructure confidence mismatches remained.

- [FR01 development trace](https://forge.coreweave.com/agent-lens/atharv1-edara/handoffforge/conversations/handoffforge-automatic-prototype-reliability-uncertainty-recursive-fault-baseline-20261212-01-development-development-FR01)
- [Logs Coach proposal](https://forge.coreweave.com/agent-lens/atharv1-edara/handoffforge/conversations/handoffforge-automatic-prototype-reliability-uncertainty-recursive-fault-exploration-20261213-01-coach)
- [Deployment Coach proposal](https://forge.coreweave.com/agent-lens/atharv1-edara/handoffforge/conversations/handoffforge-automatic-prototype-reliability-uncertainty-recursive-fault-exploration-20261213-03-coach)
- [Independent evaluation · recovered arm example](https://forge.coreweave.com/agent-lens/atharv1-edara/handoffforge/conversations/handoffforge-reliability-three-arm-fault-holdout-20261213-trial-06)

## Conflict Detection

The task is to preserve evidence and report genuine disagreements between observations of the same measurement, subject, unit, and condition. The selected Coach edit improved selection fidelity from **92.98% to 99.22%**. In the displayed east-lobby pair, the Coordinator moved from **1/2 to 2/2** matched conflicts with the same inputs.

The first independent holdout improved in aggregate and failed four case-level regression checks. The follow-up improved descriptively from **98.20% to 98.96%**, below the frozen +2 percentage-point threshold. The frozen comparator raised a zero-denominator error on conflict-free cases, leaving the follow-up without an official gate verdict.

- [Selected Coach intervention](https://forge.coreweave.com/agent-lens/atharv1-edara/handoffforge/conversations/handoffforge-historical-import-prototype-communication-resilient-ten-cycle-20261209-02-coach)
- [East lobby · original](https://forge.coreweave.com/agent-lens/atharv1-edara/handoffforge/conversations/handoffforge-historical-import-prototype-communication-resilient-ten-cycle-20261209-02-comparison-15)
- [East lobby · improved](https://forge.coreweave.com/agent-lens/atharv1-edara/handoffforge/conversations/handoffforge-historical-import-prototype-communication-resilient-ten-cycle-20261209-02-comparison-16)

## What CoreWeave did

The featured Conflict Detection selection used direct CoreWeave/W&B inference. The later Evidence Fidelity recovery used OpenRouter as the gateway with CoreWeave FP16 pinned for Llama 3.3 70B Instruct. The exported Agent Lens conversations contain recorded agent/Coach messages, provider IDs, usage, and timing. The saved authenticated readbacks matched the exported records. Historical imports retain their original timestamps. HandoffForge performs protocol compilation, scoring, and selection locally. [Agent Lens project](https://forge.coreweave.com/agent-lens/atharv1-edara/handoffforge)
