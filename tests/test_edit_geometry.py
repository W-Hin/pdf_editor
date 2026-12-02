import pytest

from app.core.edit_geometry import (
    clamp_move,
    element_bounds,
    polyline_near_point,
    rect_from_points,
    guides_on_box,
    rects_intersect,
    shift_box,
    snap_candidates,
    snap_edge,
    snap_move,
    union_bounds,
)


def test_bounds_of_a_stroke_cover_its_points():
    el = {"type": "stroke", "points": [{"x": 0.2, "y": 0.5}, {"x": 0.4, "y": 0.1}]}
    assert element_bounds(el) == {"left": 0.2, "top": 0.1, "right": 0.4, "bottom": 0.5}


def test_bounds_of_a_shape_order_its_corners():
    el = {"type": "shape", "x0": 0.6, "y0": 0.7, "x1": 0.2, "y1": 0.3}
    assert element_bounds(el) == {"left": 0.2, "top": 0.3, "right": 0.6, "bottom": 0.7}


def test_bounds_of_a_highlight_convert_its_insets():
    el = {"type": "highlight", "top": 0.1, "right": 0.2, "bottom": 0.3, "left": 0.4}
    b = element_bounds(el)
    assert b["left"] == 0.4 and b["top"] == 0.1
    assert b["right"] == pytest.approx(0.8) and b["bottom"] == pytest.approx(0.7)


def test_bounds_of_boxes_and_images_use_xywh():
    b = element_bounds({"type": "new_text", "x": 0.1, "y": 0.2, "width": 0.3, "height": 0.1})
    assert b["left"] == 0.1 and b["top"] == 0.2
    assert b["right"] == pytest.approx(0.4) and b["bottom"] == pytest.approx(0.3)


def test_a_text_edit_needs_its_derived_box():
    el = {"type": "text_edit", "page": 1, "run_index": 0, "segments": []}
    assert element_bounds(el) is None
    b = element_bounds(el, {"x": 0.1, "y": 0.1, "width": 0.2, "height": 0.05})
    assert b["right"] == pytest.approx(0.3) and b["bottom"] == pytest.approx(0.15)


def test_rects_overlap_and_separate():
    a = {"left": 0, "top": 0, "right": 0.5, "bottom": 0.5}
    assert rects_intersect(a, {"left": 0.4, "top": 0.4, "right": 0.9, "bottom": 0.9})
    assert not rects_intersect(a, {"left": 0.6, "top": 0.6, "right": 0.9, "bottom": 0.9})


def test_rect_from_two_corners_in_any_order():
    assert rect_from_points((0.8, 0.2), (0.3, 0.9)) == {"left": 0.3, "top": 0.2, "right": 0.8, "bottom": 0.9}


def test_union_of_rects_and_of_nothing():
    union = union_bounds([
        {"left": 0.1, "top": 0.2, "right": 0.3, "bottom": 0.4},
        {"left": 0.5, "top": 0.1, "right": 0.6, "bottom": 0.9},
    ])
    assert union == {"left": 0.1, "top": 0.1, "right": 0.6, "bottom": 0.9}
    assert union_bounds([]) is None


def test_clamp_move_keeps_the_group_on_the_page():
    b = {"left": 0.1, "top": 0.1, "right": 0.6, "bottom": 0.7}
    dx, dy = clamp_move(b, -0.5, 0.5)
    assert dx == pytest.approx(-0.1) and dy == pytest.approx(0.3)
    dx, dy = clamp_move(b, 0.5, -0.5)
    assert dx == pytest.approx(0.4) and dy == pytest.approx(-0.1)


LINE = [{"x": 0.1, "y": 0.5}, {"x": 0.9, "y": 0.5}]


def test_polyline_hit_within_the_radius_only():
    assert polyline_near_point(LINE, (0.5, 0.51), 10, 1000, 1000)
    assert not polyline_near_point(LINE, (0.5, 0.6), 10, 1000, 1000)


def test_polyline_distance_is_measured_in_pixels():
    # 0.02 of a 2000px-tall page is 40px, but of a 200px page it is 4px.
    assert not polyline_near_point(LINE, (0.5, 0.52), 10, 1000, 2000)
    assert polyline_near_point(LINE, (0.5, 0.52), 10, 1000, 200)


def test_a_single_point_stroke_is_a_dot():
    assert polyline_near_point([{"x": 0.5, "y": 0.5}], (0.5, 0.5), 5, 100, 100)
    assert not polyline_near_point([{"x": 0.5, "y": 0.5}], (0.9, 0.9), 5, 100, 100)


# ---- snapping (mirrors web/frontend/src/editGeometry.test.js) ----

