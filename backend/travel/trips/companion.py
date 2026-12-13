"""The companion's trip picker (work-order item 44b, D-390): read only, through the view
`trips_companiontrip` (trips migration 0016), which shows a request made with a live
`trips_read` upload token the confirmed trips its account may add photos to, and nothing to
anyone else.

Order: trips in progress first, then by how far their dates are from today (a trip from last
week before one planned for next year), newest first on a tie. "Today" is the server's UTC date
with a day either side, so a trip counts as in progress wherever on Earth the phone is.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

from django.db import connection
from django.utils import timezone

LIMIT = 50

# The view decides which rows; only the order and the cap are here.
QUERY = """
SELECT id, title, start_date, end_date FROM trips_companiontrip
 ORDER BY (start_date <= %(late)s AND end_date >= %(early)s) DESC,
          CASE WHEN end_date < %(today)s THEN %(today)s - end_date
               WHEN start_date > %(today)s THEN start_date - %(today)s
               ELSE 0 END,
          start_date DESC, id DESC
 LIMIT %(limit)s
"""


@dataclass(frozen=True)
class CompanionTrip:
    id: int
    title: str
    start_date: dt.date
    end_date: dt.date


def picker_trips(today: dt.date | None = None, limit: int = LIMIT) -> list[CompanionTrip]:
    """The current request's picker list (empty outside a `trips_read` token's context)."""
    today = today or timezone.now().date()
    early, late = today - dt.timedelta(days=1), today + dt.timedelta(days=1)
    with connection.cursor() as cursor:
        cursor.execute(
            QUERY, {"today": today, "early": early, "late": late, "limit": limit}
        )
        rows = cursor.fetchall()
    return [CompanionTrip(*row) for row in rows]
