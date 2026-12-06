"""Statistics caches (statistics.md §15.2, work-order item 28).

Derived data only: every row is recomputed from the trips tables and the territory boundaries
(`travel.stats.territories`), never edited. Rows are per trip, so row-level security can show a
row exactly to whoever may see its trip (`app.can_view_trip`), and only the trip's owner (the
refresh runs as them) writes them (stats migration 0002).
"""

from django.db import models

from travel.geo.models import Territory


class TerritoryVisit(models.Model):
    """A person was in a territory on a trip. `mode` is `through` (any saved route geometry of
    a leg they were on crosses it, or a stop or leg end in it) or `stopped` (a stop of at least
    the minimum dwell, or a leg end, in it); every `stopped` row has a `through` twin. Dates are
    the first and last local day of that trip's visits."""

    class Mode(models.TextChoices):
        THROUGH = "through", "Passed through"
        STOPPED = "stopped", "Stopped in"

    trip = models.ForeignKey("trips.Trip", on_delete=models.DB_CASCADE, related_name="+")
    person = models.ForeignKey("accounts.Person", on_delete=models.DB_CASCADE, related_name="+")
    level = models.CharField(max_length=8, choices=Territory.Level.choices)
    code = models.CharField(max_length=16)
    mode = models.CharField(max_length=8, choices=Mode.choices)
    first_date = models.DateField()
    last_date = models.DateField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["trip", "person", "level", "code", "mode"], name="territoryvisit_unique"
            )
        ]
        indexes = [
            models.Index(fields=["person", "mode", "level"], name="territoryvisit_person_idx")
        ]

    def __str__(self) -> str:
        return f"{self.person_id} {self.mode} {self.level} {self.code} on {self.trip_id}"


class TripTerritoryState(models.Model):
    """When a trip's territory rows were last computed, and from which inputs: `fingerprint` is
    a hash of everything the result depends on (legs, current route versions, stops, places,
    participation, the boundary build), so a refresh recomputes only trips that changed."""

    trip = models.OneToOneField(
        "trips.Trip", on_delete=models.DB_CASCADE, primary_key=True, related_name="+"
    )
    fingerprint = models.CharField(max_length=64)
    computed_at = models.DateTimeField()

    def __str__(self) -> str:
        return f"territories of trip {self.trip_id}"