def test_snap_candidates_list_the_page_lines_then_each_other_elements_edges_and_centre():
    a = {"id": "a", "type": "new_text", "page": 1, "x": 0.25, "y": 0.125, "width": 0.5, "height": 0.25}
    b = {"id": "b", "type": "shape", "page": 1, "x0": 0.1, "y0": 0.1, "x1": 0.2, "y1": 0.2}
    assert snap_candidates([a, b], ["b"]) == {
        "x": [0, 0.5, 1, 0.25, 0.5, 0.75],
        "y": [0, 0.5, 1, 0.125, 0.25, 0.375],
    }


def test_snap_candidates_skip_elements_without_bounds_unless_the_caller_measures_them():
    te = {"id": "t", "type": "text_edit", "page": 1, "run_index": 0, "segments": []}
    assert snap_candidates([te], []) == {"x": [0, 0.5, 1], "y": [0, 0.5, 1]}

    def measure(el):
        return {"left": 0.25, "top": 0.5, "right": 0.75, "bottom": 0.75} if el["type"] == "text_edit" else None

    assert snap_candidates([te], [], measure) == {"x": [0, 0.5, 1, 0.25, 0.5, 0.75], "y": [0, 0.5, 1, 0.5, 0.625, 0.75]}


_PAGE = {"x": [0, 0.5, 1], "y": [0, 0.5, 1]}


def test_snap_move_snaps_a_left_edge_near_the_page_edge():
    box = {"left": 0.004, "top": 0.2, "right": 0.104, "bottom": 0.3}
    assert snap_move(box, _PAGE, 0.005, 0.005) == {"dx": -0.004, "dy": 0, "guides": [{"axis": "x", "pos": 0}]}


def test_snap_move_snaps_a_centre_near_the_page_centre_line():
    box = {"left": 0.398, "top": 0.2, "right": 0.598, "bottom": 0.3}
    r = snap_move(box, _PAGE, 0.005, 0.005)
    assert r["dx"] == pytest.approx(0.002, abs=1e-9)
    assert r["dy"] == 0
    assert r["guides"] == [{"axis": "x", "pos": 0.5}]


def test_snap_move_does_nothing_when_no_candidate_is_within_tolerance():
    box = {"left": 0.1, "top": 0.1, "right": 0.3, "bottom": 0.2}
    assert snap_move(box, _PAGE, 0.005, 0.005) == {"dx": 0, "dy": 0, "guides": []}


def test_snap_move_picks_the_nearest_of_two_candidates_within_tolerance():
    box = {"left": 0.2, "top": 0.7, "right": 0.3, "bottom": 0.8}
    r = snap_move(box, {"x": [0.197, 0.201], "y": []}, 0.005, 0.005)
    assert r["dx"] == pytest.approx(0.001, abs=1e-9)
    assert r["dy"] == 0
    assert r["guides"] == [{"axis": "x", "pos": 0.201}]


def test_snap_move_breaks_a_tie_towards_the_lower_candidate_and_snaps_each_axis_on_its_own_tolerance():
    box = {"left": 0.25, "top": 0.25, "right": 0.375, "bottom": 0.375}
    r = snap_move(box, {"x": [0.25 - 0.0625 / 16, 0.25 + 0.0625 / 16], "y": [0.37]}, 0.005, 0.001)
    assert r["dx"] == -0.0625 / 16
    assert r["dy"] == 0  # 0.005 from the bottom edge: inside x's tolerance, outside y's
    assert r["guides"] == [{"axis": "x", "pos": 0.25 - 0.0625 / 16}]


def test_snap_tolerance_is_inclusive():
    # Exactly-representable distances, so "equal to the tolerance" is exact.
    assert snap_edge(0.5, [0.5 + 1 / 256], 1 / 256) == (0.5 + 1 / 256, {"pos": 0.5 + 1 / 256})
    assert snap_edge(0.5, [0.5 + 1 / 128], 1 / 256) == (0.5, None)


def test_snap_edge_moves_a_value_onto_the_nearest_candidate_within_tolerance():
    assert snap_edge(0.498, [0, 0.5, 1], 0.005) == (0.5, {"pos": 0.5})


def test_snap_edge_leaves_a_value_alone_when_nothing_is_close():
    assert snap_edge(0.4, [0, 0.5, 1], 0.005) == (0.4, None)


def test_snap_edge_breaks_a_tie_towards_the_lower_candidate():
    assert snap_edge(0.5, [0.5 + 1 / 512, 0.5 - 1 / 512], 0.005) == (0.5 - 1 / 512, {"pos": 0.5 - 1 / 512})


def test_a_guide_shows_only_while_the_box_still_lies_on_it():
    box = shift_box({"left": 0.1, "top": 0.2, "right": 0.3, "bottom": 0.4}, 0.1, 0.0)
    assert box == pytest.approx({"left": 0.2, "top": 0.2, "right": 0.4, "bottom": 0.4})
    guides = [{"axis": "x", "pos": 0.3}, {"axis": "y", "pos": 0.5}]
    assert guides_on_box(guides, box) == [{"axis": "x", "pos": 0.3}]  # its centre; y 0.5 is off it
    assert guides_on_box(guides, None) == []
