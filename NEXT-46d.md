# NEXT-46d: backend type checking (D-460)

Done: `./dev typecheck` (mypy 2.4.1 + django-stubs 6.1.3, plugin on) is green over `backend/travel` and `backend/config`;
`./dev lint` runs it after ruff. Config in `backend/pyproject.toml`; how and why in docs/development.md "Type checking".
Dev image needs a rebuild once after merge (`./dev build`; the new pins are in `backend/requirements-dev.txt`).

- Decision D-460 (renumber at merge if needed): in docs/decisions.md and PLAN.md's one-liners.
- Not checked: `tests/` (factory_boy calls type as the factory class) and migrations.
- No real bugs found. Closest calls, all guarded at runtime: `tracking/payloads.py` (`ts` is None only after a
  PayloadError was raised), `media/uploads.py` passes a `PhotoUpload` where `history.uploads.receive_chunk` is typed
  for `UploadSession` (duck-typed, same fields; ignored with a reason).
- Behaviour-neutral edits beyond annotations: `assert x is not None` where an invariant already held
  (`history/uploads.py`, `sheet/apply.py`, `sheet/commit.py`, importers' raw file, `trip_detection._close`,
  `routing/matching.py`), `sheet/api.py` reads `batch.raw_file` instead of `raw_file_id` for the same test,
  `vehicles/services.py` walrus in the parent walk, `trips/transfers.py` reads `person_id` instead of popping it
  (the output dict is unchanged: the spread came first), `Sequence` defaults for `()` defaults.
- Ratchet: the module list in `[[tool.mypy.overrides]]` (about a dozen modules, ~90 suppressed findings, mostly
  nullable model fields such as `FlightRecord.date` and `.get()` on dicts keyed by a nullable `*_id`). Narrow a
  module, then delete it from the list. A quick way to see a module's findings: remove it from the list and run
  `./dev typecheck`.
- Test and lint results are in the final report.
