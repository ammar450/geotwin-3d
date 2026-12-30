"""Interactive queries over assets and vector features, executed in PostGIS."""

import uuid
from typing import Annotated, Any, Literal

import networkx as nx
import numpy as np
from geoalchemy2 import Geography
from geoalchemy2.shape import from_shape
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import Float, and_, cast, func, literal, or_, select
from sqlalchemy.sql import ColumnElement

from ..geometry import collection, feature, from_db, parse_geometry
from ..models import Asset, AssetRelationship, AssetType, Feature
from .base import Env, Output, Params, tool

Geo = dict[str, Any]
LIMIT = 1000
Distance = Annotated[float, Field(ge=0, le=100_000)]


class Target(Params):
    """What to search: the asset inventory (default) or the features of one dataset."""

    dataset_id: uuid.UUID | None = None


def _source(env: Env, t: Target) -> tuple[Any, ColumnElement[bool], list[Any]]:
    if t.dataset_id is None:
        return Asset, and_(Asset.project_id == env.project.id, Asset.geom.is_not(None)), []
    ds, v = env.dataset(t.dataset_id, "features")
    return Feature, and_(Feature.dataset_id == ds.id, Feature.version == v.number), [v]


def _row(o: Any, **extra: Any) -> dict[str, Any]:
    base = {"id": str(o.id), "name": o.name}
    if isinstance(o, Asset):
        base |= {"code": o.code, "condition": o.condition, "criticality": o.criticality}
    return base | extra


def _result(
    rows: list[tuple[Any, dict[str, Any]]],
    versions: list[Any],
    total: int,
    overlay: list[dict] | None = None,
    **values: Any,
) -> Output:
    table = [_row(o, **x) for o, x in rows]
    feats = [
        feature(from_db(o.geom), role="hit", **r) for (o, _), r in zip(rows, table, strict=True)
    ]
    notes = [f"Showing the first {len(rows):,} of {total:,} matches."] if total > len(rows) else []
    return Output(
        {"count": total, **values},
        {"distance_m": "m"},
        collection((overlay or []) + feats),
        None,
        notes,
        datasets=versions,
        table=table,
    )


def _reference(
    env: Env, geometry: Geo | None, asset_id: uuid.UUID | None
) -> tuple[Any, uuid.UUID | None]:
    if (geometry is None) == (asset_id is None):
        raise ValueError("Give either a geometry or an asset")
    if geometry is not None:
        return from_shape(parse_geometry(geometry), 4326), None
    a = env.db.get(Asset, asset_id)
    if a is None or a.project_id != env.project.id or a.geom is None:
        raise ValueError("The asset does not exist or has no geometry")
    return a.geom, a.id


class SelectParams(Target):
    geometry: Geo
    predicate: Literal["intersects", "within", "contains", "crosses", "touches"] = "intersects"


@tool(
    "spatial_select",
    "Select by shape",
    "Assets or features that relate to a drawn shape",
    SelectParams,
    sync=True,
    metric=False,
)
def spatial_select(env: Env, p: SelectParams) -> Output:
    model, where, versions = _source(env, p)
    g = from_shape(parse_geometry(p.geometry), 4326)
    where = and_(where, getattr(func, f"ST_{p.predicate.capitalize()}")(model.geom, g))
    total = env.db.scalar(select(func.count()).select_from(model).where(where)) or 0
    rows = env.db.scalars(select(model).where(where).order_by(model.name).limit(LIMIT)).all()
    return _result([(r, {}) for r in rows], versions, total, [feature(p.geometry, role="area")])


class BoxParams(Target):
    # west, south, east, north; optionally with bottom and top heights.
    bbox: list[float] = Field(min_length=4, max_length=4)
    min_height_m: float | None = None
    max_height_m: float | None = None


@tool(
    "bbox_select",
    "Select by bounding box",
    "Assets or features whose box meets a 2D or 3D box",
    BoxParams,
    sync=True,
    metric=False,
)
def bbox_select(env: Env, p: BoxParams) -> Output:
    w, s, e, n = p.bbox
    if not (-180 <= w < e <= 180 and -90 <= s < n <= 90):
        raise ValueError("The box must be west, south, east, north in degrees")
    model, where, versions = _source(env, p)
    where = and_(where, model.geom.op("&&")(func.ST_MakeEnvelope(w, s, e, n, 4326)))
    if p.min_height_m is not None:
        where = and_(where, func.ST_ZMax(model.geom) >= p.min_height_m)
    if p.max_height_m is not None:
        where = and_(where, func.ST_ZMin(model.geom) <= p.max_height_m)
    total = env.db.scalar(select(func.count()).select_from(model).where(where)) or 0
    rows = env.db.scalars(select(model).where(where).order_by(model.name).limit(LIMIT)).all()
    return _result([(r, {}) for r in rows], versions, total)


class ProximityParams(Target):
    geometry: Geo | None = None
    asset_id: uuid.UUID | None = None
    distance_m: Distance


