# NEXT-48: North America routing on Adam's desktop

## For Adam, now

The desktop build steps were first pushed as commit **f8f917e** on branch `item/48` (later fixes:
4b92668 and the final commit; use the branch head). Full guide: docs/valhalla-desktop.md
(sections 0 to 4). Until item 48 is merged, clone the branch; in an Ubuntu window:

    cd ~ && git clone --branch item/48 <the repository's GitHub URL> travel-history && cd travel-history
    ./dev valhalla desktop go

After the merge: `git checkout main && git pull` in that clone (same scripts).

1. Once: Docker Desktop's WSL integration for Ubuntu on, "start when you sign in" on,
   `.wslconfig` memory=26GB swap=32GB (then `wsl --shutdown`), sleep "Never" when plugged in.
2. `./dev valhalla desktop go` (you can close the window; about 2 to 5 hours).
3. `./dev valhalla desktop progress` any time; when done, `./dev valhalla desktop smoke`
   (four `ok` lines).
4. PowerShell (Admin): the two firewall rules in section 4 of the guide.
5. Send the desktop's IPv4 address (`ipconfig`).

If the build is killed for memory: `VALHALLA_BUILD_THREADS=4 VALHALLA_SKIP_DOWNLOAD=1 ./dev valhalla desktop go`.

## For the orchestrator, after merge and Adam's smoke

Deploy the merged main first (`./dev prod deploy`: the polygon and timeouts are in the image).
Then, with DESKTOP = Adam's IPv4 address (docs/production.md "North America routing (the desktop)"):

    curl -fsS -m 5 http://DESKTOP:8002/status
    # in ~/apps/travel-history-prod/.env.prod:
    #   VALHALLA_URL=http://DESKTOP:8002
    #   VALHALLA_COVERAGE=north-america
    #   VALHALLA_DATA_DATE=<date of extract_last_modified in the desktop's BUILD_INFO.json>  (optional)
    ./dev prod up
    docker exec travel-history-prod-web-1 python manage.py valhalla_smoke
    ./dev prod manage shell -c "from travel.routing.coverage import in_valhalla_coverage as c; print(c([(-71.208, 46.8139)]), c([(2.3522, 48.8566)]))"   # True False
    ./dev prod manage route_legs                 # dry run: counts and leg ids
    ./dev prod manage route_legs --apply         # one leg a second; re-run to resume

Fallback check (optional): with the desktop's service stopped (`./dev valhalla desktop down` on
the desktop), proposing a route in the app answers from ORS/FOSSGIS within about 3 s, and at once
for the next minute.

## Done (all on item/48)

- Desktop: `./dev valhalla desktop go|progress|logs|smoke|up|down|stop-build` (valhalla/desktop.sh,
  compose.desktop.yaml, serve.sh); build.sh resumes downloads and cleans killed builds. Tested on
  the server with Andorra under a separate project on 127.0.0.1 (build, serve, auto-reload on a
  new build, resume, incomplete-build cleanup, quick stop), and on a plain clone without .env.
- Coverage `north-america` (34 KB) + tests; connect timeout 3 s and 60 s skip + tests.
- `route_legs` command (travel/trips/route_backfill.py) + tests; `propose_route(self_hosted_only=)`.
- Docs: valhalla-desktop.md (incl. section 7, the Ryzen move), valhalla.md, production.md,
  threat-model.md, resource-budget.md, routing.md §13.5, decisions D-520, PLAN.md (D-520, Q-4).

## Tests (lane)

Quick suite 5224 + 552 passed (exit 0); lint exit 0; e2e exit 0; config tests rerun after the
compose/.env.example change: 147 passed.

## Open

- Real NA build numbers: copy the desktop's BUILD_INFO.json figures into resource-budget.md §21.2,
  and do routing.md §13.5's 20-route comparison, when Adam's build is done.
- Not verifiable here: Docker Desktop specifics on Windows (port publishing through the firewall
  rules, restart after sign-in); the guide says what to send if something differs.
