"""GeoJSON <-> PostGIS conversion with validation."""

from typing import Any

import numpy as np
from geoalchemy2.shape import from_shape, to_shape
from shapely import force_3d, get_coordinates
from shapely.geometry import mapping, shape


def parse_geometry(data: Any, *types: str) -> Any:
    """Shapely geometry from untrusted GeoJSON in lon/lat/height."""
    try:
        g = shape(data)
        ok = not g.is_empty
    except Exception as e:
        raise ValueError("Invalid GeoJSON geometry") from e
    if not ok:
        raise ValueError("The geometry is empty")
    if types and g.geom_type not in types:
        raise ValueError(f"Expected {' or '.join(types)}, got {g.geom_type}")
    c = get_coordinates(g, include_z=True)
    if (
        not np.isfinite(c[:, :2]).all()
        or (np.abs(c[:, 0]) > 180).any()
        or (np.abs(c[:, 1]) > 90).any()
    ):
        raise ValueError("Coordinates must be longitude and latitude in degrees")
    if not g.is_valid:
        raise ValueError("The geometry is invalid (it may cross itself)")
    return force_3d(g)


def to_db(data: Any) -> Any:
    return None if data is None else from_shape(parse_geometry(data), 4326)


def from_db(value: Any) -> dict[str, Any] | None:
    if value is None:
        return None
    g = mapping(to_shape(value))
    return {"type": g["type"], "coordinates": g.get("coordinates", g.get("geometries"))}


def feature(geometry: Any, **props: Any) -> dict[str, Any]:
    return {"type": "Feature", "properties": props, "geometry": geometry}


def collection(features: list[dict[str, Any]]) -> dict[str, Any]:
    return {"type": "FeatureCollection", "features": features}
