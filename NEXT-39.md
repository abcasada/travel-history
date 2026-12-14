# NEXT-39 (item 39, T37 polish: public profiles and page polish)

Lane 1 (`../travel-history-lanes/39`, branch `item/39`, web 8800, Vite 5180). D-440 (renumber at
merge if taken). Draft: in progress.

## Done so far

- accounts 0011 (`allow_indexing`, `indexing_allowed_at`), public 0003 (builder v2: keyed
  100-300 m trim at zone edges, stop times opt-in, profile avatar/indexable, guards).
- API: sharing `show_times`; profile bio, avatar, indexing. Renderer: map data
  `/t/<slug>/map`, avatar `/pm/<id>/avatar`, robots follow the profile, map script via Vite
  manifest (`travel/public/assets.py`), per-page CSP.
- Backend tests extended (leak, trims, map/CSP, indexing, per-actor API + SQL).

## Next

- OpenAPI + client; SharingSection UI (times, bio, avatar, indexing) + Vitest; e2e; docs.
