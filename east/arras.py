"""Save the model as an Arras Energy project

`save` writes a project folder for one month of 2018 that the Arras Energy
editor (`arras`, https://github.com/arras-energy/arras) opens. It has two models
of the same network, loads, and renewable output, one for each study:

  - **CVXOPF**: `models/east_2018_MM.py`, the active model. *Run ▾ › OPF ›
    Multistep OPF* solves a window of hours as one optimal power flow with cvxopf
    (https://github.com/cvxgrp/cvxopf), which decides the dispatch.

  - **QSTS**: `models/east_2018_MM_qsts.glm`. *Run ▾ › QSTS › Timeseries* plays the
    month hour by hour and solves an AC power flow in each. The dispatch is
    given: `save` finds the least-cost one of each hour (`east.dispatch`).

Examples
--------

To save July 2018 in `~/arras-projects/east_2018_07`:

    from east import arras
    arras.save(7)

or, on the command line,

    east arras --month 7

Then open it with

    arras east_2018_07

or run the month of the QSTS model without the editor, from the `models`
folder of the project:

    arras --run east_2018_07_qsts.glm

which writes the hourly bus voltages and angles (`Vm`, `Va`) and generator
output (`Pg`, `Qg`) to `outputs`. The run holds about 2,400 player files open,
more than the 256 that a macOS terminal allows by default, so give

    ulimit -n 4096

in the same terminal before `arras`, with or without the editor.

Network
-------

The project does not hold the full network. With all 29,915 buses, one step of
CVXOPF needs more than 15 GB of memory, a QSTS run takes more than 10 minutes to
start, and a month of hourly loads takes about 35 GB to read. `save` therefore
keeps the substations and lines of `KV` and above (`kv=` changes it):

 1. Every bus, line, and transformer at 345 kV and above is kept as it is in
    `east.model.Model`: 1,520 buses, 1,894 lines, and 30 transformers.

 2. The load and the plants at lower voltages move to the bus that is nearest
    along the lines, by reactance. Plants of the same technology at a bus become
    one generator.

 3. The lower-voltage lines between the areas of two buses are combined into an
    equivalent. An equivalent is kept if it joins parts of the network that are
    otherwise separate, or would carry `SHARE` or more of the power sent from
    one of its buses to the other (`share=` changes it). There are 150. They are
    not real lines: `data/east_2018_MM_branches.csv` has the type of each branch,
    in the order of the branch table and of the names in the QSTS model.

 4. A few lines beside large loads cannot carry them within their rating. Their
    rating is raised to 1.1 times the highest flow, because CVXOPF has no
    solution otherwise. `data/east_2018_MM_branches.csv` has both ratings.

 5. Reactive support is added to the generator table, as generators with no
    real power (technology `support`). It stands for the switched shunts and
    condensers that hold voltage between the highest and lowest load.

Time series
-----------

The model has three hourly series, in UTC, for every hour of the month:

  - `real_load` and `reactive_load`: `Pd` and `Qd` of each bus, from
    `east.demand` and the load power factor of `east.model.Model`.

  - `generation`: `Pmax` of wind, solar, and hydro generators. Each plant's
    EIA Form 923 net generation of the month is spread over the hours with the
    EIA Form 930 hourly generation of its balancing authority
    (`eia`, `generation`). Form 930 starts in July 2018: before that, solar
    follows the height of the sun, and wind and hydro are flat. A plant with no
    Form 923 data runs at its catalog capacity factor.

The QSTS model does not read these series. Its players, one file per bus in
`data/east_2018_MM_players`, hold the load of the bus, the output of its
plants, and the voltage angle to start each solution from. Without this angle,
the solver starts from the hour before and can fail when the dispatch changes.
Plants are combined into one generator per bus, to keep the number of
open files down; `data/east_2018_MM_dispatch.csv.gz` has the output by
technology.

Expected results
----------------

`save` is expected to satisfy:

  1. The load of every hour in both models is that of the full model.

  2. Every hour of the QSTS dispatch has an AC power flow solution, with at most
     `east.powerflow.SLACK_MW` left to the reference bus. If one does not,
     `save` raises `RuntimeError` and writes nothing.

  3. No generator is dispatched above its limit in the `generation` series.

  4. An existing project is not changed unless `overwrite` is true.

Caveats
-------

  - CVXOPF needs memory in proportion to the hours in its window: 7.5 GB for
    three days with `CVXOPF-DC`, the longest window tried. A month in one window needs more than most computers
    have. `CVXOPF-AC` was tried for one hour only.

  - Do not run QSTS on the `.py` model. It would solve an AC optimal power flow
    each hour with PYPOWER, which failed in most hours tried on an earlier network although
    a solution exists. The project makes such a run stop at the first failure;
    by default Arras Energy goes on with invalid results.

  - The `loss` and `current` of a `pypower.branch` are not recorded, because
    Arras Energy 26.0.0 does not calculate them in MW and A.
    `data/east_2018_MM_hours.csv` has the losses.

  - The QSTS dispatch does not enforce line ratings strictly, and has no ramp
    limits or minimum run times. The power flow does not enforce voltage or MVAr
    limits. `data/east_2018_MM_hours.csv` counts, for each hour, the buses and
    branches outside their limits.

  - Line flows agree only approximately with the full model (see
    `east/_validate/README.md`), and nothing below `KV` can be studied. Where
    there are few high-voltage lines, load and plants move the farthest.

  - `Pmax` of wind, solar, and hydro is what the plants generated, so any
    curtailment in 2018 is already taken out.

  - Storage is written but out of service, because a QSTS run would treat it as
    a free source of energy: only multistep CVXOPF limits its energy. Use
    `storage=True` to put it in service. Its energy capacity is assumed
    (`STORAGE`).

  - The load rises by about 100 GW at 05:00 UTC on January 1, the start of the
    year in Eastern time. The hours before it are probably filled from the end of
    December. Leave out the first six hours of January.

  - Shunts and the range of the reactive support are sized for the hours of
    highest and lowest load. Other hours can need more.

  - All other plants are available in every hour: there are no outages.
"""

