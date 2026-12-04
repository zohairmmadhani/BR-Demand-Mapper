"""
geo.py — dependency-free map maths (no heavy GIS library).

Reused in spirit from the Toronto tool. The BioRender map plots institutions
as points rather than neighbourhood polygons, so the workhorses here are
haversine distance and bounding-box / centroid helpers (used to frame the
map and to cluster nearby pins if desired). The polygon helpers are kept for
parity and future reuse.
"""

from __future__ import annotations
import math
from typing import Iterable, Sequence, Tuple

Point = Tuple[float, float]  # (lat, lng)


def haversine_km(a: Point, b: Point) -> float:
    """Great-circle distance between two (lat, lng) points, in kilometres."""
    lat1, lon1 = a
    lat2, lon2 = b
    r = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lon2 - lon1)
    h = (math.sin(dphi / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(dlmb / 2) ** 2)
    return 2 * r * math.asin(min(1.0, math.sqrt(h)))


def centroid(points: Sequence[Point]) -> Point:
    """Simple average centre of a set of (lat, lng) points."""
    if not points:
        return (0.0, 0.0)
    lat = sum(p[0] for p in points) / len(points)
    lng = sum(p[1] for p in points) / len(points)
    return (lat, lng)


def bounds(points: Iterable[Point]) -> Tuple[Point, Point]:
    """Bounding box as ((min_lat, min_lng), (max_lat, max_lng))."""
    pts = list(points)
    if not pts:
        return ((0.0, 0.0), (0.0, 0.0))
    lats = [p[0] for p in pts]
    lngs = [p[1] for p in pts]
    return ((min(lats), min(lngs)), (max(lats), max(lngs)))


def point_in_polygon(pt: Point, polygon: Sequence[Point]) -> bool:
    """Ray-casting point-in-polygon test. polygon is a ring of (lat, lng)."""
    x, y = pt[1], pt[0]  # (lng, lat) -> (x, y)
    inside = False
    n = len(polygon)
    j = n - 1
    for i in range(n):
        xi, yi = polygon[i][1], polygon[i][0]
        xj, yj = polygon[j][1], polygon[j][0]
        if ((yi > y) != (yj > y)) and \
           (x < (xj - xi) * (y - yi) / ((yj - yi) or 1e-15) + xi):
            inside = not inside
        j = i
    return inside
