"""Attach generators and county loads to the network

Caveats
-------

  - `fips` assigns whole counties to an interconnection. Texas counties
    labeled `EAST` can hold ERCOT plants, lines, and loads. `drop_ercot` and
    `ercot_counties` find those whose lines are not on the network; the rest
    may still be on the wrong side.

  - Marginal costs (`COST`) are typical values, not catalog data.
"""

import numpy as np
import pandas as pd
from scipy.spatial import cKDTree

IN_SERVICE = ("OP", "SB")  # operating, standby
NAME_KM = 15.0             # a plant's catalog substation name counts within this distance
LOAD_MAX_KV = 300.0        # county load is served at substations with lines below this
LOAD_LIMIT = 0.5           # largest county load at a bus, fraction of the capacity of its lines (ASSUMPTION)

# marginal cost $/MWh by group: ASSUMPTION, typical values, not in the catalog
COST = {"wind": 0, "solar": 0, "hydro": 1, "nuclear": 8, "coal": 25, "gas CC": 28, "biomass": 32,
        "gas steam": 45, "gas CT": 50, "storage": 60, "other": 60, "oil": 150}
FUEL = {"SUN": "solar", "WND": "wind", "WAT": "hydro", "NUC": "nuclear", "MWH": "storage",
        **dict.fromkeys(["BIT", "SUB", "RC", "LIG", "WC", "SGC", "ANT", "PC"], "coal"),
        **dict.fromkeys(["DFO", "RFO", "KER", "JF", "WO"], "oil"),
        **dict.fromkeys(["WDS", "BLQ", "MSW", "LFG", "OBG", "AB", "OBS", "OBL", "SLW", "WDL"], "biomass")}


def xyz(lon, lat):
    """Points on a sphere (km), so chord length approximates distance"""
    lo, la = np.radians(np.asarray(lon, float)), np.radians(np.asarray(lat, float))
    return 6371*np.c_[np.cos(la)*np.cos(lo), np.cos(la)*np.sin(lo), np.sin(la)]


def group(fuel, kind):
    """Technology group of a plant from its primary fuel and catalog TYPE"""
    if fuel == "NG":
        if "COMBINED CYCLE" in kind:
            return "gas CC"
        return "gas steam" if "STEAM" in kind and "TURBINE" not in kind.replace("STEAM TURBINE", "") else "gas CT"
    return FUEL.get(fuel, "other")


def drop_ercot(plants, buses, outside):
    """Drop Texas plants whose nearest line end is not on the Eastern network

    `fips` assigns whole counties to an interconnection, but some Texas
    counties labeled EAST also hold ERCOT plants. OUTSIDE holds the line ends
    that are not on the network (see `east.network.network`).
    """
    p = xyz(plants.X, plants.Y)
    near = cKDTree(xyz(buses.lon, buses.lat)).query(p)[0]
    far = cKDTree(xyz(outside.lon, outside.lat)).query(p)[0]
    return plants[(plants.STATE != "TX") | (near <= far)]


def ercot_counties(buses, outside, counties):
    """FIPS codes of Texas counties with lines but no substation on the network

    Their load is taken to be on ERCOT and is not served by this model.
    """
    texas = set(counties.index[counties.ST == "TX"])
    return sorted((texas & set(outside.fips))-set(buses.fips[buses.kind == "substation"]))


def generators(plants, buses):
    """One row per in-service plant with its bus and how the bus was chosen

    A plant goes to the substation its catalog SUB_1 or SUB_2 names when one is
    within NAME_KM, else to the nearest substation whose lines can carry it.
    """
    g = plants[plants.STATUS.isin(IN_SERVICE)].copy()
    cap = g.SUMMER_CAP.where(g.SUMMER_CAP > 0, g.OPER_CAP)
    g["Pmax_MW"] = cap.where(cap > 0)
    g = g[g.Pmax_MW.notna()]
    sub = buses[buses.kind == "substation"]
    tree = cKDTree(xyz(sub.lon, sub.lat))
    d, j = tree.query(xyz(g.X, g.Y), k=200)
    names, mva, ids = sub.name.values, sub.line_MVA.values, sub.index.values
    out = []
    for r, dd, jj in zip(g.itertuples(), d, j):
        near = [k for k in range(len(jj)) if dd[k] < NAME_KM and names[jj[k]] in (r.SUB_1, r.SUB_2)]
        if near:
            k, how = near[0], "substation name"
        else:
            ok = np.flatnonzero(mva[jj] >= r.Pmax_MW)
            k, how = (ok[0], "nearest adequate") if len(ok) else (int(np.argmax(mva[jj])), "largest nearby")
            if k == 0:
                how = "nearest"
        out.append((ids[jj[k]], how, dd[k]))
    g[["bus", "bus_how", "bus_km"]] = pd.DataFrame(out, index=g.index)
    g["group"] = [group(f, t) for f, t in zip(g.PRIM_FUEL, g.TYPE)]
    g["cost"] = g.group.map(COST)
    return g


