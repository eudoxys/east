"""Infrastructure catalogs and county boundaries

Reads the power line and power plant catalogs of the Eudoxys data archive
(`infrastructure/` of https://eudoxys-archive.s3.us-west-2.amazonaws.com)
through `cache.Cache`, and places points in counties.

Examples
--------

    from east.catalog import read_csv
    print(len(read_csv("powerlines")))

outputs

    94216

Caveats
-------

  - `substations.csv` of the archive covers California only and is not used.

  - County polygons (`east/data/counties-10m.json`) are simplified, so a point
    near a county line can fall in the neighboring county.
"""

import json
import os
import zipfile

import numpy as np
import pandas as pd
import shapely

from cache import Cache

R_KM = 6371.0
"""Earth radius (km)"""

COUNTIES = os.path.join(os.path.dirname(__file__), "data", "counties-10m.json")
"""County polygons (us-atlas 3.0.0, Census 2017 cartographic boundaries)"""


def catalog_file(name):
    """Path of a catalog archive file, downloaded to the cache if needed"""
    cache = Cache([name], package="infrastructure", version=0)
    if not cache.download():
        raise FileNotFoundError(f"{name} is not in the cache and could not be downloaded from the Eudoxys data archive")
    return cache.pathname


def read_csv(name):
    """Catalog table, e.g., `"powerplants"`"""
    with zipfile.ZipFile(catalog_file(f"{name}.csv.zip")) as z:
        with z.open(f"{name}.csv") as fh:
            return pd.read_csv(fh, low_memory=False)


def km_between(x1, y1, x2, y2):
    """Equirectangular distance (km), adequate below a few hundred km"""
    c = np.cos(np.radians((np.asarray(y1)+np.asarray(y2))/2))
    return R_KM*np.radians(np.hypot((np.asarray(x2)-x1)*c, np.asarray(y2)-y1))


def read_lines():
    """Line catalog with end coordinates (x1,y1,x2,y2) and route length km"""
    with zipfile.ZipFile(catalog_file("powerlines.geojson.zip")) as z:
        geo = json.load(z.open("powerlines.geojson"))
    rows = []
    for f in geo["features"]:
        parts = [np.array(q)[:, :2] for q in f["geometry"]["coordinates"]]
        km = sum(km_between(q[:-1, 0], q[:-1, 1], q[1:, 0], q[1:, 1]).sum() for q in parts)
        e = np.array([p for q in parts for p in (q[0], q[-1])])
        i, j = 0, 1
        if len(parts) > 1:  # multipart: the two part ends farthest apart
            d = ((e[:, None]-e[None])**2).sum(-1)
            i, j = np.unravel_index(d.argmax(), d.shape)
        rows.append((f["properties"]["OBJECTID"], *e[i], *e[j], km))
    ends = pd.DataFrame(rows, columns=["OBJECTID", "x1", "y1", "x2", "y2", "km"])
    return read_csv("powerlines").merge(ends, on="OBJECTID", validate="1:1")


def county_polygons(path=COUNTIES):
    """County FIPS array and polygons from the us-atlas TopoJSON"""
    with open(path, encoding="utf-8") as fh:
        topo = json.load(fh)
    s, t = np.array(topo["transform"]["scale"]), np.array(topo["transform"]["translate"])
    arcs = [np.cumsum(np.array(a), axis=0)*s+t for a in topo["arcs"]]

    def ring(ix):
        out = []
        for k in ix:
            a = arcs[k] if k >= 0 else arcs[~k][::-1]
            out.append(a if not out else a[1:])
        return np.concatenate(out)
    fips, geoms = [], []
    for g in topo["objects"]["counties"]["geometries"]:
        polys = g["arcs"] if g["type"] == "MultiPolygon" else [g["arcs"]]
        polys = [(ring(p[0]), [ring(h) for h in p[1:]]) for p in polys]
        # simplification leaves some islets with fewer than 4 points; drop them
        polys = [shapely.Polygon(o, [h for h in hs if len(h) > 3]) for o, hs in polys if len(o) > 3]
        fips.append(str(g["id"]).zfill(5))
        geoms.append(shapely.make_valid(shapely.MultiPolygon(polys)))
    return np.array(fips), geoms


def locate(lon, lat, fips, tree, snap_deg=0.03):
    """County FIPS of each point; points off the polygons by < snap_deg snap to the nearest"""
    pt = shapely.points(lon, lat)
    out = np.full(len(pt), None, dtype=object)
    q = tree.query(pt, predicate="intersects")
    out[q[0]] = fips[q[1]]
    miss = np.flatnonzero(pd.isna(out))
    if len(miss):
        j, d = tree.query_nearest(pt[miss], return_distance=True, all_matches=False)
        ok = d < snap_deg
        out[miss[j[0][ok]]] = fips[j[1][ok]]
    return out