import datetime
import importlib.metadata
import json
import logging
import os
import re
import shutil

import numpy as np
import pandas as pd
import scipy.sparse as sp
from scipy.sparse.csgraph import connected_components, dijkstra

from eia import Form923, Form930Fuel
from generation.category import allocate
from generation.fuels import SHAPES, category
from geohash import geohash

from east import powerflow
from east.attach import COST, xyz
from east.catalog import km_between
from east.demand import YEAR
from east.dispatch import dispatch, dispatch_with_losses
from east.model import Model, assemble
from east.network import BASE_MVA
from east.powerflow import QMAX, QMIN

ROOT = os.path.join("~", "arras-projects")
"""Default folder of Arras projects"""

KV = 345.0
"""Default lowest voltage of the network (kV)"""

SHARE = 1/3
"""An equivalent of lower-voltage lines is kept if it would carry this share of
the power between its ends (ASSUMPTION)"""

ANGLE = 45.0
"""An equivalent carries its rating with at most this angle across it (degrees,
ASSUMPTION)"""

RENEWABLE = ("wind", "solar", "hydro")
"""Technologies whose hourly limit is in the `generation` series"""

STORAGE = {
    "pumped": {"hours": 24.0, "eta_ch": 0.8, "eta_dis": 0.9, "self_discharge": 0.0, "aging": 0.01},
    "storage": {"hours": 4.0, "eta_ch": 0.9, "eta_dis": 0.9, "self_discharge": 0.02, "aging": 5.0},
}
"""Storage parameters by technology (ASSUMPTION; the efficiencies, losses, and
aging costs are those of the models in arras-energy/arras-models)"""

CURVATURE = 0.2
"""Rise of marginal cost from half to full output is half this fraction
(ASSUMPTION, as in arras-energy/arras-models): c2 = CURVATURE c1/(2 Pmax)"""

SUPPORT = "support"
"""Technology of adjustable reactive support (switched shunts, condensers)"""

SUPPORT_MVAR = 15.0
"""Smallest range of reactive support (MVAr)"""

OVERLOAD, SHED = 4000.0, 20000.0
"""Prices of exceeding a rating and of shedding load in the dispatch ($/MWh):
high enough that either happens only if nothing else can serve the load"""

ROOM = 1.1
"""A rating that has to be exceeded is raised to this times the highest flow"""

STAY = 0.05
"""Marginal cost is this fraction lower for output that was running in the hour
before (ASSUMPTION). Without it, output jumps between plants of equal cost."""

ROUNDS = 20
"""Most rounds of sharing losses, and of dispatching an hour again"""

VMIN, VMAX = 0.9, 1.1
"""Bus voltage limits (pu)"""

FOLDERS = ("models", "data", "runs", "outputs")
"""Folders of an Arras project"""

_logger = logging.getLogger(__file__)


def hours(month):
    """UTC hours of a month of 2018, each the beginning of the hour"""
    if not isinstance(month, (int, np.integer)) or not 1 <= month <= 12:
        raise ValueError(f"month must be 1 to 12, not {month!r}")
    start = pd.Timestamp(year=YEAR, month=int(month), day=1, tz="UTC")
    return pd.date_range(start, start+pd.offsets.MonthBegin(1), freq="h", inclusive="left")


#
# Network
#
def backbone(buses, branches, kv=KV):
    """Bus of the reduced network (from 0) that stands for each full-model bus

    Buses at KV and above stand for themselves. Every other bus goes to the one
    of these that is nearest to it along the lines, by reactance. Also returns
    that reactance (pu) and the row of each kept bus.
    """
    keep = np.flatnonzero(buses.base_kV.values >= kv)
    if len(keep) < 2:
        raise ValueError(f"the network has {len(keep)} buses at {kv} kV and above, and needs 2 or more")
    f, t = branches.from_bus.values-1, branches.to_bus.values-1
    pair = pd.DataFrame({"a": np.minimum(f, t), "b": np.maximum(f, t), "x": np.maximum(branches.x_pu.values, 1e-7)})
    pair = pair.groupby(["a", "b"]).x.min().reset_index()
    graph = sp.csr_matrix((pair.x, (pair.a, pair.b)), (len(buses), len(buses)))
    far, _, source = dijkstra(graph, directed=False, indices=keep, min_only=True, return_predecessors=True)
    if not np.isfinite(far).all():
        raise ValueError(f"{(~np.isfinite(far)).sum()} buses are not connected to a bus at {kv} kV and above")
    return np.searchsorted(keep, source), far, keep


def reduce_buses(buses, group, keep):
    """The kept buses, numbered from 1; `nodes` is the substations each stands for"""
    out = buses.iloc[keep][["name", "lat", "lon", "fips", "ST", "COUNTY", "base_kV"]].copy()
    out.index = pd.Index(range(1, len(keep)+1), name="bus")
    out["nodes"] = pd.Series(buses.node.values).groupby(group).nunique().reindex(range(len(keep))).values
    return out