def load_shares(buses, counties, peaks=None):
    """Share of each county's load at each bus (sums to 1 per county)

    Shares are proportional to the capacity of a substation's lines below
    LOAD_MAX_KV. A county with none is served from the substation nearest its
    centroid. COUNTIES is indexed by FIPS with LAT and LON.

    With PEAKS (highest load of each county, MW), a bus is given at most
    LOAD_LIMIT of its line capacity at that load. The rest of a county's load
    goes to the nearest substations with room, in or out of the county. This
    matters where the catalog lists few of a county's substations.
    """
    s = buses.assign(cap=buses.line_MVA.where(buses.base_kV < LOAD_MAX_KV, 0))
    s = s[(s.kind == "substation") & (s.cap > 0)]
    p = s[s.fips.isin(counties.index)][["fips", "cap"]].copy()
    p["share"] = p.cap/p.groupby("fips").cap.transform("sum")
    p["how"] = "in county"
    miss = counties.index.difference(p.fips)
    tree = cKDTree(xyz(s.lon, s.lat))
    d, j = tree.query(xyz(counties.LON[miss], counties.LAT[miss]))
    q = pd.DataFrame({"fips": miss, "share": 1.0, "how": "nearest substation", "km": d}, index=s.index[j])
    out = pd.concat([p.drop(columns="cap"), q]).rename_axis("bus").reset_index()
    return out if peaks is None else _spread(out, s, tree, counties, peaks)


def _spread(shares, subs, tree, counties, peaks):
    """Move load above LOAD_LIMIT of a bus's line capacity to the nearest buses with room"""
    shares["MW"] = shares.share*shares.fips.map(peaks)
    limit = LOAD_LIMIT*subs.cap
    used = shares.groupby("bus").MW.sum().reindex(subs.index).fillna(0)
    factor = (limit/used).clip(upper=1).fillna(1)
    kept = shares.assign(MW=shares.MW*shares.bus.map(factor))
    excess = (shares.MW-kept.MW).groupby(shares.fips).sum()
    room = (limit-used).clip(lower=0).to_numpy(copy=True)
    moved = []
    for fips, mw in excess[excess > 1e-6].sort_values(ascending=False).items():
        dist, near = tree.query(xyz([counties.LON[fips]], [counties.LAT[fips]])[0], k=min(len(subs), 2000))
        for km, k in zip(np.atleast_1d(dist), np.atleast_1d(near)):
            take = min(mw, room[k])
            if take > 0:
                room[k] -= take
                mw -= take
                moved.append((subs.index[k], fips, "excess", km, take))
            if mw <= 1e-6:
                break
        if mw > 1e-6:
            raise ValueError(f"no room for {mw:.0f} MW of the load of county {fips}")
    out = pd.concat([kept, pd.DataFrame(moved, columns=["bus", "fips", "how", "km", "MW"])], ignore_index=True)
    out["share"] = out.MW/out.groupby("fips").MW.transform("sum")
    return out[["bus", "fips", "share", "how", "km"]]


LARGE_MW = 100.0  # plants from this size up connect at the highest adequate voltage


def to_voltage(gens, buses):
    """Move plants from their node to one of its voltage buses

    Large plants take the highest voltage whose lines can carry them, others
    the lowest; when none can, the bus with the most line capacity.
    """
    levels = {n: list(zip(g.index, g.line_MVA)) for n, g in buses.groupby("node")}  # high to low voltage
    out = []
    for node, p in zip(gens.bus, gens.Pmax_MW):
        opts = levels[node] if p >= LARGE_MW else levels[node][::-1]
        out.append(next((b for b, m in opts if m >= p), max(opts, key=lambda t: t[1])[0]))
    return gens.assign(node=gens.bus, bus=out)
