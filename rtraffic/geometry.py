"""Road shapes and stop lines for drawing a site, read straight from its SUMO network."""

from __future__ import annotations

import math
import xml.etree.ElementTree as ET
from functools import lru_cache

from .site import get_site


def _shape(text: str) -> list[tuple[float, float]]:
    return [tuple(map(float, p.split(",")[:2])) for p in text.split()]


@lru_cache(None)
def drawing(site_id: str) -> dict:
    """Coordinates are metres from the bottom-left corner of the view, with y pointing up."""
    site = get_site(site_id)
    x0, y0, x1, y1 = site.view
    local = lambda pts: [[round(x - x0, 1), round(y - y0, 1)] for x, y in pts]
    lanes, ends = [], {}
    for edge in ET.parse(site.net).getroot().iter("edge"):
        for lane in edge.iter("lane"):
            pts = _shape(lane.get("shape"))
            ends.setdefault(edge.get("id"), []).append((pts[-2], pts[-1]))
            if any(x0 - 50 <= x <= x1 + 50 and y0 - 50 <= y <= y1 + 50 for x, y in pts) or _crosses(pts, site.view):
                lanes.append({"p": local(pts), "w": float(lane.get("width", 3.2)), "i": int(edge.get("function") == "internal")})
    stops = []
    for j in site.junctions:
        for a in j.approaches:
            tips = ends[j.upstream[a][0]]
            (ax, ay), (bx, by) = tips[0]
            angle = math.atan2(by - ay, bx - ax)
            stops.append({
                "junction": j.id, "approach": a, "line": local([tips[0][1], tips[-1][1]]),
                "heading": round(angle, 3), "lanes": len(tips),
            })
    return {"width": x1 - x0, "height": y1 - y0, "lanes": lanes, "stops": stops}


def _crosses(pts, view) -> bool:
    """A long straight lane can pass through the view with no point inside it."""
    x0, y0, x1, y1 = view
    for (ax, ay), (bx, by) in zip(pts, pts[1:]):
        n = max(1, int(math.dist((ax, ay), (bx, by)) // 40))
        if any(x0 <= ax + (bx - ax) * k / n <= x1 and y0 <= ay + (by - ay) * k / n <= y1 for k in range(n + 1)):
            return True
    return False
