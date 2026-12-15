"""Give trips to another account from the server, at once (item 47, D-500). Owner role only,
like set_role; a dry run unless --execute:

  ./dev prod manage reassign_trips --to ACCOUNT --owner ACCOUNT                 what would move
  ./dev prod manage reassign_trips --to ACCOUNT --participant PERSON_ID --before 2019-01-01
  ./dev prod manage reassign_trips --to ACCOUNT --trip 12 --trip 15 --execute   move them

ACCOUNT is an account id or email. Every filter given must hold: --trip (repeatable), the
current --owner, a --participant (a person id, trip-level or added to a leg), trips starting
--before a date or --after (on or after) it. Only confirmed trips are chosen; trips the account
already owns are listed and left alone. What happens is what the Admin's "Change owner" does in
the app (`app.reassign_trips_core`): purpose by name, detection evidence dropped, a pending
offer withdrawn, the giver's public sharing reset; one audit row (`trip_reassign`, no actor,
`via = command`)."""

import datetime as dt

from django.core.management.base import BaseCommand, CommandError

from travel.accounts import handover
from travel.core import policy
from travel.trips import reassign
from travel.trips.services import TripError


def _date(value: str) -> dt.date:
    try:
        return dt.date.fromisoformat(value)
    except ValueError as exc:
        raise CommandError(f"not a date (YYYY-MM-DD): {value!r}") from exc


class Command(BaseCommand):
    help = "Change the owner of confirmed trips (dry run unless --execute)."

    def add_arguments(self, parser):
        parser.add_argument("--to", required=True, help="the new owner: account id or email")
        parser.add_argument("--trip", type=int, action="append", default=[], help="trip id")
        parser.add_argument("--owner", help="only trips this account owns now (id or email)")
        parser.add_argument("--participant", type=int, help="only trips this person id is on")
        parser.add_argument("--before", type=_date, help="only trips starting before this date")
        parser.add_argument("--after", type=_date, help="only trips starting on or after it")
        parser.add_argument("--execute", action="store_true", help="commit (default: dry run)")

    def handle(self, *_args, to, trip, owner, participant, before, after, execute, **_options):
        try:
            handover.require_owner_role()
            target = reassign.account(to)
            selection = reassign.Selection(
                trips=trip,
                owner=reassign.account(owner).pk if owner else None,
                participant=participant,
                before=before,
                after=after,
            )
            trips = reassign.select(selection)
        except handover.Refused as exc:
            raise CommandError(f"refused: {exc}") from exc
        except TripError as exc:
            raise CommandError(exc.message) from exc
        who = f"account {target.pk} ({target.display_name or target.email}, {target.role})"
        if not policy.can_own_trips(target):
            raise CommandError(f"{who} can't own trips: only an active Admin or Member can")
        moving = [t for t in trips if t.owner_id != target.pk]
        self.stdout.write(f"To {who}: {len(moving)} trip(s) would move")
        for t in trips:
            start = t.start_date.isoformat() if t.start_date else "no date   "
            note = "  (already theirs)" if t.owner_id == target.pk else ""
            self.stdout.write(
                f"  {t.pk:>6}  {start}  from account {t.owner_id:<4} {t.title[:60]}{note}"
            )
        if not moving:
            self.stdout.write("nothing to do")
            return
        if not execute:
            self.stdout.write("dry run: nothing changed (add --execute)")
            return
        try:
            result = reassign.reassign_as_operator(moving, target)
        except TripError as exc:
            raise CommandError(exc.message) from exc
        self.stdout.write(
            self.style.SUCCESS(
                f"moved {len(result['trips'])} trip(s) to {who}; audit row {result['audit_id']}"
            )
        )