def reduce_branches(branches, group, far, buses, share=SHARE):
    """The lines and transformers between kept buses, and equivalents of the rest

    An equivalent stands for the lower-voltage lines between the areas of two
    buses. It is kept if it joins separate parts of the network, or if it would
    carry SHARE or more of the power sent from one of its buses to the other.
    GROUP and FAR are from `backbone`.
    """
    # pylint: disable=too-many-locals
    f, t, n = branches.from_bus.values-1, branches.to_bus.values-1, len(buses)
    real = (far[f] == 0) & (far[t] == 0)
    out = branches[real].assign(from_bus=group[f[real]]+1, to_bus=group[t[real]]+1)
    other = ~real & (group[f] != group[t])
    e = branches[other]
    e = e.assign(a=np.minimum(group[f], group[t])[other], b=np.maximum(group[f], group[t])[other],
                 y=1/(e.r_pu+1j*(e.x_pu+far[f[other]]+far[t[other]])))
    e = e.groupby(["a", "b"]).agg(y=("y", "sum"), rate_MVA=("rate_MVA", "sum"), kV=("kV", "max"),
                                  circuits=("circuits", "sum")).reset_index()
    z = (1/e.y).values
    z = z*np.minimum(1, BASE_MVA*np.radians(ANGLE)/e.rate_MVA.values/np.maximum(z.imag, 1e-9))
    lat, lon = buses.lat.values, buses.lon.values
    e = e.assign(r_pu=z.real, x_pu=z.imag, b_pu=0.0, km=km_between(lon[e.a], lat[e.a], lon[e.b], lat[e.b]), type="equivalent")
    ends = out.from_bus.values-1, out.to_bus.values-1
    part = connected_components(sp.csr_matrix((np.ones(len(out)), ends), (n, n)), directed=False)[1]
    keep = part[e.a] != part[e.b]
    # reactance between the ends of each equivalent through the rest of the network
    f, t = np.append(ends[0], e.a[keep]), np.append(ends[1], e.b[keep])
    y = 1/np.append(out.x_pu, e.x_pu[keep])
    lap = np.zeros((n, n))
    for i, j, sign in ((f, f, 1), (t, t, 1), (f, t, -1), (t, f, -1)):
        np.add.at(lap, (i, j), sign*y)
    inverse = np.zeros((n, n))
    inverse[1:, 1:] = np.linalg.inv(lap[1:, 1:])
    rest = inverse[e.a, e.a]+inverse[e.b, e.b]-2*inverse[e.a, e.b]
    e = e[keep | (rest/(rest+e.x_pu.values) >= share)]
    e = e.assign(from_bus=e.a+1, to_bus=e.b+1)
    return pd.concat([out, e], ignore_index=True)[branches.columns]


def technology(generators):
    """Technology of each plant: its group, or `pumped` for pumped storage only"""
    pumped = generators.TYPE.str.contains("PUMPED STORAGE") & ~generators.TYPE.str.contains("CONVENTIONAL HYDRO")
    return generators.group.where(~pumped, "pumped")


def reduce_generators(generators, group):
    """One generator per bus and technology; also the row (from 0) of each plant"""
    key = pd.DataFrame({"bus": group[generators.bus.values-1]+1, "tech": technology(generators).values,
                        "Pmax_MW": generators.Pmax_MW.values})
    out = key.groupby(["bus", "tech"]).Pmax_MW.agg(["sum", "size"]).reset_index()
    out = out.rename(columns={"sum": "Pmax_MW", "size": "plants"})
    out["cost"] = out.tech.map({**COST, "pumped": 0.0, "storage": 0.0}).astype(float)
    where = {k: i for i, k in enumerate(zip(out.bus, out.tech))}
    return out, np.array([where[k] for k in zip(key.bus, key.tech)])


#
# Hourly limits of wind, solar, and hydro
#
def sun(times, lat, lon):
    """Sine of the height of the sun (0 at night) at the middle of each hour"""
    day = times.day_of_year.values
    decl = np.radians(23.45*np.sin(np.radians(360*(284+day)/365)))
    angle = np.radians(15*(times.hour.values+0.5-12)+lon)
    lat = np.radians(lat)
    return np.maximum(np.sin(lat)*np.sin(decl)+np.cos(lat)*np.cos(decl)*np.cos(angle), 0)


def shape(authority, tech, times, cache):
    """Hourly shape (sum 1) of a technology in a balancing authority, or None

    It is None when Form 930 has no usable data for the month.
    """
    if authority not in cache:
        try:
            data = Form930Fuel(times[0].year, times[0].month, respondent=authority)
            data.index = pd.DatetimeIndex(data.index).tz_convert("UTC")
        except (ValueError, RuntimeError, OSError) as err:  # not published, or not read
            _logger.debug(f"no Form 930 data for {authority=} {times[0]:%Y-%m} ({err})")
            data = None
        cache[authority] = data
    data, column = cache[authority], f"{SHAPES[tech].lower()}_mw"
    if data is None or column not in data:
        return None
    values = data[column][~data.index.duplicated()].reindex(times).astype(float).clip(lower=0)
    top = values.quantile(0.99)
    values = values.mask(values > 2*top).interpolate(limit_direction="both")  # single bad readings
    total = values.sum()
    return values.values/total if np.isfinite(total) and total > 0 else None


