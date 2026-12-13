# NEXT-45 (item 45, T39 session 2; lane 2, branch item/45)

Status: see the end of this file (updated at the finish). D-350 (renumber at merge if taken).
Footprint: `android/`, docs (android.md, companion-upload.md, android-desktop.md §19.1,
android-patterns.md, phases.md 9.2, resource-budget.md §21.11), PLAN.md, decisions.md,
THIRD_PARTY_NOTICES.md. No backend or frontend change.

## What exists now

- `:core` additions: `FileOutbox`, `UploadManager` (stage, enqueue, discard, retry, remove, sweep),
  `UploadEngine` + `RunDecision`, `RunnerKind`, `TripNumber`, `ShareRequest`, `Sentences`/`UploadRow`,
  `NotificationTexts`/`ResultReporter`; `UploadQueue` gained listeners, `addAll`, `retry`,
  `clearDone`, `unreported`, `hasRunnable`; `QueuedUpload.reported`.
- `:app` additions: `AtomicFileQueueStore`, `UploadRun`, `UploadScheduler`, `UploadJobService`
  (API 34+), `UploadWorker` (WorkManager), `UploadNotifications`, `UploadListViewModel`,
  `ShareViewModel` + `ContentSharedFiles`, `UploadScreens` (list and share screens), adaptive
  vector icon, manifest (share filters, job and foreground service, permissions).
- Tests: see "Test results".

## For item 44b / 44c and later

- **`trips_read` lands:** replace the typed number in `ShareScreen` (`share_trip_label` etc.) with
  a list; `TripNumber` can stay as the fallback. `Sentences.trip(id)` gives "trip 12": use the
  title then. The 404 at start is the only check of the trip today.
- **"Who am I" endpoint:** swap `UploadApi.checkToken()`'s nil-UUID probe (`ServerPairingChecker`).
- **Timeline uploads (`imports` scope):** the share filters only take `image/*`; add
  `application/json` and a second queue item kind then.

## For Adam

Real-device steps (item 8): docs/android.md "Check it on a real phone".
