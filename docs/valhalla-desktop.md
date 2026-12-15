# North America routing on the Windows desktop

Adam approved this on 2026-12-15 (D-520): the full North America Valhalla build runs on his
Windows 11 desktop (Core Ultra 7 270K Plus, 24 cores, 32 GB RAM, NVMe SSD), which then serves
routes to the production app on the server over the home LAN. The app stays on the server; only
the server may reach the desktop's port 8002 (Windows firewall rules below). When the desktop is
off or asleep, the app falls back to its other routing providers as it does today
(docs/design/routing.md §13). How production switches over: [production.md](production.md)
"North America routing (the desktop)". The server's own Kansas setup: [valhalla.md](valhalla.md).

Everything below is copy-paste. Ubuntu commands go in an **Ubuntu** window (Start menu →
Ubuntu); PowerShell commands go in **PowerShell (Admin)** (right-click Start → Terminal (Admin)).

## 0. Once, before the first build

1. **Docker Desktop:** Settings → General: tick **Use the WSL 2 based engine** and **Start Docker
   Desktop when you sign in**. Settings → Resources → WSL integration: switch on **Ubuntu**.
   Apply & restart.
2. **WSL memory:** the file `C:\Users\<you>\.wslconfig` should hold:

   ```
   [wsl2]
   memory=26GB
   swap=32GB
   ```

   After creating or changing it, in PowerShell: `wsl --shutdown`, then start Docker Desktop
   again.
3. **Sleep:** Settings → System → Power → when plugged in, put the device to sleep after
   **Never** (the screen can still turn off). An asleep desktop means no North America routing
   until it wakes; the app falls back meanwhile.
4. **The desktop's LAN address**, for production's `VALHALLA_URL`: in PowerShell run
   `ipconfig`, and send the "IPv4 Address" of the Ethernet (or Wi-Fi) adapter, e.g.
   `192.168.1.23`. If it ever changes, production's `VALHALLA_URL` must change with it (a DHCP
   reservation in the router keeps it fixed; that's a router change, your call).
5. **Check Docker from Ubuntu:** in a new Ubuntu window, `docker version` should print a Client
   and a Server section. If it says it can't connect, step 1's WSL integration is off.

## 1. Build and serve: one command

In an Ubuntu window (this clones into your Linux home, on WSL's own disk; never build under
`/mnt/c`, which is many times slower):

```
cd ~ && git clone <the repository's GitHub URL> travel-history && cd travel-history
./dev valhalla desktop go
```

`go` checks that Docker answers, that the clone isn't on the Windows drive, that at least 150 GB
is free and how much memory WSL has. Then it starts the service (which waits for the first build)
and the build, both owned by Docker rather than the window: **you can close the window, or
disconnect remote desktop, at any time.** When the build finishes, the service loads it by itself
within a minute and answers on port 8002.

What the build does (`valhalla/build.sh`, image `valhalla-scripted:3.9.1`, the same as the server):
downloads Geofabrik's `north-america-latest.osm.pbf` (about 20 GB; US, Canada, Mexico and
Greenland) with a generic User-Agent, resuming if interrupted, checks its md5, builds time zones,
admin areas and tiles with **8 threads** in a **24 GB** container, elevation and transit off as on
the server, then packs the tiles into one `tiles.tar` and switches `valhalla/data/current` to it.

Why 8 threads (D-520): the budget's estimate is 16–28 GB peak with 4 threads, low confidence,
where most of the peak is the parsed OSM data, which doesn't grow with threads, and each extra
thread adds roughly 1–2 GB (its tile cache is capped at 256 MB, plus the tile it is building).
Europe needed more than 16 GB with default threads; North America has been built on 64 GB with
many. 8 threads lands around 20 GB inside the 24 GB limit, leaving 2 GB of the 26 GB VM for WSL
and Docker; the 32 GB swap catches a spike (slower, not killed). More threads would gain little:
the long stages are mostly limited by memory and disk, not cores.

### Expected durations (estimates; the real ones land in `BUILD_INFO.json`)

| Stage | Expected |
|---|---|
| download (≈ 20 GB) | 10 min at 300 Mbit/s; about an hour at 50 Mbit/s |
| md5 check, time zones | 2–5 min |
| admins | 10–30 min |
| tiles | 1½–4 h (the long one) |
| tar | 10–20 min |
| **total** | **about 2–5 hours** |

Disk: about 150 GB at the peak, about 25–40 GB afterwards (the extract plus one build; the
extract is kept for the next rebuild and can be deleted: `rm valhalla/data/pbf/*.pbf`).

## 2. Check on it

```
cd ~/travel-history && ./dev valhalla desktop progress
```

It shows whether the build is running or finished (exit code, "out of memory"), its current stage
(the last `==` line: download, config, time zones, admins, tiles, tar, switch), the newest log
lines, its memory and CPU, disk use, the VM's memory and whether the service answers.
`./dev valhalla desktop logs` follows the log live (Ctrl+C stops following, not the build).

Expected noise: during "admins", dozens of red `ERROR ... NOT NULL constraint failed:
admin_access.admin_id. Ignore if not using a planet extract` lines (countries outside the
extract). They are harmless.

## 3. When it's done: test it

```
cd ~/travel-history && ./dev valhalla desktop smoke
```

