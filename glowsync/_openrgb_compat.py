"""Runtime compatibility shim for newer OpenRGB SDK servers.

OpenRGB 1.0rc3+ (SDK protocol >= 5) serializes a matrix map block for
*every* zone, not just ``MATRIX`` zones, and defines additional zone
types.  The pinned ``openrgb-python`` client predates that change and
only consumes the matrix block when ``zone_type == MATRIX``, which
desyncs parsing and raises ``ValueError: 256 is not a valid ZoneType``
(or similar) before any device can be written.

Importing this module monkeypatches ``openrgb.utils`` so the app works
with both old and new servers without editing the installed package.
"""

from __future__ import annotations

from enum import IntEnum
from typing import Any, Iterator

import openrgb.utils as _utils

# Set to False once upstream openrgb-python supports the new SDK server
# (matrix map on every zone / additional zone types) to skip patching.
OPENRGB_COMPAT_ENABLED = False


class _ZoneType(IntEnum):
    """Zone type values used by current OpenRGB servers, including the
    types added in 1.0rc3+ (loop/segmented layouts).

    ``_missing_`` makes any unforeseen value parse instead of raising, so
    a future server cannot crash the GlowSync loop with a new type.
    """

    SINGLE = 0
    LINEAR = 1
    MATRIX = 2
    LINEAR_LOOP = 3
    MATRIX_LOOP_X = 4
    MATRIX_LOOP_Y = 5
    SEGMENTED = 6

    @classmethod
    def _missing_(cls, value: object) -> "_ZoneType":
        if isinstance(value, int):
            member = int.__new__(cls, value)
            member._name_ = f"UNKNOWN_{value}"
            member._value_ = value
            return member
        return int.__new__(cls, -1)  # pragma: no cover - only reached on bad input


def _zone_unpack(cls: Any, data: Iterator[int], version: int, *args: Any) -> _utils.ZoneData:
    """Parse a zone, consuming the matrix block whenever it is present.

    New OpenRGB servers write ``matrix_zone_size`` (unsigned short)
    followed, when non-zero, by ``height`` (I), ``width`` (I) and
    ``height * width`` LED map entries. Older servers only did this for
    MATRIX zones, but the size field is zero either way when no map
    exists, so branching on ``matrix_zone_size > 0`` handles both.
    """
    name = _utils.parse_string(data)
    zone_type = _ZoneType(_utils.parse_var("i", data))
    leds_min = _utils.parse_var("I", data)
    leds_max = _utils.parse_var("I", data)
    num_leds = _utils.parse_var("I", data)
    matrix_zone_size = _utils.parse_var("H", data)

    height: int | None = None
    width: int | None = None
    matrix: Any = None

    if matrix_zone_size > 0:
        h = _utils.parse_var("I", data)
        w = _utils.parse_var("I", data)
        height, width = h, w
        rows: list[list[Any]] = [[] for _ in range(h)]
        for _y in range(h):
            for _ in range(w):
                rows[_y].append(_utils.parse_var("I", data))
        for idx, row in enumerate(rows):
            rows[idx] = [x if x != 0xFFFFFFFF else None for x in row]
        matrix = rows
    else:
        height, width, matrix = None, None, None

    if version >= 4:
        segments = _utils.parse_list(_utils.SegmentData, data, version)
    else:
        segments = None

    return cls(
        name,
        zone_type,
        leds_min,
        leds_max,
        num_leds,
        height,
        width,
        matrix,
        segments,
    )


def apply() -> None:
    """Patch ``openrgb.utils`` in place. Idempotent."""
    if getattr(_utils, "_glowsync_compat_applied", False):
        return

    _utils.ZoneType = _ZoneType
    _utils.ZoneData.unpack = classmethod(_zone_unpack)  # type: ignore[attr-defined]
    _utils.SegmentData.unpack = classmethod(_segment_unpack)  # type: ignore[attr-defined]

    setattr(_utils, "_glowsync_compat_applied", True)


def _segment_unpack(cls: Any, data: Iterator[int], version: int, *args: Any) -> _utils.SegmentData:
    """Parse a segment with the widened zone type set."""
    name = _utils.parse_string(data)
    segment_type = _ZoneType(_utils.parse_var("i", data))
    start_idx = _utils.parse_var("I", data)
    leds_count = _utils.parse_var("I", data)
    return cls(name, segment_type, start_idx, leds_count)
