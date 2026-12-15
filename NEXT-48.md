# NEXT-48: North America routing on Adam's desktop

## For Adam, now (item 1 is commit f8f917e on branch item/48, pushed)

The build steps are in docs/valhalla-desktop.md (sections 0 to 4). Until item 48 is merged into
main, clone the branch:

    cd ~ && git clone --branch item/48 <the repository's GitHub URL> travel-history && cd travel-history
    ./dev valhalla desktop go

After the merge, `git checkout main && git pull` in that clone (same scripts). Check on it with
`./dev valhalla desktop progress`; when done, `./dev valhalla desktop smoke`, then the firewall
rules (section 4) and send the desktop's IPv4 address.

## Status

- [x] 1. desktop build + serve (f8f917e)
- [ ] 2. NA coverage polygon
- [ ] 3. production switch docs + fallback timeouts
- [ ] 4. route_legs management command
- [ ] 5. Ryzen move (in docs/valhalla-desktop.md section 7, done with item 1)
