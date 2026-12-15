"""Check restored raw files: decrypt each, decompress, and compare the SHA-256 with the database
row (raw files are stored zstd-compressed; the checksum is of the original bytes).
A row whose encrypted file is absent is reported as MISSING and the rest are still checked; the
exit status is non-zero if anything is missing or mismatched.
Usage: python3 verify_raw.py <outbox> <identity-file>   (PG* env points at the restored DB)"""

import hashlib
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path


def decrypt(encrypted: Path, identity: str) -> bytes:
    return subprocess.run(
        f"age -d -i {identity} {encrypted} | zstd -q -d", shell=True,  # noqa: S602 - fixed args
        check=True, capture_output=True,
    ).stdout


def verify(
    rows: list[tuple[str, str]], outbox: Path, identity: str,
    decrypt_file: Callable[[Path, str], bytes] = decrypt,
) -> tuple[int, int, int]:
    """Returns (verified, missing, mismatched), printing one line per problem."""
    ok = missing = bad = 0
    for path, expected in rows:
        encrypted = outbox / "raw" / f"{path}.age"
        if not encrypted.is_file():
            print(f"MISSING {path}: no encrypted file at {encrypted}")
            missing += 1
            continue
        actual = hashlib.sha256(decrypt_file(encrypted, identity)).hexdigest()
        if actual != expected:
            print(f"MISMATCH {path}: {actual} != {expected}")
            bad += 1
        else:
            ok += 1
    return ok, missing, bad


def main() -> int:
    outbox, identity = Path(sys.argv[1]), sys.argv[2]
    out = subprocess.run(
        ["psql", "-At", "-F", "|", "-c", "SELECT storage_path, sha256 FROM history_rawfile"],
        check=True, capture_output=True, text=True,
    ).stdout
    rows = [tuple(line.split("|")) for line in out.splitlines() if line]
    ok, missing, bad = verify(rows, outbox, identity)  # type: ignore[arg-type]
    print(f"raw files verified: {ok}/{len(rows)} ({missing} missing, {bad} mismatched)")
    return 1 if missing or bad else 0


if __name__ == "__main__":
    sys.exit(main())
