# NEXT-40 (item 40, docs only)

Done: docs/go-live.md. New "0. Pre-exposure checks" (full `./dev test`, `./dev golive-smoke local`, full-history gitleaks) and "Optional extras after go-live" A Email (Resend), B Web Push, C Request access, D Public sharing, replacing the three "pending/later" sections. Kept an `request-access-later` anchor (auth.md links to it).

Confirmed to exist: `./dev prod manage|up|deploy|smoke|logs`, `./dev manage vapid_keys` (command in accounts), `./dev vapid-keys`, `./dev golive-smoke local`, `./dev test`, Django 6.1.2's built-in `sendtestemail` (honours MAILERS; checked in the dev image source), production start refusals (core/exposure.py request_access_problems), radius minimum 200 (settings.py).

Not confirmed (not run; docs only): the full-history gitleaks `docker run` line (modelled on .githooks/pre-commit; gitleaks v8.30.1 `git` scans all history), `sendtestemail` against a real Resend account, UI wording ("Me" tab, "Turn on notifications on this device", "Public sharing", "Access requests", "Invite links") taken from the prior runbook text. There is no project send-test command; Django's is used.
Not touched: production.md, ROADMAP.md, NEXT.md.
