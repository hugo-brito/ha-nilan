"""Set the release manifest version using the UTC build date."""

import json
import re
import subprocess
from collections.abc import Iterable
from datetime import UTC, date, datetime
from itertools import chain
from pathlib import Path

MANIFEST = Path("custom_components/nilan_modbus/manifest.json")
STABLE_VERSION = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.[0-9]+(?:\.[0-9]+)?")


def bump_manifest(manifest: Path, day: date, tags: Iterable[str]) -> str:
    """Keep major/minor and increment the highest revision for this UTC day."""
    text = manifest.read_bytes().decode("utf-8")
    data = json.loads(text)
    current = data.get("version") if isinstance(data, dict) else None
    match = STABLE_VERSION.fullmatch(current) if isinstance(current, str) else None
    if match is None:
        raise ValueError("Automatic releases require a stable numeric manifest version")

    prefix = f"{match[1]}.{match[2]}.{day:%y%j}."
    revision_pattern = re.compile(rf"v{re.escape(prefix)}([1-9][0-9]*)")
    revisions = (
        int(revision[1])
        for tag in chain(tags, (f"v{current}",))
        if (revision := revision_pattern.fullmatch(tag))
    )
    version = f"{prefix}{max(revisions, default=0) + 1}"
    if tuple(map(int, version.split("."))) <= tuple(map(int, current.split("."))):
        raise ValueError("The UTC build date would not increase the manifest version")

    updated, count = re.subn(
        rf'("version"\s*:\s*)"{re.escape(current)}"',
        lambda field: f'{field[1]}"{version}"',
        text,
    )
    if count != 1 or json.loads(updated) != {**data, "version": version}:
        raise ValueError("Could not update only the manifest version")
    manifest.write_bytes(updated.encode("utf-8"))
    return version


if __name__ == "__main__":
    tags = subprocess.check_output(["git", "tag", "--list"], text=True).splitlines()
    print(bump_manifest(MANIFEST, datetime.now(UTC).date(), tags))
