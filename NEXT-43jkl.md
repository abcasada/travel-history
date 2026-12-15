# NEXT-43jkl (lane 2, branch item/43jkl)

Done: 43j (rate-limit window pinned in tests/test_production.py, plus a clock-crosses-boundary test), 43k (backup/verify_raw.py reports MISSING and continues; backup/test_verify_raw.py; docs/restore.md, since docs/backups.md does not exist), 43l (Dockerfile whitenoise.compress, brotli dep, immutable test for hashed /app/assets, tests in test_spa_headers.py, D-510, docs/production.md).
Notes: golive-smoke builds from committed HEAD, so commit before running it. Hashed assets get WhiteNoise's 315360000 s max-age.
Orchestrator: renumber D-510 at merge if needed; mark 43j/k/l done in ROADMAP.
