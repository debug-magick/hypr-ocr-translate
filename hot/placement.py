"""Where the popup opens for a screen selection: beside the selected area."""

from math import hypot
from typing import NamedTuple

Rect = tuple[int, int, int, int]  # x, y, width, height


class _Side(NamedTuple):
    x: int  # the window's top-left corner when placed on this side
    y: int
    room: int  # space between the area and the edge of the bounds
    needed: int  # space the window takes there, gap included
    edge: tuple[float, float]  # middle of the area's edge on this side


def _clamp(value: int, low: int, high: int) -> int:
    """value kept between low and high; low wins when the window is too big for both."""
    return max(low, min(value, high))


def beside(area: Rect, size: tuple[int, int], bounds: Rect, gap: int) -> tuple[int, int]:
    """Top-left corner for a window of `size` next to `area`, inside `bounds`.

    Above the area when it fits there. Otherwise beside the edge of the area
    nearest the middle of the bounds, of the edges it fits at: below an area
    at the top of the screen, to the left of a tall one on the right side.
    Where it fits nowhere, it goes on the side with the most room, pushed
    inside the bounds, and covers part of the area. Along the edge it is
    centred on the area, as far as the bounds allow.
    """
    ax, ay, aw, ah = area
    width, height = size
    bx, by, bw, bh = bounds
    middle_x, middle_y = ax + aw / 2, ay + ah / 2
    along_x = _clamp(round(middle_x - width / 2), bx, bx + bw - width)
    along_y = _clamp(round(middle_y - height / 2), by, by + bh - height)
    above = _Side(along_x, ay - gap - height, ay - by, height + gap, (middle_x, ay))
    sides = [
        _Side(along_x, ay + ah + gap, by + bh - (ay + ah), height + gap, (middle_x, ay + ah)),
        _Side(ax - gap - width, along_y, ax - bx, width + gap, (ax, middle_y)),
        _Side(ax + aw + gap, along_y, bx + bw - (ax + aw), width + gap, (ax + aw, middle_y)),
    ]
    if above.room >= above.needed:
        return above.x, above.y
    fitting = [side for side in sides if side.room >= side.needed]
    if fitting:
        centre_x, centre_y = bx + bw / 2, by + bh / 2
        best = min(fitting, key=lambda side: hypot(side.edge[0] - centre_x,
                                                   side.edge[1] - centre_y))
        return best.x, best.y
    best = max([above, *sides], key=lambda side: side.room - side.needed)
    return _clamp(best.x, bx, bx + bw - width), _clamp(best.y, by, by + bh - height)
