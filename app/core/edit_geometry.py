"""Pure geometry helpers for the Edit PDF canvas, in page fractions (0-1).

A port of web/frontend/src/editGeometry.js: keep the two in step.
Rects are dicts with "left", "top", "right", "bottom".
"""
import math


def element_bounds(el: dict, text_edit_box: dict | None = None) -> dict | None:
    """Bounding box of any element. A text_edit stores no size of its own, so the
    caller passes the box derived from its run ({"x","y","width","height"}); with
    none, a text_edit has no bounds."""
    if el["type"] == "text_edit":
        if text_edit_box is None:
            return None
        return {
            "left": text_edit_box["x"],
            "top": text_edit_box["y"],
            "right": text_edit_box["x"] + text_edit_box["width"],
            "bottom": text_edit_box["y"] + text_edit_box["height"],
        }
    if "points" in el:
        xs = [p["x"] for p in el["points"]]
        ys = [p["y"] for p in el["points"]]
        return {"left": min(xs), "top": min(ys), "right": max(xs), "bottom": max(ys)}
    if "x0" in el:
        return {
            "left": min(el["x0"], el["x1"]),
            "top": min(el["y0"], el["y1"]),
            "right": max(el["x0"], el["x1"]),
            "bottom": max(el["y0"], el["y1"]),
        }
    if "left" in el:
        return {"left": el["left"], "top": el["top"], "right": 1 - el["right"], "bottom": 1 - el["bottom"]}
    return {"left": el["x"], "top": el["y"], "right": el["x"] + el["width"], "bottom": el["y"] + el["height"]}


def rects_intersect(a: dict, b: dict) -> bool:
    return a["left"] <= b["right"] and a["right"] >= b["left"] and a["top"] <= b["bottom"] and a["bottom"] >= b["top"]


def rect_from_points(p: tuple[float, float], q: tuple[float, float]) -> dict:
    return {"left": min(p[0], q[0]), "top": min(p[1], q[1]), "right": max(p[0], q[0]), "bottom": max(p[1], q[1])}


def union_bounds(rects: list[dict]) -> dict | None:
    if not rects:
        return None
    return {
        "left": min(r["left"] for r in rects),
        "top": min(r["top"] for r in rects),
        "right": max(r["right"] for r in rects),
        "bottom": max(r["bottom"] for r in rects),
    }


def clamp_move(bounds: dict, dx: float, dy: float) -> tuple[float, float]:
    """Limit a move of (dx, dy) so `bounds` stays on the page."""
    return (
        min(max(dx, -bounds["left"]), 1 - bounds["right"]),
        min(max(dy, -bounds["top"]), 1 - bounds["bottom"]),
    )


def _distance_to_segment(p: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> float:
    abx, aby = b[0] - a[0], b[1] - a[1]
    length_squared = abx * abx + aby * aby
    t = 0.0 if length_squared == 0 else ((p[0] - a[0]) * abx + (p[1] - a[1]) * aby) / length_squared
    t = min(max(t, 0.0), 1.0)
    return math.hypot(p[0] - (a[0] + t * abx), p[1] - (a[1] + t * aby))


def polyline_near_point(points: list[dict], point: tuple[float, float], radius_px: float, page_w_px: float, page_h_px: float) -> bool:
    """True when `point` is within `radius_px` of the polyline. Distances are in
    pixels (fractions scaled by the page's on-screen size) so the eraser feels the
    same on a wide and a tall page."""
    target = (point[0] * page_w_px, point[1] * page_h_px)
    scaled = [(p["x"] * page_w_px, p["y"] * page_h_px) for p in points]
    if len(scaled) == 1:
        return math.hypot(target[0] - scaled[0][0], target[1] - scaled[0][1]) <= radius_px
    return any(_distance_to_segment(target, scaled[i], scaled[i + 1]) <= radius_px for i in range(len(scaled) - 1))


# ---- Snapping ----------------------------------------------------------------
# While a box is dragged with the mouse, its edges and centre lines snap to the
# page's edges and centre lines and to the other elements' edges and centres on
# the same page. Callers pass tolerances in page fractions per axis (a fixed
# number of screen pixels divided by the page's on-screen size along that axis).


def snap_candidates(page_elements: list[dict], exclude_ids, bounds_of=None) -> dict:
    """Snap lines for a drag: page 0, 0.5 and 1 on both axes, then each
    element's left/centre/right and top/middle/bottom, skipping `exclude_ids`
    (the elements being dragged). `bounds_of` measures an element (default:
    element_bounds); a text_edit needs one that derives its box from its run,
    and an element it can't measure is skipped."""
    measure = bounds_of or element_bounds
    x = [0, 0.5, 1]
    y = [0, 0.5, 1]
    for el in page_elements:
        if el["id"] in exclude_ids:
            continue
        b = measure(el)
        if b is None:
            continue
        x += [b["left"], (b["left"] + b["right"]) / 2, b["right"]]
        y += [b["top"], (b["top"] + b["bottom"]) / 2, b["bottom"]]
    return {"x": x, "y": y}


def _nearest_snap(edges: list[float], candidates: list[float], tol: float) -> dict | None:
    """The candidate nearest to any of `edges` within `tol` (inclusive), as
    {"pos", "delta": pos - edge}, or None. Ties go to the lower candidate,
    then to the earlier edge."""
    best = None
    for edge in edges:
        for pos in candidates:
            distance = abs(pos - edge)
            if distance > tol:
                continue
            if best is None or distance < best["distance"] or (distance == best["distance"] and pos < best["pos"]):
                best = {"distance": distance, "pos": pos, "delta": pos - edge}
    return best


def snap_move(box: dict, candidates: dict, tol_x: float, tol_y: float) -> dict:
    """The extra move that snaps `box`, per axis: the smallest
    |candidate - edge| over the box's three lines on that axis. Returns
    {"dx", "dy", "guides": [{"axis": "x" | "y", "pos"}]}, one guide per snapped axis."""
    sx = _nearest_snap([box["left"], (box["left"] + box["right"]) / 2, box["right"]], candidates["x"], tol_x)
    sy = _nearest_snap([box["top"], (box["top"] + box["bottom"]) / 2, box["bottom"]], candidates["y"], tol_y)
    guides = []
    if sx is not None:
        guides.append({"axis": "x", "pos": sx["pos"]})
    if sy is not None:
        guides.append({"axis": "y", "pos": sy["pos"]})
    return {"dx": sx["delta"] if sx else 0, "dy": sy["delta"] if sy else 0, "guides": guides}


def snap_edge(value: float, candidates: list[float], tol: float) -> tuple[float, dict | None]:
    """Snaps one moving edge (a resize) to the nearest candidate within `tol`:
    (new value, {"pos"} guide) or (value, None)."""
    s = _nearest_snap([value], candidates, tol)
    return (s["pos"], {"pos": s["pos"]}) if s is not None else (value, None)


def shift_box(b: dict, dx: float, dy: float) -> dict:
    return {"left": b["left"] + dx, "top": b["top"] + dy, "right": b["right"] + dx, "bottom": b["bottom"] + dy}


def guides_on_box(guides: list[dict], box: dict | None) -> list[dict]:
    """The guides the dragged `box` still lies on (a page-edge clamp or a
    minimum size can pull an edge off the line it snapped to)."""
    if box is None:
        return []

    def lines(axis):
        if axis == "x":
            return (box["left"], (box["left"] + box["right"]) / 2, box["right"])
        return (box["top"], (box["top"] + box["bottom"]) / 2, box["bottom"])

    return [g for g in guides if any(abs(v - g["pos"]) < 1e-9 for v in lines(g["axis"]))]
