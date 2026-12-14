# Development

Everything runs in containers through `./dev` (`./dev help`; the command list is in CLAUDE.md).
The main checkout's dev stack is the compose project `travel-history`; its database holds real
data (Adam's Timeline import, hand-entered trips), so tests and experiments that might disturb
it belong in a lane.

## Type checking (backend)

`./dev typecheck [args]` runs mypy with the django-stubs plugin over `backend/travel` and
`backend/config` in the tools container (nothing on the host); `./dev lint` runs it after ruff, so
a green lint means a green type check (D-460). Pinned in `backend/requirements-dev.txt`: `mypy`,
`django-stubs` and `django-stubs-ext` (they must move together), and the `types-*` packages the
libraries lack (openpyxl, qrcode, defusedxml, Authlib; requests and PyYAML too). The cache lives
in `backend/.mypy_cache` (git- and docker-ignored), so a second run takes about half a minute.
Django Ninja ships its own types, so it needs no plugin.

The config is in `backend/pyproject.toml` (`[tool.mypy]`). Its intent is a baseline that finds
real mistakes without a rewrite, not `--strict`:

- `check_untyped_defs`, `no_implicit_optional`, `warn_unused_ignores` and `warn_redundant_casts`
  are on; unannotated functions are still checked, and a stale `# type: ignore` is an error.
- Migrations and `tests/` are not checked. Tests build objects through factory_boy, which mypy
  types as the factory class rather than the model, so most findings would be noise.
- Libraries with no types at all (`ijson`, `pywebpush`, `py_vapid`, `http_ece`, `gunicorn`) are
  `ignore_missing_imports`.
- Two override blocks list modules that have a known, documented gap. `travel.tracking.payloads`
  disables `valid-type` (its bounded strings come from a helper). The long list is the ratchet:
  modules where nullable model fields and `.get()` on a dict keyed by a nullable `*_id` aren't
  narrowed yet. They keep every check not named there. When you narrow a module, delete it from
  the list; new code should type-check without being added.
- Real exceptions are a line `# type: ignore[code]  # why`, never a bare ignore. The usual
  reasons: a functional `StrEnum(...)` (the schema names need it), a custom attribute on a
  request, a duck-typed upload session.

New public functions need type hints (CLAUDE.md); mypy checks what is annotated and the bodies of
everything else.

## Parallel lanes

Parallel build lanes (D-98, work-order item P1) let two builders work at once, each in its own
git worktree with its own dev stack. Only the main checkout's stack touches real data.

```
./dev lane new 40c-1          # from the main checkout
cd ../travel-history-lanes/40c-1
./dev test-quick              # its own DB container; the test DB is created there
./dev up && ./dev load-reference && ./dev e2e    # full stack, reference data, browser smoke
./dev lane list
cd ../../travel-history && ./dev lane rm 40c-1   # after the branch is merged into main
```

`./dev e2e` runs `e2e/smoke.mjs`, then `e2e/access.mjs` (request access, item 36: a SYNTHETIC
request on Django's own port, the Admin's email in Mailpit, a re-auth at the mock provider,
Approve, the provisioner stub's record and the approval email), then the PWA check. It makes
`dev-admin@example.test` an Admin first (`set_role`; a no-op where it is one), and
`e2e_cleanup` removes the request and its audit rows. New accounts see the honesty notice and
the first-login welcome; `e2e/firstlogin.mjs` clicks through both.

What `./dev lane new <item>` sets up:

- **Worktree and branch:** `../travel-history-lanes/<item>` on branch `item/<item>`, made from
  `main` (or the existing branch of that name).
- **`.env`:** built from `.env.example` with fresh secrets, never copied from the real `.env`.
  It names the lane (`TH_LANE`, `TH_LANE_ITEM`), and `./dev` refuses compose commands in a
  worktree whose `.env` doesn't.
- **Its own stack:** compose project `travel-history-lane-<item>`, so the DB volume, networks
  and containers are its own. Every image it builds is tagged `lane-<item>`
  (`travel-history-backend-dev`, `travel-history-backend`, `travel-history-backup`; D-121):
  `./dev` passes `TRAVEL_DEV_IMAGE_TAG` and `TRAVEL_IMAGE_TAG` from the lane's name, overriding
  its `.env`, so `./dev build` or `./dev up` in a lane never retags the main stack's images
  (`travel-history-backup:latest` included), also in lanes made before this. The main checkout
  passes neither, so its tags and rendered compose config are unchanged. The DB runs with
  `shared_buffers=256MB`.
- **Port block** (lane number n = 1, 2, …), bound to 127.0.0.1 only:

  | lane | web | mock OIDC | Mailpit | Vite | e2e browser (CDP) |
  |---|---|---|---|---|---|
  | main checkout | 8780 | 8781 | 8782 | 5173 | 9222 |
  | 1 | 8800 | 8801 | 8802 | 5180 | 9223 |
  | 2 | 8810 | 8811 | 8812 | 5190 | 9224 |

  8790 belongs to another app on this host, so lanes start at 8800.
- **Bulk storage:** the worktree's own `var/bulk`. `./dev` refuses a lane whose
  `TRAVEL_BULK_DIR` points outside its worktree. Only the public reference downloads in the main
  `var/bulk/reference` are copied in (GeoNames, OurAirports, OpenFlights). They're needed for
  `./dev load-reference` and the e2e, and GeoNames pins can't be downloaded again (D-94). Raw
  imports and media are never copied, and the main bulk is never mounted.
- **Valhalla:** lane stacks join the shared, stateless `valhalla` network like the main stack.
  Only the main checkout may run `./dev valhalla build|up|down`.
- **Refused in a worktree:** `./dev prod …` (including `import-from-dev` and `restore-test`),
  `./dev tracker …` and `./dev restore-test`.
- **The pre-commit hook** works in a worktree too: it mounts the common git dir, so gitleaks
  scans the staged changes there. It also refuses if gitleaks logs an error.

`./dev lane rm <item>` stops the lane's stack and deletes its volumes, image tags and worktree,
then deletes `item/<item>`, locally and on `origin`, once it is merged into `main`. "Merged"
means an ancestor of `main`, or, after a rebase that wasn't written back to the branch, every
commit has a patch-equivalent commit in `main` (`git cherry`). It deletes with `git branch -D`
because `-d` compares with the branch's upstream, which still holds the pre-rebase commits. It
refuses an unmerged branch or uncommitted changes unless `--force` is given, which keeps the
branch.

**The self-hosted basemap in a lane (item 46c, [basemap.md](basemap.md)):** a lane has its own
`var/bulk`, so `./dev basemap fetch kansas` and `./dev basemap fetch world` (310 MB, a minute)
put the archives there; add `TRAVEL_BASEMAP=on` to the lane's `.env`, `./dev up`, then
`./dev e2e --basemap`: it signs in, zooms into Kansas and expects ranged answers from `/basemap/`,
glyphs and sprites from the same origin and no request to a third party, then drags out of the
extract and expects the hosted style. Remove the line afterwards for the ordinary `./dev e2e`
(which waits for the hosted style).

**The hourly re-check in a lane:** development turns it off (`OIDC_SESSION_RECHECK_SECONDS=0`).
To see the SPA's automatic sign-in redirect (D-120), add `OIDC_SESSION_RECHECK_SECONDS=15` to
the lane's `.env` (never the main one), `./dev up`, then `./dev e2e --recheck`: it signs in at
the mock provider, waits until the session is due, saves a preference (`e2e_recheck`, left
behind) within the grace for writes (D-122: 15 s with this interval), opens Trips and expects
the provider's page (no Sign in screen), a return to `/app/trips` and the saved value, then
expects the Sign in screen for a second re-check within the minute. Then, in fresh tabs (D-131):
a stop being added when the check falls due stays through a place search's refused read, with
the "held" notice, and saving it lands and then signs in; past the grace a trip-title save is
refused with the input kept, "Sign in again in a new tab" signs in, and the same save lands
with no redirect (the trip it makes is deleted). About two minutes. Remove the line afterwards: the ordinary `./dev e2e` takes longer
than 15 seconds and would be sent to sign-in midway.

**Scratch files and logs:** lane builders run under one orchestrator session, so they share
its scratchpad directory. Put the item in every scratch file and log name
(`<scratchpad>/43a-test-quick.log`, not `test-quick.log`) so two lanes never overwrite each
other's output. Files inside the worktree (`e2e/out/`, `var/`) are already per lane.

**Memory:** each lane's test DB plus test run costs roughly a gigabyte, and a full lane stack
(with Vite and the mock OIDC server) more. When the host drops under about 2 GiB available
(`free -m`), run one lane only (docs/ORCHESTRATION.md).

## The Android companion

`./dev android build` builds the debug APK and `./dev android test` runs the JVM tests, in a
pinned JDK + Android SDK image (`android/docker/Dockerfile`, tagged by its hash, so lanes share
it). Gradle's caches and the debug signing key live in the checkout's `var/android/` (about
1 GB). The container is capped at 2560 MiB; check `free -m` before a build beside a lane's
tests. Details, release signing and installing: [android.md](android.md); code patterns:
[android-patterns.md](design/android-patterns.md).
