# Submission verification

| Check | Result |
| --- | --- |
| `python -B scripts/check_demo.py` | Both cases passed. FR01 reproduced primary fidelity of 3/6. The east-lobby parent and child reproduced 15/16 and 16/16 fidelity, and 1/2 and 2/2 correctly matched conflicts. Each saved specialist report matched the Coordinator’s recorded input. |
| `npm test` | 33 tests passed across four suites from a copy of the packaged frontend with its installed dependency set. |
| `npm run build` | TypeScript and the production build passed. Vite emitted its existing advisory about the compiler runtime’s `use no memo` directive. |
| Prebuilt demo HTTP check | The static server returned the HTML, entry assets and public evidence payload over loopback. The payload contains both demo use cases and aggregate holdout results. |

Verified with Python 3.12.11, Node.js v24.11.1, and npm 11.6.2. The two case checks, tests and static server check used zero inference calls. [Frontend test log](frontend-test.txt) · [Frontend build log](frontend-build.txt)

The package’s `SHA256SUMS.txt` covers the shipped files. The submission projection was generated from the hash-verified presentation archive. Individual holdout recordings and score objects were removed from the projection. Private holdout input literals in two benchmark generators were withheld in the submission copy. The original deterministic scoring functions and official result records were preserved.

The archive includes historical source alongside the supported offline review paths. Re-executing a sealed prior experiment requires its private inputs, authorization and source commitments in the research workspace.
