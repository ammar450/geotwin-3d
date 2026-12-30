"""CRS tests against published control values and closed-form checks."""

import numpy as np
import pytest

from geotwin.geo import crs as C
from geotwin.geo import measure, transform


def test_epsg_guidance_note_british_national_grid_projection():
    # EPSG Guidance Note 7-2, Transverse Mercator worked example (Airy 1830, OSGB36):
    # 50°30'00"N, 00°30'00"E -> E 577274.99, N 69740.50
    from pyproj import Transformer

    t = Transformer.from_crs("EPSG:4277", "EPSG:27700", always_xy=True)
    e, n = t.transform(0.5, 50.5)
    assert e == pytest.approx(577274.99, abs=0.01)
    assert n == pytest.approx(69740.50, abs=0.01)


def test_epsg_guidance_note_geocentric_conversion():
    # EPSG Guidance Note 7-2, geographic/geocentric example on WGS 84.
    lat, lon = 53 + 48 / 60 + 33.820 / 3600, 2 + 7 / 60 + 46.380 / 3600
    xyz = C.geographic_to_ecef(np.array([[lon, lat, 73.0]]))[0]
    assert xyz == pytest.approx([3771793.968, 140253.342, 5124304.349], abs=0.002)


def test_round_trip_is_sub_millimetre():
    utm = C.parse_crs("25833")
    src = np.array([[411000.0, 5655000.0, 113.0], [412345.678, 5656789.012, 250.5]])
    llh = C.ToGeographic(utm)(src)
    assert C.geographic_to(utm, llh) == pytest.approx(src, abs=1e-3)
    assert C.ecef_to_geographic(C.geographic_to_ecef(llh)) == pytest.approx(llh, abs=1e-8)


def test_vertical_units_and_offset_are_applied():
    ft = C.parse_crs("2263+6360")  # NY Long Island ftUS + NAVD88 height (ftUS)
    llh = C.ToGeographic(ft, vertical_offset_m=-32.0)(np.array([[987000.0, 211000.0, 100.0]]))[0]
    assert llh[2] == pytest.approx(100 * 1200 / 3937 - 32.0, abs=1e-6)
    assert -74.1 < llh[0] < -73.9 and 40.6 < llh[1] < 40.9


def test_unknown_and_unsuitable_crs_are_refused():
    with pytest.raises(ValueError):
        C.parse_crs("EPSG:999999")
    with pytest.raises(C.UnknownCRS):
        C.require_metric(None)
    with pytest.raises(ValueError, match="projected"):
        C.require_metric(4326)
    with pytest.raises(ValueError, match="metres"):
        C.require_metric(2263)
    assert not C.is_real(None)


def test_coordinates_outside_crs_domain_are_refused():
    with pytest.raises(ValueError):
        C.ToGeographic(C.parse_crs("25833"))(np.array([[1e12, 1e12, 0.0]]))


def test_linearised_model_placement_error_is_reported():
    to = C.ToGeographic(C.parse_crs("25833"))
    f = lambda p: C.geographic_to_ecef(to(p))  # noqa: E731
    anchor = np.array([411000.0, 5655000.0, 113.0])
    small = anchor + np.array([[-50, -50, 0], [50, 50, 30.0]])
    large = anchor + np.array([[-20000, -20000, 0], [20000, 20000, 30.0]])
    m, err_small = C.linearise(f, anchor, small)
    _, err_large = C.linearise(f, anchor, large)
    assert err_small < 0.002
    assert err_large > 10
    # UTM grid metres become ellipsoid metres divided by the scale factor.
    assert np.cbrt(np.linalg.det(m[:3, :3])) == pytest.approx(1 / 0.9997, abs=2e-4)


