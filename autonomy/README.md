# Bounded autonomous sandbox

This package runs the communication improvement loop separately from operational V1. The existing V3.4 anchor compiler, four-agent runner and evaluators are reused. Nothing here records human approval or changes operational protocol selection. Python 3.12.11 and the existing environment suffice; no dependency was added.

## What a run does

One owner authorization binds an immutable whole-run policy and source/evidence fingerprints. The controller first screens two separate, stateless evaluator calls against eight independently reviewed, frozen calibration samples. It requires exact agreement with the gold verdict vectors, including positive, negative and uncertain examples, before making a coach proposal.

Each bounded cycle selects genuine recorded parent evidence, obtains one coach-generated one-role append, resolves the V3.4 anchor IDs in Python, and applies the existing compiler. Two evaluator calls independently assess purpose against the actual boundary, complete current instruction and frozen criteria. Coach justifications are not passed as evidence of merit. Invalid, uncertain or disagreed assessments are rejected without investigations.

An admissible candidate gets fresh parent-versus-candidate investigations on the existing six development cases, twice each, with reversed arm order across repetitions. Every completed investigation receives two fresh evaluator calls without arm labels, proposal advocacy or earlier verdicts. Python supplies record IDs/hashes and validates exact quotes, evidence access, every annotated fact and every rubric criterion. The existing evaluators calculate the scores. Failed or missing investigations remain in the planned denominator.

Automatic sandbox selection requires all objective and semantic gates below. Otherwise the parent is retained. A subsequent cycle uses the resulting sandbox version and actual recorded outcomes. If there is no observed selected-parent weakness, feedback construction stops rather than manufacturing one. All versions, rejected proposals, judgments and decisions remain recorded. There is no resume/reset/retry operation.

## Frozen automatic gates

- Existing append-only compiler, role/evidence boundaries and metric-capability checks pass; no placeholder transfer flags.
- Both purpose evaluators agree and all six purpose checks pass.
- The full counterbalanced schedule completes with known costs. Existing objective gates, delivery/citation checks and diagnosis checks pass.
- Existing semantic comparison reports improvement with no failure or uncertainty. Each candidate preserves all required annotated facts and passes mechanism/explanation requirements.
- Both investigation evaluators agree; unsupported-claim, contradiction, required-information-loss and uncertainty sweeps pass for every candidate output. Baseline uncertainty blocks comparison.
- The coach's predicted existing metric improves in at least two matched pairs. A correct label or valid JSON alone cannot pass.
- Token ratio is at most 1.25 and call-latency ratio at most 2.0, using the unchanged comparison code. Incomplete runs cannot appear more efficient.
- Source, evidence, previous cycle seals, attempt hashes, lineage and emergency-stop/deadline checks pass again before selection.

These are model judgments plus deterministic validation, not a semantic truth oracle. The two calls use the same configured model with different audit order; their errors may be correlated. Eight gold examples are an upfront screen, not proof of broad evaluator reliability. Uncertain judgments fail closed. Local reviewer metadata cannot cryptographically authenticate a human; the owner must establish the gold bundle's independent provenance before authorizing the frozen run. No real qualified gold bundle is included.

## Default exposure requiring future approval

`policy.json` freezes two cycles, two coach attempts, 48 investigation trials (192 agent attempts), and 116 evaluator attempts **including** 16 calibration attempts: **310 inference attempts maximum**, zero transport retries. Each attempted dispatch is charged before transport, including failures. There is one coach attempt per cycle; a later budgeted cycle is not a repair/retry of an earlier response.

Each request is limited to 100,000 serialized UTF-8 bytes and 4,096 requested output tokens. The whole-run reservation cap is 32,587,200 token units; the maximum requested output allowance is 1,269,760 tokens. Reservations conservatively charge serialized request bytes plus output allowance plus 1,024 overhead units, without refunds. This is an accounting bound, **not a provider-certified tokenizer or dollar ceiling**. Actual provider usage is recorded separately; missing input/output breakdowns stay unknown. Missing total usage or a reservation underestimate stops further calls. No current monetary price/quota claim is made.

The cooperative time limit is 7,200 seconds. The existing HTTP timeout is shortened to remaining time. `STOP` prevents another dispatch or selection; it cannot cancel an already submitted provider job, whose request must return or time out. All partially started investigations are retained.

## Offline commands

Run from `D:\AgentHarness`:

