"""GeoTwin 3D backend."""

import os

__version__ = "0.1.0"

# Other GIS software (PostGIS, QGIS, OSGeo4W) often exports these globally. The PROJ and GDAL
# bundled with our wheels then read a foreign database and lose CRS definitions without failing.
if os.environ.get("GEOTWIN_KEEP_PROJ_ENV") != "1":
    for _name in ("PROJ_LIB", "PROJ_DATA", "GDAL_DATA"):
        os.environ.pop(_name, None)
