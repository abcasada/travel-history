"""Distance and flight statistics at a realistic size (work-order item 29, D-210).

SYNTHETIC: the same throwaway account and random trips as territory_scale.py (item 28: 460
trips, 930 legs, about 7.5 M road vertices), built in one transaction that is rolled back at
the end, so nothing is left behind.

    ./dev shell -c "import runpy; runpy.run_path('tests/scale/distance_scale.py',
                    run_name='__main__')"   (one line)

Needs the airports and boundaries (`./dev load-reference`). Times, as `travel_app` under the
account's RLS context, what each statistics request does: reading the person's legs (with the
stored `route.length_m` of every current route), and each summary; and, for comparison, the
same read measuring every geometry again (`ST_Length(geom::geography)`). Not collected by pytest.
"""

from __future__ import annotations

import random
import time

from tests.scale.territory_scale import build


def main() -> None:
    from django.db import connection, transaction

    from tests.factories import user_with_person
    from travel.core.rls import rls_context
    from travel.stats import distances

    rng = random.Random(28)  # noqa: S311 (synthetic test data, not secrets)
    with transaction.atomic():
        started = time.monotonic()
        user = user_with_person(display_name="Synthetic distance scale")
        legs, vertices = build(user, rng)
        print(f"built {legs} legs, {vertices} road vertices in {time.monotonic() - started:.0f} s")
        with connection.cursor() as cursor:
            cursor.execute("SET LOCAL ROLE travel_app")
        with rls_context(user.pk):
            for attempt in (1, 2):
                t = time.monotonic()
                rows = distances.person_legs(user, user.person)
                read = time.monotonic() - t
                t = time.monotonic()
                summary = distances.distance_summary(rows, None)
                flights = distances.flight_summary(rows, None)
                summarize = time.monotonic() - t
                print(
                    f"run {attempt}: read {len(rows)} legs in {read:.2f} s; summaries in "
                    f"{summarize * 1000:.0f} ms; total {summary['total_m'] / 1000:,.0f} km, "
                    f"{flights['flights']} flights"
                )
            measured_sql = distances._LEG_SQL.replace("r.length_m", "ST_Length(r.geom::geography)")
            ids = distances._candidate_trips(user, user.person)
            with connection.cursor() as cursor:
                t = time.monotonic()
                cursor.execute(measured_sql, ["flight", "flight", ids])
                cursor.fetchall()
                print(f"same read with ST_Length per route: {time.monotonic() - t:.2f} s")
        transaction.set_rollback(True)


if __name__ == "__main__":
    main()