def test_distance_values_agree_with_independent_definitions():
    utm = C.parse_crs("25833")
    # One degree along the equator on WGS 84 is 111319.491 m.
    eq = measure.distance([[0, 0, 0], [1, 0, 0]], None)
    assert eq["length_ground_m"] == pytest.approx(111319.491, abs=0.001)
    # A purely vertical segment.
    v = measure.distance([[13.7, 51.05, 100], [13.7, 51.05, 142.5]], utm)
    assert v["length_3d_m"] == pytest.approx(42.5, abs=1e-6)
    assert v["length_ground_m"] == pytest.approx(0, abs=1e-6)
    # 100 m of UTM grid near the central meridian is ~100.03 m on the ground.
    llh = C.ToGeographic(utm)(np.array([[411000.0, 5655000.0, 0], [411100.0, 5655000.0, 0]]))
    d = measure.distance(llh.tolist(), utm)
    assert d["length_grid_m"] == pytest.approx(100.0, abs=1e-4)
    assert d["length_ground_m"] == pytest.approx(100 / d["grid_scale_factor"], abs=1e-3)


def test_area_of_flat_and_inclined_rectangles():
    utm = C.parse_crs("25833")
    sq = np.array([[0, 0, 0], [30, 0, 0], [30, 40, 0], [0, 40, 0.0]]) + [411000, 5655000, 100]
    a = measure.area(C.ToGeographic(utm)(sq).tolist(), utm)
    assert a["area_grid_m2"] == pytest.approx(1200, abs=1e-3)
    k = a["grid_scale_factor"]
    assert a["area_ground_m2"] == pytest.approx(1200 / k**2, abs=0.01)
    # Tilt the plane by 45 degrees in ENU: surface area grows by sqrt(2).
    m = C.enu_frame(13.7, 51.05, 100)
    local = np.array([[0, 0, 0], [30, 0, 30], [30, 40, 30], [0, 40, 0.0]])
    llh = C.ecef_to_geographic(transform.apply(m, local))
    assert measure.area(llh.tolist(), None)["area_surface_m2"] == pytest.approx(
        1200 * np.sqrt(2), rel=1e-6
    )


def test_self_crossing_outline_is_refused():
    utm = C.parse_crs("25833")
    bow = np.array([[0, 0, 0], [10, 10, 0], [10, 0, 0], [0, 10, 0.0]]) + [411000, 5655000, 0]
    with pytest.raises(ValueError, match="crosses itself"):
        measure.area(C.ToGeographic(utm)(bow).tolist(), utm)


def test_control_points_recover_known_similarity():
    rng = np.random.default_rng(1)
    src = rng.uniform(-20, 20, (8, 3))
    true = transform.compose([411000, 5655000, 120], [2, -3, 37], 1.25, [0, 0, 0])
    out = transform.solve_control_points(src, transform.apply(true, src))
    assert np.array(out["matrix"]) == pytest.approx(true, abs=1e-6)
    assert out["scale"] == pytest.approx(1.25, abs=1e-9)
    assert out["rmse_m"] < 1e-6
    noisy = transform.apply(true, src)
    noisy[3] += [0.5, 0, 0]
    bad = transform.solve_control_points(src, noisy)
    assert bad["leave_one_out_m"][3] == max(bad["leave_one_out_m"])
    assert bad["leave_one_out_m"][3] > bad["residuals_m"][3]


def test_degenerate_control_points_and_matrices_are_refused():
    line = np.array([[0, 0, 0], [1, 1, 1], [2, 2, 2.0]])
    with pytest.raises(ValueError, match="collinear"):
        transform.solve_control_points(line, line)
    with pytest.raises(ValueError, match="three"):
        transform.solve_control_points(line[:2], line[:2])
    with pytest.raises(ValueError, match="mirrors"):
        transform.validate(np.diag([1, 1, -1, 1]))
    with pytest.raises(ValueError):
        transform.validate([[1, 2], [3, 4]])


def test_rotation_about_pivot_keeps_pivot():
    m = transform.compose([0, 0, 0], [0, 0, 90], 1, [10, 5, 0])
    assert transform.apply(m, np.array([[10, 5, 0], [11, 5, 0.0]])) == pytest.approx(
        np.array([[10, 5, 0], [10, 6, 0.0]])
    )