def renewable(generators, times):
    """Hourly output (MW) of the wind, solar, and hydro plants of GENERATORS

    Returns an array of one row per hour and one column per plant, zero for
    other plants, and the source of each column.
    """
    # pylint: disable=too-many-locals
    tech = technology(generators).values
    data = Form923(times[0].year, times[0].month, by="plant", increments=False).reset_index()
    data["tech"] = [category(f, p) for f, p in zip(data.fuel, data.pm)]
    data = data[data.tech.isin(RENEWABLE)].dropna(subset=["gen_mwh"])
    energy = data.assign(ba=data.ba.astype(str)).groupby([data.plant.astype(int), "tech", "ba"]).gen_mwh.sum()
    found = energy.groupby(level=[0, 1])
    known = set(found.groups)
    code = pd.to_numeric(generators.PLANT_CODE, errors="coerce").fillna(-1).astype(int).values
    cap, n = generators.Pmax_MW.values, len(times)
    out, source, cache = np.zeros((n, len(generators))), np.full(len(generators), "", dtype=object), {}
    for i in np.flatnonzero(np.isin(tech, RENEWABLE)):
        if (code[i], tech[i]) not in known:
            continue
        source[i] = "Form 923 and 930"
        for (_, _, ba), mwh in found.get_group((code[i], tech[i])).items():
            hourly = shape(ba, tech[i], times, cache)
            if hourly is None:
                hourly, source[i] = _no_shape(tech[i], times, generators.LATITUDE.iloc[i], generators.LONGITUDE.iloc[i])
            out[:, i] += allocate(max(mwh, 0.0), hourly, cap[i])
    for kind in RENEWABLE:  # plants not in Form 923: catalog capacity factor, average shape
        mine, rest = (tech == kind) & (source != ""), np.flatnonzero((tech == kind) & (source == ""))
        total = out[:, mine].sum(axis=1)
        average = total/total.mean() if total.sum() > 0 else np.ones(n)
        factor = generators.CAP_FACTOR.clip(0, 1).fillna(0).values
        out[:, rest] = np.minimum(average[:, None]*factor[rest]*cap[rest], cap[rest])
        source[rest] = "catalog capacity factor"
    return np.minimum(out, cap), source


def _no_shape(tech, times, lat, lon):
    if tech != "solar":
        return np.full(len(times), 1/len(times)), "Form 923, flat"
    height = sun(times, lat, lon)
    return height/height.sum(), "Form 923 and sun height"


#
# Balancing authorities
#
def authorities(generators, group, number, buses, times):
    """EIA balancing authority of each bus: that of most of its plant capacity

    A bus with no plant in Form 923 takes that of the nearest bus with one.
    """
    data = Form923(times[0].year, times[0].month, by="plant", increments=False).reset_index()
    data = data[data.ba.astype(str).str.fullmatch(r"[A-Z0-9]{2,5}")]
    of_plant = data.drop_duplicates("plant").set_index(data.drop_duplicates("plant").plant.astype(int)).ba
    code = pd.to_numeric(generators.PLANT_CODE, errors="coerce").fillna(-1).astype(int)
    cap = pd.DataFrame({"bus": group[generators.bus.values-1]+1, "ba": code.map(of_plant).values, "MW": generators.Pmax_MW.values})
    best = cap.dropna().groupby(["bus", "ba"]).MW.sum().reset_index().sort_values("MW").groupby("bus").ba.last()
    best = best.reindex(range(1, number+1))
    have = best.dropna().index
    p, q = xyz(buses.lon, buses.lat), xyz(buses.lon[have], buses.lat[have])
    near = have[np.argmin(((p[:, None]-q[None])**2).sum(-1), axis=1)]
    return best.fillna(pd.Series(best[near].values, index=best.index))