Four `ok` lines (Wichita → Salina, Montréal → Québec City, Anchorage → Fairbanks, Mexico City →
Puebla) with their kilometres and times. Then tell the orchestrator; it checks from the server
and switches production over.

## 4. Windows firewall: only the server may connect

In **PowerShell (Admin)**, paste both lines. The first allows the server (192.168.1.5); the
second blocks every other address, which also overrides any broad "allow Docker" rule Windows may
have created when Docker first listened (block rules win over allow rules):

```
New-NetFirewallRule -DisplayName "Travel History Valhalla - allow server" -Direction Inbound -Protocol TCP -LocalPort 8002 -RemoteAddress 192.168.1.5 -Action Allow -Profile Any
New-NetFirewallRule -DisplayName "Travel History Valhalla - block others" -Direction Inbound -Protocol TCP -LocalPort 8002 -RemoteAddress "0.0.0.0-192.168.1.4","192.168.1.6-255.255.255.255","::-ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff" -Action Block -Profile Any
```

If Windows ever pops up "Allow Docker Desktop Backend on networks?", either answer is fine: the
block rule still keeps everyone but the server out.

**Check the rules:**

```
Get-NetFirewallRule -DisplayName "Travel History Valhalla*" | Format-Table DisplayName,Enabled,Action,Direction
Get-NetFirewallRule -DisplayName "Travel History Valhalla*" | Get-NetFirewallAddressFilter | Format-Table RemoteAddress
```

**Check it works:** from the server, `curl -m 5 http://<desktop-ip>:8002/status` answers with a
small JSON (the orchestrator runs this). From the desktop itself, `curl.exe -m 5
http://localhost:8002/status` answers too (loopback isn't filtered). From a phone or laptop on
the LAN or VPN, the same URL times out.

**Remove them** (when Valhalla moves to the Ryzen, or to stop serving the LAN):

```
Remove-NetFirewallRule -DisplayName "Travel History Valhalla*"
```

## 5. If the build fails

Run `./dev valhalla desktop progress` first.

- **"out of memory: true"** or exit code 137: too many threads for the memory. Rebuild with
  fewer, reusing the downloaded extract:
  `VALHALLA_BUILD_THREADS=4 VALHALLA_SKIP_DOWNLOAD=1 ./dev valhalla desktop go`
  (still killed: `VALHALLA_BUILD_THREADS=2`). Check that `.wslconfig` took effect: `free -g` in
  Ubuntu should show a total of about 25.
- **The download stopped** (network, reboot, closed Docker Desktop): `./dev valhalla desktop go`
  again; it resumes the partial file.
- **"md5 mismatch":** Geofabrik published a new extract during the download. `go` again; it
  starts the download over.
- **Windows or Docker Desktop restarted during the build:** `go` again. The unfinished build
  directory is removed by itself; a finished download is kept.
- **"No space left on device":** free space on C: (the WSL disk grows into it) and `go` again.
- **Anything else:** send the orchestrator the output of `progress`.

A failed build never touches the running service or `current`.

## 6. Day to day

- **After a reboot:** the service comes back on its own once you sign in to Windows (Docker
  Desktop starts at sign-in, then restarts the container). Until then the app uses its fallback.
- **Rebuild with fresher map data** (Geofabrik updates daily; quarterly is plenty):
  `cd ~/travel-history && git pull && ./dev valhalla desktop go`. The old tiles keep serving
  until the new build is ready; the service then switches by itself. The newest two builds are
  kept for rollback. Saved routes are never recomputed (rule 5); new tiles only affect new routing.
- **Stop serving / start again:** `./dev valhalla desktop down` / `./dev valhalla desktop up`.
- **Stop a running build:** `./dev valhalla desktop stop-build`.
- **Memory afterwards:** the service needs about 1–4 GB. WSL hands unused memory back to Windows
  slowly; `wsl --shutdown` frees it at once (Docker Desktop then needs restarting, and the
  service comes back with it). The 26 GB setting only matters while building.

## 7. Moving it to the Ryzen later

When the server moves to the Ryzen (docs/design/host.md), Valhalla can move back next to the app
without rebuilding:

1. On the desktop, find the build: `ls ~/travel-history/valhalla/data/builds/` (the newest, or
   the one `readlink ~/travel-history/valhalla/data/current` names).
2. Copy that whole directory to the Ryzen's checkout as `valhalla/data/builds/<the same name>/`
   (its `valhalla.json` uses `/data/builds/<name>/` paths, so keep the name), e.g. from Ubuntu:
   `rsync -a --info=progress2 ~/travel-history/valhalla/data/builds/<name> <user>@<ryzen>:apps/travel-history/valhalla/data/builds/`.
3. On the Ryzen: `cd ~/apps/travel-history/valhalla/data && ln -sfn builds/<name> current`, then
   `VALHALLA_MEM_LIMIT=4g ./dev valhalla up && ./dev valhalla smoke` (no published port; the app
   reaches it as `valhalla:8002` on the shared network). Put `VALHALLA_MEM_LIMIT=4g` where `./dev
   valhalla up` runs from (the shell profile, or the command line each time).
4. In `.env.prod`, set `VALHALLA_URL=http://valhalla:8002` (keep `VALHALLA_COVERAGE=north-america`),
   then `./dev prod up`.
5. On the desktop: `./dev valhalla desktop down`, remove the firewall rules (section 4), and
   delete `~/travel-history/valhalla/data` when you no longer want the copy.
