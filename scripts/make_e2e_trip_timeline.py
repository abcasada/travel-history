"""Build e2e/fixtures/timeline-trips-synthetic.json, the Timeline export `./dev e2e` imports so
trip detection has candidates for the review queue (work-order item 19). SYNTHETIC: two weeks
of June 2019 around an invented home on a public city-centre point (Hays, Kansas), with two
overnight road trips to public city-centre points: two nights in Kansas City (June 5-7) and one
night in Denver (June 10-11). The e2e confirms a home period over the fortnight first (nothing is
detected without one, D-200), then confirms one candidate and rejects the other.

Standard library only; run with any Python 3 (in a throwaway container, nothing on the host):

    docker run --rm --user "$(id -u):$(id -g)" -v "$PWD:/repo" -w /repo python:3.13.16-slim-trixie \
        python scripts/make_e2e_trip_timeline.py
"""

import datetime as dt
import json
from pathlib import Path

OUT = Path("e2e/fixtures/timeline-trips-synthetic.json")
HOME = (38.8792, -99.3268)  # Hays, Kansas
KANSAS_CITY = (39.0997, -94.5786)
DENVER = (39.7392, -104.9903)
CENTRAL = -300  # CDT, minutes
MOUNTAIN = -360  # MDT


def at(day: int, hour: int, offset: int = CENTRAL) -> dt.datetime:
    return dt.datetime(2019, 6, day, hour, tzinfo=dt.timezone(dt.timedelta(minutes=offset)))


def stamp(moment: dt.datetime) -> str:
    return moment.isoformat(timespec="milliseconds")


def latlng(where: tuple[float, float]) -> str:
    return f"{where[0]:.7f}°, {where[1]:.7f}°"


def times(start: dt.datetime, end: dt.datetime) -> dict:
    return {
        "startTime": stamp(start),
        "endTime": stamp(end),
        "startTimeTimezoneUtcOffsetMinutes": int(start.utcoffset().total_seconds() // 60),
        "endTimeTimezoneUtcOffsetMinutes": int(end.utcoffset().total_seconds() // 60),
    }


def visit(start: dt.datetime, end: dt.datetime, where: tuple[float, float], place: str) -> dict:
    return {
        **times(start, end),
        "visit": {
            "hierarchyLevel": 0,
            "probability": 0.9,
            "topCandidate": {
                "placeId": f"ChIJsyntheticE2EReview{place}",
                "semanticType": "UNKNOWN",
                "probability": 0.9,
                "placeLocation": {"latLng": latlng(where)},
            },
        },
    }


def drive(start: dt.datetime, end: dt.datetime, a, b, meters: int) -> dict:
    return {
        **times(start, end),
        "activity": {
            "start": {"latLng": latlng(a)},
            "end": {"latLng": latlng(b)},
            "distanceMeters": meters,
            "probability": 0.9,
            "topCandidate": {"type": "IN_PASSENGER_VEHICLE", "probability": 0.9},
        },
    }


def home_nights(first: int, last: int) -> list[dict]:
    """At home from 18:00 on `first` to 09:00 the morning after `last`."""
    return [visit(at(d, 18), at(d + 1, 9), HOME, "Home") for d in range(first, last + 1)]


def main() -> None:
    segments = [
        *home_nights(1, 4),
        drive(at(5, 9), at(5, 13), HOME, KANSAS_CITY, 430000),
        visit(at(5, 13), at(7, 9), KANSAS_CITY, "KansasCity"),
        drive(at(7, 9), at(7, 13), KANSAS_CITY, HOME, 430000),
        visit(at(7, 13), at(8, 9), HOME, "Home"),
        *home_nights(8, 9),
        drive(at(10, 9), at(10, 13, MOUNTAIN), HOME, DENVER, 520000),
        visit(at(10, 13, MOUNTAIN), at(11, 9, MOUNTAIN), DENVER, "Denver"),
        drive(at(11, 9, MOUNTAIN), at(11, 15), DENVER, HOME, 520000),
        visit(at(11, 15), at(12, 9), HOME, "Home"),
        *home_nights(12, 14),
    ]
    data = {"SYNTHETIC": "generated test data", "semanticSegments": segments, "rawSignals": []}
    OUT.write_text(json.dumps(data) + "\n")


if __name__ == "__main__":
    main()