#
# Project
#
class Study:
    """One month of the reduced model, ready to write

    Attributes
    ----------

      - `buses`, `branches`, `generators`: the reduced network, with the
        solution of the `solved` hour

      - `times`: the hours of the month

      - `load`: load (MW) by hour and bus; `limit`: `Pmax` (MW) by hour and
        generator, for wind, solar, and hydro

      - `busmap`: the bus of each substation of the full model
    """
    # pylint: disable=too-many-instance-attributes

    def __init__(self, month, kv=KV, parts=None, share=SHARE):
        """Reduce the network and prepare the time series of a month of 2018

        KV is the lowest voltage of the network, and SHARE selects the
        equivalents of lower-voltage lines (see `reduce_branches`).
        PARTS is the result of `east.model.assemble`, to make several studies
        without repeating it.
        """
        # pylint: disable=too-many-locals
        self.times = hours(month)
        parts = parts or assemble()
        full, plants, shares, hourly = parts["buses"], parts["generators"], parts["shares"], parts["hourly"]
        weights = shares.pivot_table(index="bus", columns="fips", values="share", aggfunc="sum", fill_value=0.0)
        weights = weights.reindex(index=full.index, columns=hourly.columns, fill_value=0.0)
        group, far, keep = backbone(full, parts["branches"], kv)
        self.buses = reduce_buses(full, group, keep)
        self.branches = reduce_branches(parts["branches"], group, far, self.buses, share)
        self.generators, row = reduce_generators(plants, group)
        combine = np.zeros((len(keep), len(full)))
        combine[group, np.arange(len(full))] = 1
        self.load = hourly.loc[self.times].values@(combine@weights.values).T
        output, self.source = renewable(plants, self.times)
        self.limit = np.zeros((len(self.times), len(self.generators)))
        np.add.at(self.limit.T, row, output.T)
        self.buses["BA"] = authorities(plants, group, len(keep), self.buses, self.times)
        self.busmap = full[["name", "base_kV", "lat", "lon"]].assign(bus=group+1).rename_axis("full_bus")
        self._solve()
        self._schedule()

    def available(self, hour):
        """Capacity (MW) of each generator in an hour (from 0), without storage"""
        g = self.generators
        fixed = np.where(g.tech.isin(STORAGE), 0.0, g.Pmax_MW)
        return np.where(g.tech.isin(RENEWABLE), self.limit[hour], fixed)

    def _solve(self):
        """Size the shunts and the adjustable reactive support of each bus

        The shunt is halfway between those needed at the highest and at the
        lowest load of the month. Where these differ by SUPPORT_MVAR or more, a
        `support` generator with no real power covers the range between them.
        """
        order = np.argsort(self.load.sum(axis=1))
        self.solved = self.times[order[len(order)//2]]
        sized = np.array([self._compensate(h)[0]["shunt"] for h in (order[-1], order[0])])
        reach = np.abs(sized[0]-sized[1])/2
        at = np.flatnonzero(2*reach >= SUPPORT_MVAR)
        self.buses["shunt_MVAr"] = sized.mean(axis=0)
        g = self.generators
        g = g.assign(Qmax_MVAr=QMAX*g.Pmax_MW, Qmin_MVAr=-QMIN*g.Pmax_MW)
        extra = pd.DataFrame({"bus": at+1, "tech": SUPPORT, "Pmax_MW": 0.0, "plants": 0, "cost": 0.0,
                              "Qmax_MVAr": reach[at], "Qmin_MVAr": -reach[at]})
        self.generators = pd.concat([g, extra], ignore_index=True)
        self.limit = np.hstack([self.limit, np.zeros((len(self.times), len(extra)))])

    def _compensate(self, hour):
        """Solution of an hour with shunts of its own, and its reference bus"""
        load, ready = self.load[hour], self.available(hour)
        theta, _, pg, _, _ = dispatch_with_losses(self.buses, self.branches, self.generators, load, ready)
        slack = int(np.bincount(self.generators.bus.values-1, pg, len(self.buses)).argmax())
        return powerflow.compensate(self.buses, self.branches, self.generators, load, pg, ready,
                                    theta-theta[slack], slack, factor=Model.FACTOR), slack

    def _schedule(self):
        """Dispatch every hour and check it with an AC power flow

        Voltage is held at 1 pu at every bus with a generator or reactive
        support in service. An
        hour is dispatched with the losses of the last solution added to its
        load. What is left is shared among the running generators or, if they
        have no room for it, the hour is dispatched again.
        """
        # pylint: disable=too-many-locals
        g, br, n = self.generators, self.branches, len(self.buses)
        bus, ends = g.bus.values-1, (br.from_bus.values-1, br.to_bus.values-1)
        steady = np.bincount(bus, np.where(g.tech.isin([*STORAGE, *RENEWABLE]), 0, g.Pmax_MW), n)
        slack = self.slack = int(np.argmax(steady))  # the bus with most capacity that does not depend on weather
        held = np.setdiff1d(bus[~g.tech.isin(STORAGE)], [slack])
        ybus, yf, yt = powerflow.admittance(br, n)
        ybus = ybus+sp.diags(1j*self.buses.shunt_MVAr.values/BASE_MVA)
        q = np.tan(np.arccos(Model.FACTOR))
        on = ~g.tech.isin(STORAGE).values
        most, least = (np.bincount(bus, np.where(on, g[c], 0), n) for c in ("Qmax_MVAr", "Qmin_MVAr"))
        *_, loss = dispatch_with_losses(self.buses, br, g, self.load[0], self.available(0))
        self.schedule, rows, volts, vars_ = np.zeros((len(self.times), len(g))), [], [], []
        highest = np.zeros(len(br))

        def balance(pg, v, load, ready, time):
            """Share what the reference bus would have to make up"""
            for _ in range(ROUNDS):
                s = (np.bincount(bus, pg, n)-load-1j*load*q)/BASE_MVA
                v, ok, _, _ = powerflow.solve(ybus, s, v, held, slack)
                if not ok:
                    raise RuntimeError(f"the AC power flow of {time} did not converge")
                s = v*np.conj(ybus@v)*BASE_MVA+load+1j*load*q
                extra = s.real[slack]-np.bincount(bus, pg, n)[slack]
                flow = v[ends[0]]*np.conj(yf@v)*BASE_MVA, v[ends[1]]*np.conj(yt@v)*BASE_MVA
                if abs(extra) < powerflow.SLACK_MW:
                    return pg, v, s.imag, flow, True
                if extra > (ready-pg)[pg > 0].sum():
                    break
                pg = powerflow.rebalance(pg, ready, extra)
            return pg, v, s.imag, flow, False

        for h, time in enumerate(self.times):
            load, ready = self.load[h], self.available(h)
            before = self.schedule[h-1]/np.maximum(g.Pmax_MW.values, 1e-9) if h else np.zeros(len(g))
            offers = g.assign(cost=g.cost*(1-STAY*before))
            for _ in range(ROUNDS):
                theta, sent, pg, shed = dispatch(self.buses, br, offers, load+loss, ready, overload=OVERLOAD, shed=SHED)
                pg = np.where(pg < powerflow.RUNNING_MW, 0.0, pg)
                pg, v, qg, flow, done = balance(pg, np.exp(1j*(theta-theta[slack])), load, ready, time)
                half = np.maximum((flow[0]+flow[1]).real, 0)/2
                loss = np.bincount(ends[0], half, n)+np.bincount(ends[1], half, n)
                if done:
                    break
            else:
                raise RuntimeError(f"the generators of {time} cannot supply its load and losses")
            self.schedule[h] = pg
            highest = np.maximum(highest, np.abs(sent))
            volts.append(v)
            vars_.append(qg)
            rows.append((time, load.sum(), pg.sum(), loss.sum(), shed, np.abs(v).min(), np.abs(v).max(),
                         int(((np.abs(v) < VMIN) | (np.abs(v) > VMAX)).sum()),
                         int((np.maximum(np.abs(flow[0]), np.abs(flow[1])) > br.rate_MVA+1).sum()),
                         int(((most > 0) & ((qg > most+1) | (qg < least-1))).sum())))
        self.hours = pd.DataFrame(rows, columns=["timestamp", "load_MW", "generation_MW", "losses_MW", "shed_MW", "Vm_min_pu",
                                                 "Vm_max_pu", "buses_outside_voltage_limits", "branches_over_rating", "buses_over_MVAr_limit"]).set_index("timestamp")
        # CVXOPF does not allow overloads, so a rating that the load needs exceeded is raised
        self.branches = br.assign(catalog_MVA=br.rate_MVA,
                                  rate_MVA=np.where(highest > br.rate_MVA+1, np.ceil(ROOM*highest), br.rate_MVA))
        self.angle = np.degrees(np.angle(volts))
        base = self.times.get_loc(self.solved)
        part = np.where(on, g.Qmax_MVAr, 0)/np.maximum(most[bus], 1e-9)
        self.buses = self.buses.assign(load_MW=self.load[base], Vm_pu=np.abs(volts[base]), Va_deg=np.degrees(np.angle(volts[base])))
        self.generators = g.assign(Pg_MW=self.schedule[base], Qg_MVAr=vars_[base][bus]*part)

    def series(self):
        """The three time series, in the format of Arras PyPower cases"""
        label = [str(t) for t in self.times]
        q = np.tan(np.arccos(Model.FACTOR))
        used = np.flatnonzero(self.load.max(axis=0) > 1e-3)
        live = np.flatnonzero(self.generators.tech.isin(RENEWABLE))

        def make(name, columns, values):
            return {"name": name, "delta": 1, "timed": True, "index": label, "columns": columns, "values": values}
        return [make("real_load", [f"bus.Pd.{b+1}" for b in used], self.load[:, used]),
                make("reactive_load", [f"bus.Qd.{b+1}" for b in used], self.load[:, used]*q),
                make("generation", [f"gen.Pmax.{g+1}" for g in live], self.limit[:, live])]

    def storage(self, on):
        """Storage table: one row per storage generator"""
        rows = []
        for i, g in enumerate(self.generators.itertuples()):
            if g.tech in STORAGE:
                s = STORAGE[g.tech]
                full = s["hours"]*g.Pmax_MW
                rows.append((i+1, -1, full/2, 0, full, g.Pmax_MW, s["eta_ch"], s["eta_dis"], s["self_discharge"], s["aging"],
                             full/2, int(on)))
        return rows

    def tables(self, storage=False):
        """Rows of the PYPOWER tables"""
        q = np.tan(np.arccos(Model.FACTOR))
        g, b = self.generators, self.buses
        on = ~g.tech.isin(STORAGE) | storage
        kinds = np.where(b.index.isin(g.bus[on]), 2, 1)
        kinds[self.slack] = 3
        names = sorted(b.BA.unique())
        area = b.BA.map({n: i+1 for i, n in enumerate(names)})
        cap = b.index.map(g[on].groupby("bus").Pmax_MW.sum()).fillna(0).values
        bus = [(i, k, p, p*q, 0, s, a, vm, va, kv, 1, VMAX, VMIN) for i, k, p, s, a, vm, va, kv in
               zip(b.index, kinds, b.load_MW, b.shunt_MVAr, area, b.Vm_pu, b.Va_deg, b.base_kV)]
        gen = [(r.bus, r.Pg_MW, r.Qg_MVAr, r.Qmax_MVAr, r.Qmin_MVAr, b.Vm_pu[r.bus], 100, int(s), r.Pmax_MW, 0)+(0,)*11
               for r, s in zip(g.itertuples(), on)]
        branch = [(r.from_bus, r.to_bus, r.r_pu, r.x_pu, r.b_pu, r.rate_MVA, r.rate_MVA, r.rate_MVA, 0, 0, 1, -360, 360)
                  for r in self.branches.itertuples()]
        cost = [(2, 0, 0, 3, CURVATURE*r.cost/(2*max(r.Pmax_MW, 1e-9)), r.cost, 0) for r in g.itertuples()]
        ref = [(i+1, int(b.index[(area == i+1).values][np.argmax(cap[(area == i+1).values])])) for i in range(len(names))]
        return {"bus": bus, "gen": gen, "branch": branch, "gencost": cost, "storage": self.storage(storage), "areas": ref}, names

    def geodata(self):
        """Location, name, capacity (GW), mean load (GW), BA, and county of each bus"""
        cap = self.generators.groupby("bus").Pmax_MW.sum().reindex(self.buses.index).fillna(0)/1e3
        return [(i, r.lat, r.lon, geohash(r.lat, r.lon), r.name_, round(c, 5), round(p, 5), r.BA, int(r.fips)) for i, r, c, p in
                zip(self.buses.index, self.buses.rename(columns={"name": "name_"}).itertuples(), cap, self.load.mean(axis=0)/1e3)]


HEADERS = {
    "bus": "bus_i type Pd Qd Gs Bs area Vm Va baseKV zone Vmax Vmin",
    "gen": "bus Pg Qg Qmax Qmin Vg mBase status Pmax Pmin Pc1 Pc2 Qc1min Qc1max Qc2min Qc2max ramp_agc ramp_10 ramp_30 ramp_q apf",
    "branch": "fbus tbus r x b rateA rateB rateC ratio angle status angmin angmax",
    "gencost": "model startup shutdown ncost c2 c1 c0",
    "storage": "gen_i bus_i Es Emin Emax Smax eta_ch eta_dis self_discharge aging Eend status",
    "areas": "area price_ref_bus",
}
GEOTAGS = ["GEOHASH", "NAME", "GEN", "LOAD", "BA", "COUNTY"]


def _row(values):
    return "["+", ".join(json.dumps(x) if isinstance(x, str) else f"{x:.7g}" for x in values)+"]"


def case_text(study, name, storage=False):
    """PYPOWER case with the time series, as Python source

    Arras PyPower reads it without running it, so it holds only literals.
    """
    tables, areas = study.tables(storage)
    out = [f'"""PYPOWER case {name} (written by eudoxys/east)\n\nEastern Interconnection, reduced to {len(study.buses)} buses, '
           f'{study.times[0]:%B %Y}. Line data, costs,\nratings, shunts, and storage energy are assumptions. The base case is '
           f'{study.solved}.\n"""\n\nfrom numpy import array\n\n\ndef {name}():\n    """Return the PYPOWER case"""\n'
           '    ppc = {"version": "2"}\n    ppc["baseMVA"] = 100.0\n']
    for table, header in HEADERS.items():
        if tables[table]:
            rows = ",\n".join("        "+_row(r) for r in tables[table])
            out.append(f'\n    # {header}\n    ppc["{table}"] = array([\n{rows}\n    ])\n')
    out.append(f'    ppc["areanames"] = {json.dumps(areas)}\n')
    rows = ",\n".join("        "+_row(r[:1])[:-1]+f", {r[1]:.6f}, {r[2]:.6f}, "+_row(r[3:])[1:] for r in study.geodata())
    out.append(f'\n    ppc["geodata"] = [\n{rows}\n    ]\n    ppc["geotags"] = {json.dumps(GEOTAGS)}\n\n    ppc["series"] = [\n')
    for s in study.series():
        rows = ",\n".join("                "+_row(r) for r in s["values"])
        out.append(f'        {{\n            "name": {json.dumps(s["name"])},\n            "delta": {s["delta"]},\n'
                   f'            "timed": True,\n            "index": {json.dumps(s["index"])},\n'
                   f'            "columns": {json.dumps(s["columns"])},\n            "values": [\n{rows}\n            ],\n        }},\n')
    out.append("    ]\n    return ppc\n")
    return "".join(out)


def qsts_text(study, name):
    """QSTS model, as GLM source

    Shunts are `pypower.capacitor` objects, because a `pypower.bus` sets its own
    `Bs` to 0 before each solution.
    """
    g, b = study.generators, study.buses
    on = ~g.tech.isin(STORAGE)
    cap = g[on].groupby("bus")[["Pmax_MW", "Qmax_MVAr", "Qmin_MVAr"]].sum()
    stamp = "%Y-%m-%d %H:%M:%S"
    first, q = study.schedule[0], np.tan(np.arccos(Model.FACTOR))
    out = [f"""// {name}: Eastern Interconnection, {len(b)} buses, {study.times[0]:%B %Y} (written by eudoxys/east)
// Line data, ratings, and shunts are assumptions; the dispatch is least cost, not historical.
clock
{{
    timezone "UTC";
    starttime "{study.times[0].strftime(stamp)}";
    stoptime "{study.times[-1].strftime(stamp)}";
}}
module pypower
{{
    version 2;
    baseMVA 100;
    enable_opf FALSE;
    stop_on_failure TRUE;
    maximum_timestep 3600 s;
}}
module tape;
"""]
    for i, r in b.iterrows():
        kind = "REF" if i-1 == study.slack else "PV" if i in cap.index else "PQ"
        load = study.load[0, i-1]
        out.append(f"""object pypower.bus
{{
    name "bus_{i}";
    latitude {r.lat:.6f};
    longitude {r.lon:.6f};
    bus_i {i};
    type {kind};
    S {load:.4f}+{load*q:.4f}j MVA;
    area 1;
    Vm 1 pu.kV;
    Va {study.angle[0, i-1]:.4f} deg;
    baseKV {r.base_kV:g} kV;
    zone 1;
    Vmax {VMAX} pu.kV;
    Vmin {VMIN} pu.kV;
    object multiplayer
    {{
        file "../data/{name[:-5]}_players/bus_{i}.csv";
        on_error STOP;
    }};
}}
""")
        if r.shunt_MVAr:
            out.append(f"""object pypower.capacitor
{{
    name "shunt_{i}";
    parent "bus_{i}";
    status ONLINE;
    control MANUAL;
    steps 1;
    step_size {r.shunt_MVAr:.4f} MVAr;
    position 1;
}}
""")
    output = np.bincount(g.bus.values, first, len(b)+1)
    for i, p, most, least in cap.itertuples():
        player = "" if i-1 == study.slack or p == 0 else f"""
    object multiplayer
    {{
        file "../data/{name[:-5]}_players/gen_{i}.csv";
        on_error STOP;
    }};"""
        out.append(f"""object pypower.gen
{{
    name "gen_{i}";
    parent "bus_{i}";
    bus {i};
    Pg {output[i]:.4f} MW;
    Qg 0 MVAr;
    Qmax {most:.4f} MVAr;
    Qmin {least:.4f} MVAr;
    Vg 1 pu.kV;
    mBase 100 MVA;
    status IN_SERVICE;
    Pmax {p:.4f} MW;
    Pmin 0 MW;{player}
}}
""")
    for k, r in enumerate(study.branches.itertuples()):
        out.append(f"""object pypower.branch
{{
    name "{r.type}_{k+1}";
    from "bus_{r.from_bus}";
    to "bus_{r.to_bus}";
    r {r.r_pu:.8g} pu.Ohm;
    x {r.x_pu:.8g} pu.Ohm;
    b {r.b_pu:.8g} pu.S;
    rateA {r.rate_MVA:g} MVA;
    status IN;
}}
""")
    for file, kind, prop in (("Vm", "bus", "Vm"), ("Va", "bus", "Va"), ("Pg", "gen", "Pg"), ("Qg", "gen", "Qg")):
        out.append(f"""object group_recorder
{{
    group "class={kind}";
    property "{prop}";
    file "../outputs/{name}_{file}.csv";
    interval 3600;
}}
""")
    return "".join(out)


def players(study):
    """Text of each player file of the QSTS model, by file name"""
    label = [t.strftime("%Y-%m-%d %H:%M:%S UTC") for t in study.times]
    q = np.tan(np.arccos(Model.FACTOR))
    out = {}
    for i in study.buses.index:
        p = study.load[:, i-1]
        out[f"bus_{i}.csv"] = "timestamp,S[MVA],Va[deg]\n"+"".join(f"{t},{x:.4f}+{x*q:.4f}j,{a:.4f}\n" for t, x, a in zip(label, p, study.angle[:, i-1]))
    g = study.generators
    for i in g.bus[~g.tech.isin([*STORAGE, SUPPORT])].unique():
        if i-1 != study.slack:
            p = study.schedule[:, (g.bus == i).values].sum(axis=1)
            out[f"gen_{i}.csv"] = "timestamp,Pg[MW]\n"+"".join(f"{t},{x:.4f}\n" for t, x in zip(label, p))
    return out


def record(name, study, model):
    """Project record (`arras-project.json`)"""
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        version = importlib.metadata.version("arras")
    except importlib.metadata.PackageNotFoundError:
        version = "unknown"
    stamp = "%Y-%m-%d %H:%M:%S UTC"
    return {"application": "arras", "version": version, "name": name,
            "description": f"Eastern Interconnection, {len(study.buses)} buses, {study.times[0]:%B %Y}, from eudoxys/east",
            "created": now, "modified": now, "modules": ["pypower", "tape"], "module": "pypower", "model": model,
            "globals": {model: {"arras": {"starttime": study.times[0].strftime(stamp), "stoptime": study.times[-1].strftime(stamp)},
                                "pypower": {"enable_opf": "TRUE", "stop_on_failure": "TRUE"}}}}


def save(month, root=ROOT, name=None, *, kv=KV, share=SHARE, storage=False, overwrite=False, study=None):
    """Save a month of 2018 as an Arras project

    Arguments
    ---------

      - `month`: 1 to 12

      - `root`: folder of the projects (default `~/arras-projects`)

      - `name`: project name (default `east_2018_MM`)

      - `kv`: lowest voltage of the network (kV)

      - `share`: least share of an equivalent (see Network): 0 keeps all of them,
        and more than 1 only those that join separate parts

      - `storage`: put storage in service (see Caveats)

      - `overwrite`: replace the model and data files of an existing project;
        its `runs` and `outputs` are kept

      - `study`: a `Study` to write (default is a new one)

    Returns
    -------

      - `str`: path of the project folder

    Exceptions
    ----------

      - `FileExistsError`: the project exists and `overwrite` is false

      - `ValueError`: bad `month`, `kv`, or `name`
    """
    # pylint: disable=too-many-arguments
    times = hours(month)
    name = name or f"east_{YEAR}_{month:02d}"
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", name):
        raise ValueError(f"invalid project name {name!r}")
    path = os.path.join(os.path.expanduser(root), name)
    if os.path.exists(path):
        if not overwrite:
            raise FileExistsError(f"'{path}' exists (use overwrite to replace its model and data)")
        if not os.path.isfile(os.path.join(path, "arras-project.json")):
            raise FileExistsError(f"'{path}' is not an Arras project")
    study = study or Study(month, kv, share=share)
    if study.times[0] != times[0]:
        raise ValueError(f"the study is for {study.times[0]:%B}, not month {month}")
    stem = f"east_{YEAR}_{month:02d}"
    for folder in FOLDERS:
        os.makedirs(os.path.join(path, folder), exist_ok=True)

    def write(folder, file, text):
        with open(os.path.join(path, folder, file), "w", encoding="utf-8") as fh:
            fh.write(text)
    write("models", f"{stem}.py", case_text(study, stem, storage))
    write("models", f"{stem}_qsts.glm", qsts_text(study, f"{stem}_qsts"))
    data = os.path.join(path, "data")
    shutil.rmtree(os.path.join(data, f"{stem}_players"), ignore_errors=True)
    os.makedirs(os.path.join(data, f"{stem}_players"))
    for file, text in players(study).items():
        write(os.path.join("data", f"{stem}_players"), file, text)
    study.hours.round(4).to_csv(os.path.join(data, f"{stem}_hours.csv"))
    pd.DataFrame(study.schedule.round(3), index=study.times.rename("timestamp"),
                 columns=[f"{b}_{t}".replace(" ", "_") for b, t in zip(study.generators.bus, study.generators.tech)]
                 ).to_csv(os.path.join(data, f"{stem}_dispatch.csv.gz"))
    pd.DataFrame(study.geodata(), columns=["BUS_I", "LAT", "LON"]+GEOTAGS).to_csv(os.path.join(data, f"{stem}_geodata.csv"), index=False)
    study.busmap.round(5).to_csv(os.path.join(data, f"{stem}_busmap.csv"))
    b = study.buses
    study.branches.assign(from_name=b.name[study.branches.from_bus].values, to_name=b.name[study.branches.to_bus].values).rename_axis(
        "branch_i").rename(index=lambda i: i+1).round(6).to_csv(os.path.join(data, f"{stem}_branches.csv"))
    study.generators.assign(gen_i=range(1, len(study.generators)+1)).round(3).set_index("gen_i").to_csv(
        os.path.join(data, f"{stem}_generators.csv"))
    shutil.copy(os.path.join(os.path.dirname(__file__), "README.md"), os.path.join(data, "README.md"))
    write(".", "arras-project.json", json.dumps(record(name, study, f"{stem}.py"), indent=2)+"\n")
    return path