@tool(
    "proximity",
    "Within distance",
    "Everything within a ground distance, with the buffer outline",
    ProximityParams,
    sync=True,
    metric=False,
)
def proximity(env: Env, p: ProximityParams) -> Output:
    ref, self_id = _reference(env, p.geometry, p.asset_id)
    model, where, versions = _source(env, p)
    geog = lambda g: cast(func.ST_Force2D(g), Geography)  # noqa: E731
    ref_g = cast(func.ST_Force2D(ref), Geography)
    where = and_(where, func.ST_DWithin(geog(model.geom), ref_g, p.distance_m))
    if self_id:
        where = and_(where, model.id != self_id)
    d = func.ST_Distance(geog(model.geom), ref_g)
    total = env.db.scalar(select(func.count()).select_from(model).where(where)) or 0
    rows = env.db.execute(select(model, d).where(where).order_by(d).limit(LIMIT)).all()
    overlay = []
    if p.distance_m > 0:
        buf = env.db.scalar(
            select(func.ST_AsGeoJSON(cast(func.ST_Buffer(ref_g, p.distance_m), Geometry2D)))
        )
        import json

        overlay.append(feature(json.loads(buf), role="buffer"))
    return _result(
        [(r, {"distance_m": round(float(x), 4)}) for r, x in rows], versions, total, overlay
    )


class NearestParams(Target):
    geometry: Geo | None = None
    asset_id: uuid.UUID | None = None
    k: Annotated[int, Field(ge=1, le=100)] = 5


@tool(
    "nearest",
    "Nearest",
    "The k closest assets or features by ground distance",
    NearestParams,
    sync=True,
    metric=False,
)
def nearest(env: Env, p: NearestParams) -> Output:
    ref, self_id = _reference(env, p.geometry, p.asset_id)
    model, where, versions = _source(env, p)
    if self_id:
        where = and_(where, model.id != self_id)
    # Degrees distort distance, so the index only preselects; the ellipsoid ranks.
    near = (
        select(model.id)
        .where(where)
        .order_by(model.geom.op("<->")(ref))
        .limit(max(200, p.k * 20))
        .subquery()
    )
    d = func.ST_Distance(
        cast(func.ST_Force2D(model.geom), Geography), cast(func.ST_Force2D(ref), Geography)
    )
    rows = env.db.execute(
        select(model, d).where(model.id.in_(select(near.c.id))).order_by(d).limit(p.k)
    ).all()
    return _result([(r, {"distance_m": round(float(x), 4)}) for r, x in rows], versions, len(rows))


class AssetPair(Params):
    asset_id: uuid.UUID
    other_id: uuid.UUID
    required_m: Annotated[float, Field(ge=0, le=1e6)] | None = None


@tool(
    "asset_clearance",
    "Clearance between assets",
    "Shortest 3D distance between two assets",
    AssetPair,
    sync=True,
)
def asset_clearance(env: Env, p: AssetPair) -> Output:
    a, _ = _reference(env, None, p.asset_id)
    b, _ = _reference(env, None, p.other_id)
    if p.asset_id == p.other_id:
        raise ValueError("Choose two different assets")
    epsg = env.project.metric_epsg
    assert env.crs is not None
    ta, tb = func.ST_Transform(a, epsg), func.ST_Transform(b, epsg)
    line = func.ST_Transform(func.ST_3DShortestLine(ta, tb), 4326)
    d3, d2, geo = env.db.execute(
        select(func.ST_3DDistance(ta, tb), func.ST_Distance(ta, tb), func.ST_AsGeoJSON(line, 12))
    ).one()
    import json

    values: dict[str, Any] = {"distance_3d_m": float(d3), "distance_horizontal_m": float(d2)}
    if p.required_m is not None:
        values |= {"required_m": p.required_m, "compliant": bool(d3 >= p.required_m)}
    return Output(
        values,
        {"distance_3d_m": "m", "distance_horizontal_m": "m"},
        collection([feature(json.loads(geo), role="shortest")]),
        None,
        [
            "Uses the registered asset geometry, not the full model surface. Distances are grid metres."
        ],
    )


class Condition(BaseModel):
    model_config = ConfigDict(extra="forbid")
    field: str = Field(max_length=200)
    op: Literal["eq", "ne", "lt", "lte", "gt", "gte", "contains", "exists"]
    value: str | float | bool | None = None

    @model_validator(mode="after")
    def _check(self) -> "Condition":
        if self.op != "exists" and self.value is None:
            raise ValueError("A value is required")
        if self.op in ("lt", "lte", "gt", "gte") and not isinstance(self.value, (int, float)):
            raise ValueError("Comparisons need a numeric value")
        return self


class QueryParams(Target):
    conditions: list[Condition] = Field(min_length=1, max_length=20)
    match: Literal["all", "any"] = "all"
    within: Geo | None = None


ASSET_COLUMNS = ("code", "name", "condition", "criticality", "maintenance_status", "description")


