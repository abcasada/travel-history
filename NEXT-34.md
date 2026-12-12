# NEXT-34 (item 34, T35: duplicate check, join, merge tool; D-320)

Lane 1, branch `item/34`. Fold into NEXT.md at merge, then delete this file.

## Design (decided; recorded as D-320)
- **Duplicates:** confirmed trips the caller can see whose dates overlap by at least half of the
  shorter trip, and that share people (at least half of the smaller trip's people; people =
  trip-level participants + leg includes) or, when either lists no one, have the same owner.
  Per-user dismissals (`trips_tripduplicatedismissal`, own-only RLS). Offered on the trip page
  (banner) and as "Possible duplicates" on /review (covers app, sheet import, review accept).
- **Merge** (same owner): Admin/Member who may edit both trips' core; survivor default = the
  earlier created. Everything moves in place (ids kept; routes untouched), photos' files move to
  the survivor's folder, participants union (consent AND), visibility the narrower, dates widen,
  flags and owner's sheet links follow, detection kept/moved/dropped (fingerprint remembered),
  other trip deleted, audit `trip_merge`.
- **Join** (cross owner): the owner of trip O moves it into trip S they may contribute to: legs
  become their contributions (scope author, people kept only if already on S), notes/photos/
  tags/tracks keep authors, trip notes become a note, stops stay behind (labels kept), people
  not on S aren't added, flags dropped, sheet links cleared; refused into a public trip unless O
  is public (D-109). Audit `trip_join`.
- SECURITY DEFINER `app.merge_trips` / `app.join_trip` (RLS rightly stops even the owner moving
  others' contributions), checked by `app.can_merge_trips` / `app.can_join_trip` = policy.
- API: `GET /trips/duplicates`, `GET /trips/{id}/duplicates`, `POST
  /trips/{id}/duplicates/{other}/dismiss`, `GET /trips/merge/preview`, `POST /trips/merge`,
  `POST /trips/{id}/join`; `access.merge`, `access.join` flags.

## Progress
- (nothing committed yet)
