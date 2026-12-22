"""Reduce the power line catalog to a network of substations

`network` returns the nodes (substations and junctions), the aggregated lines
between them, the plants in the Eastern counties, and the line ends that are
outside the network. `split_voltages` gives each node one bus per voltage and
joins them with transformers.

Method
------

 1. Line ends at the same coordinates are one point, named by the substation
    name its lines share.

 2. Lines of at least `MIN_KV` with both ends in `EAST` counties are kept. DC
    lines, and lines proposed, under construction or inactive, are not.

 3. Points with the same name within `MERGE_KM` are one substation.

 4. A tap with two branches is joined in series; a dead-end tap is dropped.
    Circuits between the same nodes at the same voltage are combined.

 5. The largest connected network is kept.

Caveats
-------

  - Line constants (`LINE`) and transformers (`XFMR_X`, `XFMR_XR`,
    `XFMR_MIN_MVA`) are typical values, because the catalogs have none.
"""

import re
from collections import Counter, defaultdict

import numpy as np
import pandas as pd
import shapely

from east import catalog
from east.catalog import km_between

MIN_KV = 100.0
MERGE_KM = 2.0
BASE_MVA = 100.0

# Typical overhead line constants by voltage (ASSUMPTION, not in the catalog):
# kV: (r ohm/km, x ohm/km, b uS/km, thermal MVA per circuit). 230 kV and up
# follow Kundur, Power System Stability and Control, Table 6.1, except the
# ratings, which, like the values below 230 kV, are rounded typical values.
LINE = {
    115: (0.120, 0.480, 3.40, 150.0),
    138: (0.090, 0.480, 3.40, 200.0),
    161: (0.075, 0.480, 3.40, 240.0),
    230: (0.050, 0.488, 3.371, 450.0),
    345: (0.037, 0.367, 4.518, 1200.0),
    500: (0.028, 0.325, 5.200, 2600.0),
    765: (0.012, 0.329, 4.978, 4000.0),
}
CLASS_KV = {"100-161": (100, 161), "220-287": (220, 287), "345": (345, 345),
            "500": (500, 500), "735 AND ABOVE": (765, 765)}


def constants(kv):
    """LINE row of the closest voltage (on a log scale)"""
    return LINE[min(LINE, key=lambda v: abs(np.log(v/kv)))]


def resolve_names(lines):
    """Name of each node from the names its lines share, then by elimination"""
    at = defaultdict(list)
    for k, (a, b) in enumerate(zip(lines.a, lines.b)):
        at[a].append(k)
        at[b].append(k)
    s1, s2 = lines.SUB_1.values, lines.SUB_2.values
    name = {}
    for v, ks in at.items():
        common = set.intersection(*({s1[k], s2[k]} for k in ks))
        if len(common) == 1:
            name[v] = common.pop()
    first = len(name)
    ends = list(zip(lines.a.values, lines.b.values))
    aligned = [(name[a] == p) for (a, b), p, q in zip(ends, s1, s2) if a in name and p != q and name[a] in (p, q)]
    for _ in range(50):  # the other end of a line with one end resolved
        votes = defaultdict(Counter)
        for (a, b), p, q in zip(ends, s1, s2):
            for u, v in ((a, b), (b, a)):
                if u in name and v not in name and name[u] in (p, q):
                    votes[v][q if name[u] == p else p] += 1
        if not votes:
            break
        for v, c in votes.items():
            name[v] = c.most_common(1)[0][0]
    second = len(name)
    for (a, b), p, q in zip(ends, s1, s2):  # else take the catalog order
        name.setdefault(a, p)
        name.setdefault(b, q)
    return name, {"shared by all lines": first, "by elimination": second-first,
                  "catalog order": len(name)-second, "first end is SUB_1": float(np.mean(aligned))}


def kind(name):
    """substation (named or UNKNOWNnnn), tap, or unnamed"""
    if re.fullmatch(r"TAP\d+", name):
        return "tap"
    return "unnamed" if name in ("NOT AVAILABLE", "") else "substation"


def fill_voltage(lines, state):
    """Voltage of lines whose catalog value is missing, and how it was set"""
    kv = lines.VOLTAGE.where(lines.VOLTAGE > 0).astype(float)
    how = pd.Series(np.where(kv.notna(), "catalog", ""), index=lines.index, dtype=object)
    near = defaultdict(Counter)
    for a, b, v in zip(lines.a, lines.b, kv):
        if not np.isnan(v):
            near[a][v] += 1
            near[b][v] += 1
    mode = pd.DataFrame({"s": state, "c": lines.VOLT_CLASS, "v": kv}).dropna().groupby(["s", "c"]).v.agg(lambda x: x.mode()[0])
    for k in lines.index[kv.isna()]:
        a, b, c = lines.a[k], lines.b[k], lines.VOLT_CLASS[k]
        if c in CLASS_KV:
            lo, hi = CLASS_KV[c]
            n = Counter({v: m for v, m in (near[a]+near[b]).items() if lo <= v <= hi})
            if n:
                kv[k], how[k] = n.most_common(1)[0][0], "class+neighbor"
            else:
                kv[k], how[k] = mode.get((state[k], c), 138.0 if hi == 161 else lo), "class+state mode"
        elif c == "NOT AVAILABLE":
            both = set(near[a]) & set(near[b])
            if both:  # both ends share a known voltage
                kv[k], how[k] = max(both), "both ends"
    return kv, how


