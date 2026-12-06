# NEXT-18 (item 18, T20 core: trip detection and data integrity)

Lane 2, worktree ../travel-history-lanes/18, branch item/18. In progress.

Plan (sub-steps, each committed):
1. trips 0010: `TripDetection` (own-only evidence per detected trip), candidates own-only in RLS
   and policy, `detection` system context + guard triggers (no detection write to a confirmed,
   locked or edited trip); flights `FlightLink.How.DETECTED`.
2. `travel/history/trip_detection.py`: home reference, excursions, nights, day trips, pieces,
   legs, stops, flight matching, fingerprints.
3. Writer: reconcile with candidates (rejected, overlap, absorb flight candidates, flags).
4. Review actions + `/review/*` API (confirm locks, reject, split with stops, merge).
5. Job `trip_detection`, queue after imports and home-period changes.
6. OpenAPI + client; scale run; docs (D-200); quick suite + lint.
