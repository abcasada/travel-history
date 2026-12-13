"""Gunicorn's access log with the app's redaction (travel.core.logredact): the access log line
is written by gunicorn, outside Django's formatters, and a personal invite link carries its
token in the path (`/invite/inv_…`, item 37)."""

from gunicorn.glogging import Logger

from travel.core.logredact import redact

# The atoms that can carry a path: the path, the request line, the referrer.
REDACTED_ATOMS = ("U", "r", "f")


class RedactingLogger(Logger):
    def atoms(self, resp, req, environ, request_time):
        atoms = super().atoms(resp, req, environ, request_time)
        for key in REDACTED_ATOMS:
            if isinstance(atoms.get(key), str):
                atoms[key] = redact(atoms[key])
        return atoms