```powershell
.\.venv\Scripts\python.exe -B -m autonomy.cli check
.\.venv\Scripts\python.exe -B -m autonomy.cli demo --output D:\AgentHarness\runs\sandbox\autonomy-demo-20261205
```

The demo uses explicit synthetic proposals, known answers, judge verdicts and timing. It demonstrates selection, continuation from that selected sandbox parent, rejection of a candidate with no further improvement, and persistent evidence. It establishes no real discovery, calibration or performance gain. The live command does not import the demo module.

## Calibration and separate live authorization

Create an **unapproved, empty** review template:

```powershell
.\.venv\Scripts\python.exe -B -m autonomy.cli calibration-template --output D:\AgentHarness\review\autonomy-20261203\CALIBRATION_REVIEW_TEMPLATE.json
```

An independent reviewer must supply eight source-bound qualification samples: four purpose and four investigation examples, each task including pass/fail/uncertain. Every sample contains the exact evaluator `payload` and independently reviewed `gold` in the schema generated by `evaluation.schema(payload)`. Each also names `payload_file` and `gold_file`, whose actual reviewed bytes must match the inline values and the bundle's absolute-path SHA-256 map. Record reviewer/method/time and references to the underlying actual evidence. Qualification examples may be independently authored controls; label their provenance accurately rather than claiming they are real model results. Neither gold labels nor private criteria enter coach inputs. The template supplies no gold decisions or attestations. Mock bundles cannot qualify live operation.

After that prerequisite, prepare a **new** qualified freeze; the unqualified readiness scaffold is immutable:

```powershell
.\.venv\Scripts\python.exe -B -m autonomy.cli prepare --output D:\AgentHarness\runs\sandbox\autonomy-qualified-20261205 --calibration D:\AgentHarness\review\INDEPENDENT_CALIBRATION_GOLD.json
.\.venv\Scripts\python.exe -B -m autonomy.cli preflight --run D:\AgentHarness\runs\sandbox\autonomy-qualified-20261205
```

Only after the owner explicitly approves that returned fingerprint and its complete policy, the execution command is:

```powershell
.\.venv\Scripts\python.exe -B -m autonomy.cli run --run D:\AgentHarness\runs\sandbox\autonomy-qualified-20261205 --approve-sandbox-run APPROVE-FROZEN-SANDBOX --fingerprint 'EXACT_QUALIFIED_FINGERPRINT'
```

Suggested authorization text: “I authorize this exact sandbox fingerprint for up to two cycles, two coach attempts, 48 investigations/192 agent attempts, 116 evaluator attempts including calibration, the frozen request/output/reservation limits and two-hour limit, one-role appends, and sandbox-only selection under all frozen gates. No retries, operational promotion or remote export.” This is a template, not recorded authorization.

```powershell
.\.venv\Scripts\python.exe -B -m autonomy.cli stop --run D:\AgentHarness\runs\sandbox\autonomy-qualified-20261205
.\.venv\Scripts\python.exe -B -m autonomy.cli rollback --run D:\AgentHarness\runs\sandbox\autonomy-qualified-20261205 --to 'PRIOR_ANCESTOR_FINGERPRINT' --reason 'Owner rollback reason'
```

Rollback changes only terminal sandbox selection, retains cycle history and makes no inference calls. A running sandbox must stop first. A completed once-only run cannot be resumed; a further whole-run experiment needs another frozen authorization.

## Evidence and remaining limits

`state.json` and its integrity seal expose counters, lineage and cycle decisions. `attempts/` retains exact requests, raw generated content, provider metadata and usage; these files include **private evaluator inputs** and must not be published indiscriminately. Each cycle contains the public coach packet/proposal, candidate, schedule, native investigation traces, private evaluation, immutable seal and both human-review drafts. Drafts never attest human approval. Operational V1 remains selected even when the sandbox selects a child.

No validated unseen holdout exists: current data are ten development incidents and the experiment uses six. A defensible holdout needs newly authored, independently reviewed incidents and answers frozen before future proposals, excluded from coach/feedback and reserved for separately budgeted final evaluation. Re-labelling existing development cases does not create an unseen test set.

No live calls, remote exports or authenticated readbacks are authorized by this implementation. Native investigation artifacts retain the format supported by the existing saved-run Agent Lens exporter. Exporting modern coach/evaluator attempt records still needs a separately authorized adapter/readback; evaluator private inputs require an explicitly labelled projection, not a false claim of an unredacted public trace. No Studio changes are required for this offline controller.
