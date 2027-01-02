"""Scratch volumes: their first (labelled) images."""

from __future__ import annotations

from pathlib import Path

import per_drive_cloudstate as cloudstate
import per_drive_reading as reading
import tape_init


def initialize_scratch(directory: Path, volumes: list[str]) -> tuple[int, int]:
    """Create missing canonical SL AWS images and never alter existing ones.
    Design 146.5: an image that is only in the cloud exists; ValueError, with
    nothing created, for a volume with a copy there and no valid ledger."""
    directory = Path(directory).resolve(strict=True)
    created = skipped = 0
    copied = cloudstate.volumes(directory) & set(volumes)
    lost = sorted(v for v in copied if reading.absent(directory / f"{v}.aws")
                  and cloudstate.unrooted_copy(directory, v) is not None)
    if lost:
        raise ValueError(cloudstate.rebuild_text(lost[0])
                         + (f' (and {len(lost) - 1} more)' if len(lost) > 1 else ''))
    for volume in volumes:
        path = directory / f"{volume}.aws"
        if not reading.absent(path) or (
                volume in copied and cloudstate.in_cloud(directory, volume) is not None):
            skipped += 1
            continue
        tape_init.write_scratch_tape(path, volume, overwrite=False)
        created += 1
    return created, skipped
