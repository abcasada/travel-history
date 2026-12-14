# NEXT-43i (item 43i: transfer-offer push, `can_import_with_token`)

Branch `item/43i`, lane 2. No API change, no migration, no new decision beyond D-450 (renumber at merge; not added to decisions.md since nothing user-visible changed besides the push, noted in auth.md §7.5).

- Push for transfer offers: `trips/transfers.py notify_recipient` already calls `notify.notify_user`, which loops over `NOTIFY_CHANNELS`, so the `webpush` channel (item 37) delivers it with no code change. The subject ("you've been offered 2 trips") is the push body; path `/app/transfers`. Tests in `tests/permissions/test_transfers_api.py` decrypt the push and check no names, titles or email appear; without a subscription only email goes.
- `policy.can_import_with_token(user, token|None)` and `policy.token_has_scope` in core/policy.py. `UploadTokenAuth` uses `token_has_scope`; `POST /uploads` uses `can_import_with_token`. Same answers as before; table test in `tests/permissions/test_upload_tokens.py`.
- Docs: companion-upload.md (last paragraph), auth.md §7.5.
