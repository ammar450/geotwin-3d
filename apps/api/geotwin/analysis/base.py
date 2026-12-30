"""Analysis tool registry and the helpers that load datasets into the engineering CRS."""

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from pydantic import BaseModel, ConfigDict
from pyproj import CRS
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..geo import dem, transform
from ..geo.crs import (
    describe,
    geographic_to,
    horizontal_part,
    parse_crs,
    require_metric,
    vertical_unit,
)
from ..jobs import current_version
from ..models import Dataset, DatasetVersion, Project, Survey
from ..rendering import Placement
from ..storage import project_dir, version_dir


class Params(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _silent(p: float, m: str = "") -> None:
    """Progress sink for tools that answer at once."""


@dataclass
class Output:
    values: dict[str, Any]
    units: dict[str, str] = field(default_factory=dict)
    overlay: dict[str, Any] | None = None  # GeoJSON, lon/lat/h
    series: dict[str, Any] | None = None
    warnings: list[str] = field(default_factory=list)
    artifacts: dict[str, Any] = field(default_factory=dict)
    datasets: list[DatasetVersion] = field(default_factory=list)
    table: list[dict[str, Any]] | None = None


@dataclass
class Env:
    db: Session
    project: Project
    result_id: uuid.UUID
    progress: Callable[[float, str], None] = _silent

    @property
    def crs(self) -> CRS:
        return require_metric(self.project.metric_epsg)

    @property
    def out(self) -> Path:
        p = project_dir(self.project.id) / "results" / str(self.result_id)
        p.mkdir(parents=True, exist_ok=True)
        return p

    def part(self, a: float, b: float) -> Callable[..., None]:
        return lambda p, m="": self.progress(a + (b - a) * p, m)

    def dataset(self, dataset_id: uuid.UUID, capability: str) -> tuple[Dataset, DatasetVersion]:
        ds = self.db.scalar(
            select(Dataset).where(Dataset.id == dataset_id, Dataset.project_id == self.project.id)
        )
        if ds is None:
            raise ValueError("The dataset does not exist in this project")
        if ds.status != "ready":
            raise ValueError(f"Dataset '{ds.name}' is not ready (status: {ds.status})")
        if capability not in ds.capabilities:
            raise ValueError(f"Dataset '{ds.name}' ({ds.format}) does not support this analysis")
        return ds, current_version(self.db, ds)

    def norm(self, ds: Dataset, v: DatasetVersion) -> Path:
        return version_dir(ds.project_id, ds.id, v.number) / "normalized"

    def to_metric(self, coords: Any) -> np.ndarray:
        a = np.array([[*c, 0.0][:3] for c in coords], dtype=np.float64)
        return geographic_to(self.crs, a)

    def to_llh(self, xyz: np.ndarray) -> np.ndarray:
        return Placement(self.crs.to_wkt(), None, 0.0)(xyz)

    def points(
        self,
        ds: Dataset,
        v: DatasetVersion,
        bbox: np.ndarray | None = None,
        classes: list[int] | None = None,
    ) -> np.ndarray:
        """Points in the engineering CRS, heights in metres including the height correction."""
        n = int(v.meta["points"])
        src = np.load(self.norm(ds, v) / "xyz.npy", mmap_mode="r")[:n]
        cls_path = self.norm(ds, v) / "cls.npy"
        cls = np.load(cls_path, mmap_mode="r")[:n] if classes and cls_path.exists() else None
        if classes and cls is None:
            raise ValueError(f"Dataset '{ds.name}' has no classification to filter by")
        assert v.crs_wkt
        own = parse_crs(v.crs_wkt)
        same = horizontal_part(own).equals(self.crs, ignore_axis_order=True)
        place = Placement(v.crs_wkt, v.transform, v.vertical_offset_m)
        out = []
        for i in range(0, n, 1_000_000):
            p = np.asarray(src[i : i + 1_000_000])
            if cls is not None:
                p = p[np.isin(cls[i : i + 1_000_000], classes or [])]
            if not len(p):
                continue
            if same:
                p = p if v.transform is None else transform.apply(v.transform, p)
                p = p * [1, 1, vertical_unit(own)] + [0, 0, v.vertical_offset_m]
            else:
                p = geographic_to(self.crs, place(p))
            if bbox is not None:
                p = p[((p[:, :2] >= bbox[0]) & (p[:, :2] <= bbox[1])).all(1)]
            out.append(p)
        pts = np.vstack(out) if out else np.empty((0, 3))
        if not len(pts):
            raise ValueError(f"Dataset '{ds.name}' has no points in the selected area or classes")
        return pts

    def grid(self, ds: Dataset, v: DatasetVersion) -> dem.Grid:
        assert v.crs_wkt
        g = dem.load(self.norm(ds, v) / "raster.tif", self.crs, v.crs_wkt)
        g.z = g.z * vertical_unit(parse_crs(v.crs_wkt)) + v.vertical_offset_m
        return g

    def survey_accuracy(self, ds: Dataset) -> float | None:
        s = self.db.get(Survey, ds.survey_id) if ds.survey_id else None
        return s.accuracy_m if s else None

    def height_warnings(self, *versions: DatasetVersion) -> list[str]:
        out = []
        datums = {v.vertical_datum for v in versions}
        if len(versions) > 1 and len(datums) > 1:
            out.append(f"The inputs use different vertical datums: {', '.join(sorted(datums))}.")
        if len(versions) > 1 and "unknown" in datums:
            out.append(
                "A vertical datum is unknown, so height differences may include a datum shift."
            )
        return out


@dataclass(frozen=True)
class Tool:
    key: str
    label: str
    description: str
    params: type[Params]
    run: Callable[[Env, Any], Output]
    sync: bool
    needs_metric_crs: bool
    capability: str | None


TOOLS: dict[str, Tool] = {}


def tool(
    key: str,
    label: str,
    description: str,
    params: type[Params],
    sync: bool = False,
    metric: bool = True,
    capability: str | None = None,
) -> Callable[[Callable[[Env, Any], Output]], Callable[[Env, Any], Output]]:
    def deco(fn: Callable[[Env, Any], Output]) -> Callable[[Env, Any], Output]:
        TOOLS[key] = Tool(key, label, description, params, fn, sync, metric, capability)
        return fn

    return deco


def provenance(
    env: Env, tool_key: str, params: dict[str, Any], versions: list[DatasetVersion]
) -> dict:
    from .. import __version__

    return {
        "tool": tool_key,
        "software": f"geotwin {__version__}",
        "engineering_crs": describe(env.crs.to_wkt()) if env.project.metric_epsg else None,
        "parameters": params,
        "inputs": [
            {
                "dataset_id": str(v.dataset_id),
                "version": v.number,
                "sha256": v.sha256,
                "crs": describe(v.crs_wkt),
                "crs_origin": v.crs_origin,
                "vertical_datum": v.vertical_datum,
                "vertical_offset_m": v.vertical_offset_m,
                "transform": v.transform,
            }
            for v in versions
        ],
    }
