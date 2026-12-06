"""Build e2e/fixtures/timeline-homes-synthetic.json, the Timeline export `./dev e2e` imports so
home detection has something to suggest (work-order item 16). SYNTHETIC: 30 consecutive nights
in January 2020 at an invented home on a public city-centre point (Hutchinson, Kansas), one
overnight visit per night, nothing else. 30 nights exceed §10.1's 21-night run, so detection
suggests one home.

Standard library only; run with any Python 3 (in a throwaway container, nothing on the host):

    docker run --rm --user "$(id -u):$(id -g)" -v "$PWD:/repo" -w /repo python:3.13.16-slim-trixie \
        python scripts/make_e2e_home_timeline.py
"""

import datetime as dt
import json
from pathlib import Path

OUT = Path("e2e/fixtures/timeline-homes-synthetic.json")
LAT, LON = 38.0608, -97.9298
ZONE = dt.timezone(dt.timedelta(hours=-6))  # CST, no DST in January
FIRST = dt.date(2020, 1, 1)
NIGHTS = 30


def stamp(moment: dt.datetime) -> str:
    return moment.isoformat(timespec="milliseconds")


def main() -> None:
    segments = []
    for n in range(NIGHTS):
        day = FIRST + dt.timedelta(days=n)
        start = dt.datetime.combine(day, dt.time(20, 0), ZONE)
        end = start + dt.timedelta(hours=12)
        segments.append(
            {
                "startTime": stamp(start),
                "endTime": stamp(end),
                "startTimeTimezoneUtcOffsetMinutes": -360,
                "endTimeTimezoneUtcOffsetMinutes": -360,
                "visit": {
                    "hierarchyLevel": 0,
                    "probability": 0.9,
                    "topCandidate": {
                        "placeId": "ChIJsyntheticE2EHome",
                        "semanticType": "UNKNOWN",
                        "probability": 0.9,
                        "placeLocation": {"latLng": f"{LAT:.7f}°, {LON:.7f}°"},
                    },
                },
            }
        )
    data = {"SYNTHETIC": "generated test data", "semanticSegments": segments, "rawSignals": []}
    OUT.write_text(json.dumps(data) + "\n")


if __name__ == "__main__":
    main()
