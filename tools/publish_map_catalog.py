#!/usr/bin/env python3
"""Replace a signed map catalog with bounded verification and rollback."""
import argparse
import base64
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
import time

import map_catalog


NAMES = ("catalog.json", "catalog.json.sig")
RELEASE = "map-current"
READ_ATTEMPTS = 3
COMMAND_TIMEOUT = 75


def read_pair(directory, public_key):
    # These are also the Android client's read limits.
    pair = []
    for name, limit in zip(NAMES, (4_000_000, 4096)):
        with (directory / name).open("rb") as stream:
            data = stream.read(limit + 1)
        if not data or len(data) > limit:
            raise ValueError(f"Unexpected size for {name}")
        pair.append(data)
    raw, signature = pair
    base64.b64decode(signature.strip(), validate=True)
    if not map_catalog.verify_bytes(raw, signature.decode("ascii"), public_key):
        raise ValueError("Catalog signature did not verify")
    catalog = map_catalog.check(json.loads(raw))
    tiles = catalog["tiles"]
    if (not re.fullmatch(r"tiles-[0-9]{8}T[0-9]{4}Z", tiles["tag"])
            or tiles.get("asset") != "united-kingdom.pmtiles"
            or type(tiles["bytes"]) is not int or tiles["bytes"] >= 2_147_483_648):
        raise ValueError("Catalog tiles do not satisfy the Android contract")
    return tuple(pair)


def download_pair(public_key):
    with TemporaryDirectory(prefix="map-current-") as temporary:
        directory = Path(temporary)
        subprocess.run(
            ["gh", "release", "download", RELEASE, "--dir", str(directory),
             "--pattern", NAMES[0], "--pattern", NAMES[1]],
            check=True, timeout=COMMAND_TIMEOUT,
        )
        return read_pair(directory, public_key)


def upload_pair(directory):
    subprocess.run(
        ["gh", "release", "upload", RELEASE, *(str(directory / name) for name in NAMES), "--clobber"],
        check=True, timeout=COMMAND_TIMEOUT,
    )


def observe_until(observe, expected, alternative, sleep):
    latest = None
    for attempt in range(READ_ATTEMPTS):
        try:
            latest = observe()
        except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
            latest = None
        if latest == expected or (latest is not None and latest != alternative):
            return latest
        if attempt + 1 < READ_ATTEMPTS:
            sleep(3)
    return latest


def try_upload(upload, directory):
    try:
        upload(directory)
    except (OSError, subprocess.SubprocessError):
        # A command error alone cannot distinguish no write from a partial or completed write.
        print("::warning::Upload command failed; verifying what GitHub serves.")


def publish(prior_dir, candidate_dir, public_key, observe, upload, sleep=time.sleep):
    prior = read_pair(prior_dir, public_key)
    candidate = read_pair(candidate_dir, public_key)
    if observe_until(observe, prior, None, sleep) != prior:
        raise RuntimeError("Live catalog changed or did not verify before upload; nothing was written")
    try_upload(upload, candidate_dir)
    remote = observe_until(observe, candidate, prior, sleep)
    if remote == candidate:
        print("Verified the exact new signed pair on map-current.")
        return
    if remote == prior:
        raise RuntimeError("New catalog was not published; the previous signed pair is still live")
    if remote is not None:
        raise RuntimeError("A different valid signed pair is live; refusing to overwrite it")

    # One rollback only, using only the independently backed-up, already verified pair.
    print("::warning::Replacement did not verify; attempting one restore of the backed-up pair.")
    try_upload(upload, prior_dir)
    if observe_until(observe, prior, candidate, sleep) == prior:
        raise RuntimeError("New catalog failed verification; the previous signed pair was restored and verified")
    raise RuntimeError("Restore could not be verified. Use this run's previous-catalog backup for manual recovery")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--public", type=Path, required=True)
    sub = parser.add_subparsers(dest="command", required=True)
    validate = sub.add_parser("validate")
    validate.add_argument("directory", type=Path)
    publish_command = sub.add_parser("publish")
    publish_command.add_argument("prior", type=Path)
    publish_command.add_argument("candidate", type=Path)
    args = parser.parse_args()
    try:
        key = args.public.read_bytes()
        if args.command == "validate":
            read_pair(args.directory, key)
            print("Catalog pair verified.")
        else:
            publish(args.prior, args.candidate, key, lambda: download_pair(key), upload_pair)
    except (OSError, ValueError, TypeError, KeyError, RuntimeError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
