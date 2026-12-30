# Working on this repository

- State, open work and measured results: `docs/STATE.md`. Feature status: `docs/FEATURES.md`. Update both.
- Decisions: end of `ARCHITECTURE.md`. Setup: `CONTRIBUTING.md`. Checks: `docs/TESTING.md`.

Rules
- Never guess a coordinate system or vertical datum. Measure in metres in the project CRS.
- Never invent results, data or benchmarks. Label synthetic data. State limits with each result.
- Raw files are immutable. Every processing step adds provenance.
- Every project route goes through the role dependency (`Viewer`, `Editor`, ...). Strangers get 404.
- No raw SQL from users or models, and no endpoint that fetches a given URL.
- A visible control must work. Otherwise leave it out or disable it with a reason.
- Changed tool or API schema: run the contract test with `UPDATE_CONTRACTS=1`.
- Large data stays out of Git. New datasets need a verified licence in `datasets/registry.yaml`.

Environment
- The repository may sit on an exFAT drive: use `git -c safe.directory=... `.
- `apps/web/AGENTS.md` is written by Next.js. Read the bundled Next.js docs before using its APIs.
- Do not run builds, browser tests and backend tests all at once on a small machine.
