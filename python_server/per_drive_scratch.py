"""Scratch volumes: their VOLSER series and their first (labelled) images."""

from __future__ import annotations

from pathlib import Path
import re

import per_drive_cloudstate as cloudstate
import per_drive_reading as reading
import tape_init


BASE36 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def _base36_value(text: str) -> int:
    value = 0
    for character in text:
        value = value * 36 + BASE36.index(character)
    return value


def _base36_suffix(value: int, width: int) -> str:
    result = []
    for _ in range(width):
        value, digit = divmod(value, 36)
        result.append(BASE36[digit])
    if value:
        raise ValueError("base-36 suffix does not fit the VOLSER width")
    return "".join(reversed(result))


def generate_scratch_volumes(prefix: str, amount_or_last: str) -> list[str]:
    """Generate six-character VOLSERs without ambiguous radix switching.

    A decimal second operand is a count and retains the legacy behaviour:
    ``ET0K 100`` produces ET0K00..ET0K99.  An operand containing letters is
    an inclusive base-36 final suffix: ``ET0K ZZ`` produces ET0K00..ET0KZZ.
    """
    if not isinstance(prefix, str) or not re.fullmatch(r"[A-Z0-9]{1,5}", prefix):
        raise ValueError("scratch prefix must be 1..5 uppercase alphanumeric characters")
    if not isinstance(amount_or_last, str) or not amount_or_last:
        raise ValueError("scratch count or final suffix is required")

    width = 6 - len(prefix)
    if amount_or_last.isdecimal():
        count = int(amount_or_last, 10)
        decimal_limit = 10 ** width
        if not 1 <= count <= decimal_limit:
            largest = "Z" * width
            raise ValueError(
                f"decimal count must be 1..{decimal_limit}; use {largest} "
                "as the final suffix for the complete base-36 space"
            )
        return [f"{prefix}{number:0{width}d}" for number in range(count)]

    last = amount_or_last.upper()
    if len(last) != width or not re.fullmatch(r"[A-Z0-9]+", last):
        raise ValueError(f"base-36 final suffix must contain exactly {width} characters")
    last_value = _base36_value(last)
    return [f"{prefix}{_base36_suffix(value, width)}" for value in range(last_value + 1)]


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