def _condition(model: Any, c: Condition) -> ColumnElement[bool]:
    """Translate one validated condition. Field names are bound values, never SQL text."""
    if model is Asset and c.field in ASSET_COLUMNS:
        text: Any = getattr(Asset, c.field)
        exists: Any = text != ""
        kind: Any = None
    elif model is Asset and c.field == "type":
        text = select(AssetType.name).where(AssetType.id == Asset.type_id).scalar_subquery()
        exists, kind = Asset.type_id.is_not(None), None
    else:
        doc = Asset.attributes if model is Asset else Feature.props
        text, exists = doc[c.field].astext, func.jsonb_exists(doc, c.field)
        kind = func.jsonb_typeof(doc[c.field])
    if c.op == "exists":
        return exists
    if c.op == "contains":
        return text.icontains(str(c.value), autoescape=True)
    if isinstance(c.value, bool):
        hit = text == ("true" if c.value else "false")
        return hit if c.op == "eq" else func.coalesce(~hit, literal(True))
    if isinstance(c.value, (int, float)):
        if kind is None:
            raise ValueError(f"'{c.field}' is a text field")
        # CASE guarantees that text values are never cast to a number.
        from sqlalchemy import case

        num = case((kind == "number", cast(text, Float)), else_=None)
        ops = {
            "eq": num == c.value,
            "ne": num != c.value,
            "lt": num < c.value,
            "lte": num <= c.value,
            "gt": num > c.value,
            "gte": num >= c.value,
        }
        return func.coalesce(ops[c.op], literal(False))
    return text == c.value if c.op == "eq" else func.coalesce(text != c.value, literal(True))


@tool(
    "attribute_query",
    "Attribute query",
    "Filter by attributes, optionally inside a shape",
    QueryParams,
    sync=True,
    metric=False,
)
def attribute_query(env: Env, p: QueryParams) -> Output:
    model, where, versions = _source(env, p)
    if model is Asset:
        where = Asset.project_id == env.project.id  # assets without geometry are welcome here
    parts = [_condition(model, c) for c in p.conditions]
    where = and_(where, and_(*parts) if p.match == "all" else or_(*parts))
    if p.within is not None:
        g = from_shape(parse_geometry(p.within, "Polygon", "MultiPolygon"), 4326)
        where = and_(where, func.ST_Intersects(model.geom, g))
    total = env.db.scalar(select(func.count()).select_from(model).where(where)) or 0
    rows = env.db.scalars(select(model).where(where).order_by(model.name).limit(LIMIT)).all()
    return _result([(r, {}) for r in rows], versions, total)


class TraceParams(Params):
    asset_id: uuid.UUID
    kinds: list[str] = Field(default_factory=lambda: ["connected_to"], min_length=1, max_length=20)
    direction: Literal["both", "downstream", "upstream"] = "both"
    max_depth: Annotated[int, Field(ge=1, le=100)] = 20


@tool(
    "connectivity",
    "Trace network",
    "Assets connected through recorded relationships",
    TraceParams,
    sync=True,
    metric=False,
)
def connectivity(env: Env, p: TraceParams) -> Output:
    start = env.db.get(Asset, p.asset_id)
    if start is None or start.project_id != env.project.id:
        raise ValueError("The asset does not exist in this project")
    edges = env.db.execute(
        select(AssetRelationship.source_id, AssetRelationship.target_id).where(
            AssetRelationship.project_id == env.project.id, AssetRelationship.kind.in_(p.kinds)
        )
    ).all()
    g: Any = nx.DiGraph()
    g.add_node(p.asset_id)
    g.add_edges_from((a, b) for a, b in edges)
    view = {
        "both": lambda: g.to_undirected(as_view=True),
        "downstream": lambda: g,
        "upstream": lambda: g.reverse(copy=False),
    }[p.direction]()
    depth = nx.single_source_shortest_path_length(view, p.asset_id, cutoff=p.max_depth)
    if len(depth) == 1:
        raise ValueError(
            "The asset has no recorded connections of this kind. Connectivity is only traced along "
            "explicit relationships; it is never inferred from closeness."
        )
    found = env.db.scalars(select(Asset).where(Asset.id.in_(list(depth)))).all()
    found = sorted(found, key=lambda a: (depth[a.id], a.name))
    placed = {a.id: a for a in found if a.geom is not None}
    table = [_row(a, depth=depth[a.id]) for a in found]
    feats = [
        feature(from_db(a.geom), role="hit", **_row(a, depth=depth[a.id])) for a in placed.values()
    ]
    for a, b in edges:
        if a in placed and b in placed:
            ends = [_centre(placed[a].geom), _centre(placed[b].geom)]
            feats.append(feature({"type": "LineString", "coordinates": ends}, role="link"))
    return Output(
        {"connected_assets": len(depth) - 1, "max_depth_reached": max(depth.values())},
        {},
        collection(feats),
        None,
        [],
        table=table,
    )


def _centre(geom: Any) -> list[float]:
    from geoalchemy2.shape import to_shape
    from shapely import get_coordinates

    c = get_coordinates(to_shape(geom), include_z=True)
    return [float(v) for v in np.nan_to_num((c.min(0) + c.max(0)) / 2)]


from geoalchemy2 import Geometry as _G  # noqa: E402

Geometry2D = _G("GEOMETRY", 4326)