def union(n, pairs):
    """Component label of each of n items"""
    p = list(range(n))

    def find(i):
        while p[i] != i:
            p[i] = p[p[i]]
            i = p[i]
        return i
    for a, b in pairs:
        a, b = find(a), find(b)
        if a != b:
            p[max(a, b)] = min(a, b)
    return np.array([find(i) for i in range(n)])


def merge_yards(ids, names, lon, lat):
    """Map node -> representative node for equal names within MERGE_KM"""
    groups = defaultdict(list)
    for i in ids:
        if kind(names[i]) != "unnamed":
            groups[names[i]].append(i)
    pairs = []
    for g in groups.values():
        for i, a in enumerate(g):
            for b in g[i+1:]:
                if km_between(lon[a], lat[a], lon[b], lat[b]) < MERGE_KM:
                    pairs.append((a, b))
    return union(len(lon), pairs)


def parallel(branches):
    """Combine circuits with the same ends and voltage"""
    out = {}
    for a, b, v, r, x, bc, mva, km, n in branches:
        if a == b:
            continue
        key = (min(a, b), max(a, b), v)
        if key in out:
            r0, x0, b0, m0, k0, n0 = out[key]
            z = 1/(1/complex(r0, x0)+1/complex(r, x))
            out[key] = (z.real, z.imag, b0+bc, m0+mva, (k0*n0+km*n)/(n0+n), n0+n)
        else:
            out[key] = (r, x, bc, mva, km, n)
    return out


def reduce_taps(branches, is_tap):
    """Drop dead-end taps, join the two branches of a two-branch tap in series"""
    net = parallel(branches)
    stats = Counter()
    while True:
        adj = defaultdict(set)
        for key in net:
            adj[key[0]].add(key)
            adj[key[1]].add(key)
        changed = False
        for t in [v for v in adj if is_tap[v]]:
            keys = list(adj[t])
            if len(keys) == 0:
                continue
            if len(keys) == 1:
                k = keys[0]
                del net[k]
                adj[k[0]].discard(k)
                adj[k[1]].discard(k)
                stats["dead-end taps dropped"] += 1
                changed = True
            elif len(keys) == 2 and keys[0][2] == keys[1][2]:
                p, q = keys
                u = p[0] if p[1] == t else p[1]
                w = q[0] if q[1] == t else q[1]
                P, Q = net.pop(p), net.pop(q)
                for k in (p, q):
                    adj[k[0]].discard(k)
                    adj[k[1]].discard(k)
                stats["taps joined in series"] += 1
                changed = True
                if u == w:
                    continue
                new = (u, w, p[2], P[0]+Q[0], P[1]+Q[1], P[2]+Q[2], min(P[3], Q[3]), P[4]+Q[4], min(P[5], Q[5]))
                key = (min(u, w), max(u, w), p[2])
                both = [new] + ([(*key, *net[key])] if key in net else [])
                net.update(parallel(both))
                adj[key[0]].add(key)
                adj[key[1]].add(key)
        if not changed:
            return net, stats


def line_branches(lines, kv, rep):
    """Per-unit branch tuples (a,b,kV,r,x,b,MVA,km,circuits) from catalog lines"""
    out = []
    for a, b, v, km in zip(lines.a, lines.b, kv, lines.km):
        r, x, c, mva = constants(v)
        km = max(km, 0.05)
        z = v*v/BASE_MVA
        out.append((rep[a], rep[b], float(v), r*km/z, x*km/z, c*1e-6*km*z, mva, km, 1))
    return out


# transformers: ASSUMPTION, the catalogs have none
XFMR_X = 0.10       # reactance, per unit on the transformer's own rating
XFMR_XR = 30.0      # X/R ratio
XFMR_MIN_MVA = 100.0
SAME_KV = 0.10      # voltages this close (fraction) at a substation share a bus


