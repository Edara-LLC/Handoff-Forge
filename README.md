# HandoffForge

HandoffForge helps a team of AI agents learn from its communication mistakes. Three specialists send evidence to a Coordinator. A deterministic evaluator compares what each agent received with what it sent. A Coach proposes an instruction edit for an observed failure. The controller tests that edit against the current protocol on matched cases and keeps it only if it passes the frozen improvement, regression, and efficiency checks. A selected version becomes the next round’s starting point.

This submission covers **Evidence Fidelity** and **Conflict Detection**. The Studio replays genuine saved model calls on synthetic cases. Reviewers can run the demo and recompute both featured cases locally with Python. The replay and checks use zero inference calls.

## Open the demo

From this folder, run the prebuilt Studio with Python 3.11 or later.

```text
python -m http.server 4173 --bind 127.0.0.1 --directory demo
```

Open [HandoffForge Studio](http://127.0.0.1:4173/), choose **Start demonstration**, and open **HandoffForge in Action**. Use the next-event control to step through the handoffs. Each connection label opens the agent’s recorded message. Use the use-case picker to switch to Conflict Detection.

| Demo case | What to look for |
| --- | --- |
| **Evidence Fidelity** · `development-FR01` | Logs sends 70/100 after receiving 67/100 under a deliberately added rounding rule. Deployment changes 74/100 to zero in a separate error. Infrastructure preserves the queue-depth observation and its missing confidence score. |
| **Conflict Detection** · `selection-03`, repetition 2 | Logs and Deployment each report 38% humidity. Database reports 42% under the same conditions. Both versions preserve all seven relevant records. The Coordinator goes from one correctly matched conflict to two when it preserves the source IDs. |

The Studio also shows the actual Coach edits and before-and-after replays from later recorded comparisons. [Two demo case files](examples/demo-cases.json) · [Measured results and Forge verification](docs/RESULTS.md)

## Verify or rebuild from source

Run the deterministic case checks from the repository root.

```text
python -B scripts/check_demo.py
```

The check confirms that Coordinator intake matches the actual specialist reports and recomputes the official fidelity and conflict scores from those records. Development case FR01 scores 3/6 end-to-end. The two `selection-03` versions score 15/16 and 16/16.

To rebuild the frontend, use Node.js 24 and npm. Install the locked frontend dependencies once, then run the tests and build.

```text
cd studio/frontend
npm ci
npm test
npm run build
npm run preview -- --port 4173
```

The included prebuilt demo has its replay data beside its assets. The Vite preview serves the same checked data using the bundled read-only adapter. See [verification results](docs/VERIFICATION.md) for the checks run on this folder.

## Source map

| Path | Purpose |
| --- | --- |
| `src/handoffforge/` | Python runtime, model provider boundaries, protocol identity, and Agent Lens export/readback |
| `prototype/` | Deterministic benchmarks, recursive optimization, Coach admission, version selection, and telemetry |
| `prototype/reliability_coach_exploration/`, `prototype/reliability_coach_edits/` | Evidence Fidelity’s exploration runner and exact APPEND, REPLACE, and REMOVE compiler |
| `prototype/benchmark.py`, `prototype/resilient/` | Conflict Detection scorer and fault-tolerant recursive runner |
| `studio/frontend/`, `studio/backend/` | Studio frontend and earlier local read-only inspection API |
| `examples/`, `scripts/check_demo.py` | Recorded public demo fixtures and deterministic checks |
| `demo/`, `presentation-handoff/DEMO_EVIDENCE.json` | Prebuilt Studio and the hash-checked competition replay projection |

The submission copy includes the shared implementation and historical source for context. Independent holdout input definitions, reference files and per-case records stay in the research workspace. The Studio retains aggregate outcomes and authorized Forge links. The supported review commands above use the public demo evidence. Research entry points that depend on sealed runs or private data require their original workspace. `.env.example` lists optional live configuration names with blank secrets.

## Devpost

Use this folder as the root of the code repository. The [Devpost handoff](docs/DEVPOST.md) has the submission fields, a short project description, and the Forge link.
