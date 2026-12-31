"""A small real place that new organizations start with, so the workspace is never empty.

The files are cut from open data by datasets/make_example.py. Nothing is downloaded at run time.
"""

import shutil
import uuid
from functools import partial
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..audit import audit
from ..importers.base import detect
from ..models import Project, User, Workspace
from ..storage import sha256_file

HERE = Path(__file__).parent
LICENSE = "dl-de/by-2-0"
CREDIT = "© GeoSN, dl-de/by-2-0, cut to 900 x 900 m"
# Buildings first: they are what people look for.
FILES = (
    ("buildings.zip", "Buildings", {"drape": True}),
    ("terrain.tif", "Terrain", {"hillshade": True}),
    ("orthophoto.tif", "Aerial photo, 19 March 2024", None),
)


def add_example(db: Session, org_id: uuid.UUID, user: User) -> Project:
    from ..routers.datasets import CompleteIn, store_file

    ws = db.scalars(
        select(Workspace).where(Workspace.org_id == org_id).order_by(Workspace.created_at)
    ).first()
    if ws is None:
        raise LookupError("The organization has no workspace")
    p = Project(
        org_id=org_id,
        workspace_id=ws.id,
        name="Example: Dresden old town",
        description="Official terrain, aerial photo and 3D buildings. Delete it whenever you like.",
        metric_epsg=25833,
        vertical_datum="DHHN2016 (NHN)",
    )
    db.add(p)
    db.flush()
    audit(db, user, "create", "project", p.id, p, name=p.name)
    for filename, name, style in FILES:
        source = HERE / filename
        store_file(
            db,
            p,
            user,
            filename,
            source.stat().st_size,
            sha256_file(source),
            detect(source, filename),
            CompleteIn(name=name, license=LICENSE, attribution=CREDIT),
            partial(shutil.copyfile, source),
            style=style,
        )
    return p
