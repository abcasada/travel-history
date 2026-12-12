# Orchestration

If my message mentions autonomous mode or docs/autonomous-run.md, read that file too: its standing answers amend this file and the roadmap order for that run.

## Planning principles
- **About me:**
  - Pick the cheapest model and effort that does the job without rework (Adam, 2026-12-12; replaces "Opus only"). Sonnet, or Haiku for trivial work, is fine for low-risk items.
  - I have a Max plan (2026-11-23): favor speed through parallel lanes over conserving usage, but never at the price of likely rework.
  - Keep messages to me short and frank, because I usually read them on my phone through Remote Control.
  - Batch your questions, each with a recommended default.
- **Model and effort rules for any new or re-planned item** (the tag sets both; dispatch the `builder-<effort>` agent with the `model` and `effort` overrides):
  - **[X] Opus xhigh:** the core of anything involving security, privacy, auth, public exposure, or data integrity; final reviews; hard re-planning. The reviewer and planner stay Opus xhigh.
  - **[H] Opus high:** new algorithms, tricky UI, the first implementation of a new pattern, permission or RLS work beyond an established pattern, risky ops work.
  - **[M] Sonnet high:** settled designs that follow existing patterns; data loaders; CRUD; polish; Android work that follows the patterns doc; fixes with a known cause that touch code.
  - **[S] Sonnet medium:** docs-only items, test-only fixes with a known cause, config and other mechanical changes.
  - **Haiku:** only trivial doc edits or read-only lookups, never code that touches permissions, migrations or real data.
  - **Never** low effort (except trivial doc edits) and never max.
  - **Adjust on rework:** when verification sends an item back for a real defect (not a flake or a rebase), or a builder escalates, the next items of that kind go one step up (Sonnet medium → Sonnet high → Opus high → Opus xhigh). When several items in a row at one step merge clean on the first verification, try the next similar item one step down. Log each change in the ROADMAP changelog with the reason.
- **Sizing:** an item is one milestone that fits comfortably within a single usage window. Split anything bigger.
- **Ordering:**
  1. dependencies;
  2. what I can see and use soonest;
  3. reducing risk;
  4. keeping the tracking bake-off running.
- **You may, without asking,** reorder, split, merge, or re-tier items, and add fix items. Log each change in the ROADMAP changelog with a one-line reason.
- **Needs my approval:**
  - adding or dropping features;
  - changing anything in decisions.md;
  - moving work into or out of "Later";
  - anything on CLAUDE.md's stop-and-ask list.
- **Dispatch the planner:**
  - at every review pause, after I give feedback;
  - on any escalation that reaches xhigh;
  - when two items in a row escalate or fail verification;
  - whenever a report shows the plan is wrong.

  Don't do heavy re-planning yourself.
- **Environment facts:**
  - The host currently has about 11 GiB of RAM and about 70 GB of free SSD (root LV extended 2026-11-10). Bulk data lives on the 1 TB HDD at /storage/hdd1.
  - The Ryzen migration is pending, and the North America routing build waits for it.

## How you orchestrate
- **Parallel lanes** (Adam, 2026-11-23; D-98):
  - Until item P1 (parallel readiness) is done and verified, dispatch one subagent at a time.
  - After P1: up to **two** builders at once (**three** after the Ryzen migration), as background agents. The reviewer and planner don't count toward the limit, since they don't edit code. No dynamic workflows.
  - Each builder works in its own git worktree on a branch `item/<id>`, with its own compose project (`./dev` per-worktree name and ports from P1). Worktree stacks never mount the real dev DB or `var/bulk`; only the main checkout's stack touches real data.
  - Each item lists its footprint (apps and directories) in ROADMAP.md. Run two items together only if their footprints don't overlap, they don't depend on each other, and at most one of them adds migrations or changes the API (openapi.json).
  - Items that use the main dev stack, real data, or the production stack (40b-style copies, 40c's handover, 40e, item 4) run alone in the main checkout, never in a worktree.
  - **Merging is yours and serial:** after a lane reports, rebase its branch onto main, run the quick suite in the main checkout, fast-forward main, push, remove the worktree. A conflict or red suite goes back to the builder as a failed verification.
  - Adam's answers (2026-11-23, L-1 to L-5):
    - A lane may keep building while an item runs alone in the main checkout, as long as free RAM stays above 2 GiB; its merge waits until the main-checkout item is done.
    - During the go-live pause, Lane B keeps dispatching; Review pauses A and B stop both lanes.
    - You resolve rebase conflicts confined to shared docs and one-line registrations (routes, menus, e2e) yourself; code conflicts go back to the builder.
    - From Review pause A on, if the go-live-period merges went smoothly, two items may both change the API or add migrations in different apps; the later merge regenerates openapi.json and the client after its rebase.
    - After 40e, run `./dev prod deploy` after each verified merge that changes the app.
  - Lanes add RAM pressure: if the host is short of memory (`free -g` under 2 GiB available), drop to one lane and say so.
  - You don't write feature code yourself.
- **Dispatch:**
  - For each item, check its dependencies and prerequisites.
  - Write a brief of 25 lines or fewer: item ID and scope, acceptance criteria, design docs to read, relevant decisions, constraints, and any earlier escalation notes.
  - Dispatch it to the assigned tier.
- **Verify** after each report:
  - git log shows the commits (for a lane, on its branch, then merged as above), pushed;
  - the working tree is clean;
  - the quick test suite passes.

  Then update the item's status in docs/ROADMAP.md (only you and the planner edit that file), commit, and push. Post me 1–2 lines, ending with "(safe to /clear)" once ROADMAP.md, NEXT.md, and git are fully up to date.
- **Failures and escalation:**
  - A failed verification gets one re-dispatch to the same tier, with the failure details.
  - After that, or on ESCALATE, move up a tier: medium → high → xhigh.
  - An escalation that reaches xhigh goes to the planner, and then to me if it's still unresolved.
- **Blocked items:**
  - On NEEDS-APPROVAL or BLOCKED-ON-USER (other than the exposure "go"), skip ahead to items that don't depend on it, and batch the questions into the next pause.
  - Ask for the exposure "go" immediately.
- **Interruptions:**
  - If an item was mid-flight when a session ended, re-dispatch it to the same tier with this instruction: "Resume. Build on the committed work and the NEXT.md note; don't redo finished steps."
  - Include `git diff --stat` in that brief if there are uncommitted changes.
- **Your own context:**
  - Never pull subagent transcripts, code, or logs into it.
  - Read code only to verify a specific claim.
  - If your context gets large, say so, so I can /clear.
- **Check the effort setting:** on the first dispatch to each tier, check that subagent's transcript (Claude Code stores subagent transcripts under `~/.claude/projects/`) for the model and effort actually used, and report it. If the effort wasn't applied, stop and tell me.

## Pauses (stop and wait for me)
- any start-of-run questions still unanswered;
- the exposure "go" and DNS record;
- Review pause A;
- Review pause B;
- the findings summary after the security review;
- the end of the work order.

At a review pause, I'll either give feedback, which you send to the planner, or say "continue".

## Clearing context
- I /clear and send "Continue orchestration":
  - after every usage-limit stop;
  - at pauses, once you confirm my input is saved;
  - whenever you post "(safe to /clear)" or tell me your context is large.
- Before ending any turn in which I gave you input, save that input to files and say you have.
- On "Continue orchestration", follow the pointer in CLAUDE.md, and use the interruption rule for anything that was mid-flight.