def split_voltages(nodes, branches):
    """One bus per voltage at each node, joined by transformers

    Adjacent voltage levels are joined by one equivalent transformer, rated at
    the smaller of the line capacities on its two sides. Returns buses (with
    their `node`) and branches (with `type` line or transformer).
    """
    cap = pd.concat([branches[[c, "kV", "rate_MVA"]].set_axis(["node", "kV", "m"], axis=1) for c in ("from_bus", "to_bus")])
    cap = cap.groupby(["node", "kV"]).m.sum().reset_index().sort_values(["node", "kV"], ascending=[True, False])
    level, rows = {}, []
    for node, g in cap.groupby("node", sort=True):
        groups = []
        for kv, m in zip(g.kV, g.m):
            if groups and kv >= groups[-1][0][0]*(1-SAME_KV):
                groups[-1].append((kv, m))
            else:
                groups.append([(kv, m)])
        for members in groups:
            rows.append((node, max(members, key=lambda t: t[1])[0], sum(m for _, m in members)))
            level.update({(node, kv): len(rows) for kv, _ in members})
    buses = pd.DataFrame(rows, columns=["node", "base_kV", "line_MVA"], index=pd.Index(range(1, len(rows)+1), name="bus"))
    buses = buses.join(nodes[["name", "kind", "lat", "lon", "fips", "ST", "COUNTY"]], on="node")
    lines = branches.assign(from_bus=[level[k] for k in zip(branches.from_bus, branches.kV)],
                            to_bus=[level[k] for k in zip(branches.to_bus, branches.kV)], type="line")
    xf = []
    for _, g in buses.groupby("node"):
        for hi, lo in zip(g.index[:-1], g.index[1:]):
            mva = max(XFMR_MIN_MVA, min(g.line_MVA[hi], g.line_MVA[lo]))
            x = XFMR_X*BASE_MVA/mva
            xf.append((hi, lo, g.base_kV[hi], x/XFMR_XR, x, 0.0, mva, 0.0, 1, "transformer"))
    return buses, pd.concat([lines, pd.DataFrame(xf, columns=lines.columns)], ignore_index=True)


def network(county):
    """Build the network of nodes and lines

    COUNTY is the `fips` county table indexed by FIPS code. Returns nodes,
    lines, the plants in `EAST` counties, and the `lon`, `lat`, and `fips` of
    line ends that are not on the network (ERCOT's and unconnected islands').
    """
    # pylint: disable=too-many-locals
    lines, plants = catalog.read_lines(), catalog.read_csv("powerplants")
    fips, geoms = catalog.county_polygons()
    tree = shapely.STRtree(geoms)
    xy = np.r_[lines[["x1", "y1"]].values, lines[["x2", "y2"]].values].round(5)
    xy, inv = np.unique(xy, axis=0, return_inverse=True)
    inv = inv.ravel()
    lines["a"], lines["b"] = inv[:len(lines)], inv[len(lines):]
    at = catalog.locate(xy[:, 0], xy[:, 1], fips, tree)
    system = pd.Series(at).map(county.SYSTEM).values
    dc = lines.TYPE.str.contains("DC") | (lines.VOLT_CLASS == "DC")
    use = lines[~dc & ~lines.STATUS.isin(["PROPOSED", "UNDER CONSTRUCTION", "INACTIVE"])]
    names, _ = resolve_names(use)
    east = use[(system[use.a] == "EAST") & (system[use.b] == "EAST")].copy()
    state = pd.Series([at[a][:2] for a in east.a], index=east.index)
    east["kv"], _ = fill_voltage(east, state)
    high = east[east.kv >= MIN_KV]
    names = [names.get(i, "NOT AVAILABLE") for i in range(len(xy))]
    rep = merge_yards(sorted(set(high.a) | set(high.b)), names, xy[:, 0], xy[:, 1])
    is_sub = np.array([kind(x) == "substation" for x in names])
    net, _ = reduce_taps(line_branches(high, high.kv, rep), ~is_sub)
    nodes = sorted({k for key in net for k in key[:2]})
    pos = {v: i for i, v in enumerate(nodes)}
    lab = union(len(nodes), [(pos[a], pos[b]) for a, b, _ in net])
    main = [v for v, x in zip(nodes, lab) if x == np.bincount(lab).argmax()]
    num = {v: i+1 for i, v in enumerate(main)}
    branches = pd.DataFrame([(num[a], num[b], v, *q) for (a, b, v), q in net.items() if a in num],
                            columns=["from_bus", "to_bus", "kV", "r_pu", "x_pu", "b_pu", "rate_MVA", "km", "circuits"])
    branches = branches.sort_values(["from_bus", "to_bus", "kV"]).reset_index(drop=True)
    buses = pd.DataFrame({"name": [names[v] for v in main], "kind": np.where(is_sub[main], "substation", "junction"),
                          "lat": xy[main, 1], "lon": xy[main, 0], "fips": at[main]},
                         index=pd.Index(range(1, len(main)+1), name="bus"))
    ends = pd.concat([branches[[c, "kV", "rate_MVA"]].set_axis(["b", "kV", "m"], axis=1) for c in ("from_bus", "to_bus")])
    buses["base_kV"] = ends.groupby("b").kV.max()
    buses["line_MVA"] = ends.groupby("b").m.sum()
    buses = buses.join(county[["ST", "COUNTY"]], on="fips")
    plants["fips"] = catalog.locate(plants.X, plants.Y, fips, tree)
    plants = plants[plants.fips.map(county.SYSTEM) == "EAST"]
    # line ends outside the network: ERCOT's, and the islands not connected to it
    ercot = use[(system[use.a] == "ERCOT") & (use.VOLTAGE >= MIN_KV)]
    out = sorted(set(ercot.a) | set(ercot.b) | {v for v in nodes if v not in num})
    outside = pd.DataFrame({"lon": xy[out, 0], "lat": xy[out, 1], "fips": at[out]})
    return buses, branches, plants, outside
