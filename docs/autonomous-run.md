# Autonomous run

Adam's standing instructions for an unattended orchestration run (2026-12-06). They apply when his
message names this file, for example "Continue orchestration in autonomous mode". They amend
docs/ORCHESTRATION.md and docs/ROADMAP.md's execution order for that run. CLAUDE.md's guardrails
still apply in full.

## Goal

Get as much done as possible without Adam. Make the recommended choice on every open question,
record it in docs/decisions.md with the reasoning (and in PLAN.md §25 if Adam should look later), and
keep going. Never wait for Adam on anything the orchestrator can decide.

## Standing answers

- **Review pauses A and B don't block.** Keep building in roadmap order. Collect what Adam should
  look at in a "For Adam to review" list in NEXT.md; he reviews in batches later.
- **No backend merge freeze.** Merge every verified item to main when it's done. The delta review
  before 40e must cover everything merged since bebcc18; extend its checklist
  (docs/review/2026-11-24-go-live.md) as needed.
- **Two lanes, always busy.** Two items that both change the API or add migrations may run at once
  (L-4, applied early), while free RAM stays above 2 GiB. The later merge regenerates openapi.json
  and the client after its rebase.
- **Merge 21b and 14a-1 first,** then run `./dev manage load_boundaries` in dev.
- **When the order stalls,** dispatch the planner to re-plan or re-pair. Escalate to the planner,
  not Adam.
- **When a builder fails twice,** re-dispatch at the next tier up, then the planner. If it's still
  stuck, park the item (status `blocked`, reason in NEXT.md) and move on.
- **Tests:** quick suite at each merge; full suite (`./dev test`) at each milestone. Commit and push
  after every merge.

## Run window and usage limits (Adam, 2026-12-07)

- Keep working non-stop until 22:00 on Tuesday 2026-12-08 (local time). Adam may be unreachable
  for a couple of days.
- After every usage-limit stop, resume as soon as the limit resets: resume stopped builders where
  they left off (or re-dispatch with the interruption rule) and keep both lanes busy. The
  orchestrator schedules a recurring check-in (every 20 minutes) to do this without Adam.
- Use the recommended answer to every question; ask Adam only when his input is critical (the
  stop-and-ask list below), and keep building around it.

## Still stop and ask (skip past these to other work)

- Exposing anything to the internet (40e).
- Anything needing Adam's accounts or credentials: the Authentik provider and OIDC values (40c-2),
  `AGE_RECIPIENT`.
- Deleting or overwriting real data (item 4).
- Shared infrastructure: reverse proxy, tunnel, DNS, firewall.
- Host installs, and the North America Valhalla build.

## When the run ends

When finished or out of unblocked work, leave a short summary at the top of NEXT.md:

- what merged;
- decisions made for Adam;
- the "For Adam to review" list;
- what's waiting on him.
