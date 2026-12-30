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
output (`Pg`, `Qg`) to `outputs`. The run holds about 1,000 player files open,
more than the 256 that a macOS terminal allows by default, so give

    ulimit -n 4096

in the same terminal before `arras`, with or without the editor.

Reduced network
---------------

The project does not hold the full network. With all 29,915 buses, one step of
CVXOPF needs more than 15 GB of memory, a QSTS run takes more than 10 minutes to
start, and a month of hourly loads takes about 35 GB to read. `save` therefore
combines the substations into `BUSES` buses (`buses=` changes it):

 1. Substations are grouped by location with k-means, weighted by their share of
    peak load and of generating capacity.

 2. Each group is one bus, at the substation nearest the weighted center of the
    group, whose name it takes.

 3. The lines that cross between two groups become one branch. Each is given the
    typical constants of its voltage (`east.network.LINE`) over the distance
    between the two buses times `DETOUR`, and they are combined in parallel.
    Its impedance is reduced where the angle at its rating is above `ANGLE`.
    Ratings add up.

 4. Plants of the same technology at a bus become one generator.

This is the network clustering of PyPSA-Eur (Hoersch and Brown, 2017).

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
`data/east_2018_MM_players`, hold the load of the bus and the output of its
plants. Plants are combined into one generator per bus, to keep the number of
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

  - CVXOPF needs memory in proportion to the hours in its window: 9 GB for a
    week with `CVXOPF-DC`. A month in one window needs more than most computers
    have. `CVXOPF-AC` was tried for one hour only.

  - Do not run QSTS on the `.py` model. It would solve an AC optimal power flow
    each hour with PYPOWER, which fails in most hours of this network although
    a solution exists. The project makes such a run stop at the first failure;
    by default Arras Energy goes on with invalid results.

  - The `loss` and `current` of a `pypower.branch` are not recorded, because
    Arras Energy 26.0.0 does not calculate them in MW and A.
    `data/east_2018_MM_hours.csv` has the losses.

  - The QSTS dispatch does not enforce line ratings strictly, and has no ramp
    limits or minimum run times. The power flow does not enforce voltage or MVAr
    limits. `data/east_2018_MM_hours.csv` counts, for each hour, the buses and
    branches outside their limits.

  - Flows between groups agree only approximately with the full model (see
    `east/_validate/README.md`), and flows and voltages inside a group are lost.

  - `Pmax` of wind, solar, and hydro is what the plants generated, so any
    curtailment in 2018 is already taken out.

  - Storage is written but out of service, because a QSTS run would treat it as
    a free source of energy: only multistep CVXOPF limits its energy. Use
    `storage=True` to put it in service. Its energy capacity is assumed
    (`STORAGE`).

  - Shunts are fixed for the month, halfway between what the hours of highest
    and lowest load need. In a real network many would be switched.

  - All other plants are available in every hour: there are no outages.

References
----------

  - J. Hoersch and T. Brown, "The role of spatial scale in joint optimisations of
    generation and transmission for European highly renewable scenarios",
    EEM 2017. https://doi.org/10.1109/EEM.2017.7982024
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
from sklearn.cluster import KMeans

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
from east.network import BASE_MVA, constants
from east.powerflow import QMAX, QMIN

ROOT = os.path.join("~", "arras-projects")
"""Default folder of Arras projects"""

BUSES = 500
"""Default number of buses"""

DETOUR = 1.25
"""Line length over straight distance (ASSUMPTION, as in PyPSA-Eur)"""

ANGLE = 45.0
"""A branch carries its rating with at most this angle across it (degrees,
ASSUMPTION). The real lines are shorter than the distance between two groups."""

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
def cluster(buses, generators, load, number):
    """Group the nodes into NUMBER buses

    LOAD is the load of each bus (MW). Returns the group (from 0) of each node.
    """
    nodes = buses.groupby("node").agg(lat=("lat", "first"), lon=("lon", "first"))
    if not 2 <= number <= len(nodes):
        raise ValueError(f"number of buses must be 2 to {len(nodes)}, not {number}")
    peak = pd.Series(np.asarray(load), index=buses.index).groupby(buses.node).sum()
    cap = generators.groupby(buses.node[generators.bus].values).Pmax_MW.sum().reindex(nodes.index).fillna(0)
    weight = peak/peak.sum()+cap/cap.sum()
    weight += 1e-3*weight.mean()  # every node counts for something
    fit = KMeans(number, n_init=2, random_state=0).fit(xyz(nodes.lon, nodes.lat), sample_weight=weight)
    return pd.DataFrame({"group": fit.labels_, "weight": weight}, index=nodes.index)


def reduce_buses(buses, groups):
    """One bus per group, at the substation nearest its weighted center"""
    nodes = buses.groupby("node").agg(name=("name", "first"), kind=("kind", "first"), lat=("lat", "first"), lon=("lon", "first"),
                                      fips=("fips", "first"), ST=("ST", "first"), COUNTY=("COUNTY", "first"),
                                      base_kV=("base_kV", "max")).join(groups)
    rows = []
    for _, g in nodes.groupby("group"):
        p, w = xyz(g.lon, g.lat), g.weight.values[:, None]
        far = np.linalg.norm(p-(p*w).sum(0)/w.sum(), axis=1)+1e6*(g.kind != "substation").values
        center = g.iloc[int(np.argmin(far))]
        rows.append({**center[["name", "lat", "lon", "fips", "ST", "COUNTY"]], "base_kV": g.base_kV.max(), "nodes": len(g)})
    return pd.DataFrame(rows, index=pd.Index(range(1, len(rows)+1), name="bus"))


def reduce_branches(branches, group, buses):
    """One branch per pair of buses, from the lines that cross between them

    GROUP is the group (from 0) of each full-model bus, in order.
    """
    f, t = group[branches.from_bus.values-1], group[branches.to_bus.values-1]
    cross = (f != t) & (branches.type == "line").values
    e = branches[cross].assign(a=np.minimum(f, t)[cross]+1, b=np.maximum(f, t)[cross]+1)
    km = DETOUR*km_between(buses.lon[e.a].values, buses.lat[e.a].values, buses.lon[e.b].values, buses.lat[e.b].values)
    km = np.maximum(km, 1.0)
    r, x, c, _ = np.array([constants(v) for v in e.kV]).T
    z = e.kV.values**2/BASE_MVA
    n = e.circuits.values
    e = e.assign(y=n/((r+1j*x)*km/z), b_pu=c*1e-6*km*z*n, km=km)
    out = e.groupby(["a", "b"]).agg(y=("y", "sum"), b_pu=("b_pu", "sum"), rate_MVA=("rate_MVA", "sum"),
                                    km=("km", "first"), lines=("y", "size"), kV=("kV", "max")).reset_index()
    z = (1/out.y).values
    z = z*np.minimum(1, BASE_MVA*np.radians(ANGLE)/out.rate_MVA.values/z.imag)
    out = out.assign(r_pu=z.real, x_pu=z.imag)
    return out.rename(columns={"a": "from_bus", "b": "to_bus"}).drop(columns="y")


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

    def __init__(self, month, buses=BUSES, parts=None):
        """Reduce the network and prepare the time series of a month of 2018

        PARTS is the result of `east.model.assemble`, to make several studies
        without repeating it.
        """
        # pylint: disable=too-many-locals
        self.times = hours(month)
        parts = parts or assemble()
        full, plants, shares, hourly = parts["buses"], parts["generators"], parts["shares"], parts["hourly"]
        weights = shares.pivot_table(index="bus", columns="fips", values="share", aggfunc="sum", fill_value=0.0)
        weights = weights.reindex(index=full.index, columns=hourly.columns, fill_value=0.0)
        peak = weights.values@hourly.loc[hourly.sum(axis=1).idxmax()].values
        groups = cluster(full, plants, peak, buses)
        group = groups.group[full.node].values
        self.buses = reduce_buses(full, groups)
        self.branches = reduce_branches(parts["branches"], group, self.buses)
        self.generators, row = reduce_generators(plants, group)
        combine = np.zeros((buses, len(full)))
        combine[group, np.arange(len(full))] = 1
        self.load = hourly.loc[self.times].values@(combine@weights.values).T
        output, self.source = renewable(plants, self.times)
        self.limit = np.zeros((len(self.times), len(self.generators)))
        np.add.at(self.limit.T, row, output.T)
        self.buses["BA"] = authorities(plants, group, buses, self.buses, self.times)
        first = full.groupby("node").first()
        self.busmap = first[["name", "lat", "lon"]].assign(bus=groups.group+1)
        self._solve()
        self._schedule()

    def available(self, hour):
        """Capacity (MW) of each generator in an hour (from 0), without storage"""
        g = self.generators
        fixed = np.where(g.tech.isin(STORAGE), 0.0, g.Pmax_MW)
        return np.where(g.tech.isin(RENEWABLE), self.limit[hour], fixed)

    def _solve(self):
        """Size the shunts, and solve the hour nearest the median load

        A shunt is the mean of those needed at the highest and the lowest load
        of the month, because it is fixed for all hours.
        """
        order = np.argsort(self.load.sum(axis=1))
        self.solved = self.times[order[len(order)//2]]
        sized = [self._compensate(h)[0]["shunt"] for h in (order[-1], order[0])]
        self.buses["shunt_MVAr"] = np.mean(sized, axis=0)

    def _compensate(self, hour):
        """Solution of an hour with shunts of its own, and its reference bus"""
        load, ready = self.load[hour], self.available(hour)
        theta, _, pg, _, _ = dispatch_with_losses(self.buses, self.branches, self.generators, load, ready)
        slack = int(np.bincount(self.generators.bus.values-1, pg, len(self.buses)).argmax())
        return powerflow.compensate(self.buses, self.branches, self.generators, load, pg, ready,
                                    theta-theta[slack], slack, factor=Model.FACTOR), slack

    def _schedule(self):
        """Dispatch every hour and check it with an AC power flow

        Voltage is held at 1 pu at every bus with a generator in service. An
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
        cap = np.bincount(bus, np.where(g.tech.isin(STORAGE), 0, g.Pmax_MW), n)
        loss, self.schedule, rows, volts, vars_ = np.zeros(n), np.zeros((len(self.times), len(g))), [], [], []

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
            for _ in range(ROUNDS):
                theta, _, pg, shed = dispatch(self.buses, br, g, load+loss, ready)
                pg = np.where(pg < powerflow.RUNNING_MW, 0.0, pg)
                pg, v, qg, flow, done = balance(pg, np.exp(1j*(theta-theta[slack])), load, ready, time)
                half = np.maximum((flow[0]+flow[1]).real, 0)/2
                loss = np.bincount(ends[0], half, n)+np.bincount(ends[1], half, n)
                if done:
                    break
            else:
                raise RuntimeError(f"the generators of {time} cannot supply its load and losses")
            self.schedule[h] = pg
            volts.append(v)
            vars_.append(qg)
            rows.append((time, load.sum(), pg.sum(), loss.sum(), shed, np.abs(v).min(), np.abs(v).max(),
                         int(((np.abs(v) < VMIN) | (np.abs(v) > VMAX)).sum()),
                         int((np.maximum(np.abs(flow[0]), np.abs(flow[1])) > br.rate_MVA+1).sum()),
                         int(((cap > 0) & ((qg > QMAX*cap+1) | (qg < -QMIN*cap-1))).sum())))
        self.hours = pd.DataFrame(rows, columns=["timestamp", "load_MW", "generation_MW", "losses_MW", "shed_MW", "Vm_min_pu",
                                                 "Vm_max_pu", "buses_outside_voltage_limits", "branches_over_rating", "buses_over_MVAr_limit"]).set_index("timestamp")
        base = self.times.get_loc(self.solved)
        part = np.where(g.tech.isin(STORAGE), 0, g.Pmax_MW)/np.maximum(cap[bus], 1e-9)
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
        gen = [(r.bus, r.Pg_MW, r.Qg_MVAr, QMAX*r.Pmax_MW, -QMIN*r.Pmax_MW, b.Vm_pu[r.bus], 100, int(s), r.Pmax_MW, 0)+(0,)*11
               for r, s in zip(g.itertuples(), on)]
        branch = [(r.from_bus, r.to_bus, r.r_pu, r.x_pu, r.b_pu, r.rate_MVA, r.rate_MVA, r.rate_MVA, 0, 0, 1, -360, 360)
                  for r in self.branches.itertuples()]
        cost = [(2, 0, 0, 3, CURVATURE*r.cost/(2*r.Pmax_MW), r.cost, 0) for r in g.itertuples()]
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
    cap = g[on].groupby("bus").Pmax_MW.sum()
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
    Va {r.Va_deg:.4f} deg;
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
    for i, p in cap.items():
        player = "" if i-1 == study.slack else f"""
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
    Qmax {QMAX*p:.4f} MVAr;
    Qmin {-QMIN*p:.4f} MVAr;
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
    name "branch_{k+1}";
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
        out[f"bus_{i}.csv"] = "timestamp,S[MVA]\n"+"".join(f"{t},{x:.4f}+{x*q:.4f}j\n" for t, x in zip(label, p))
    g = study.generators
    for i in g.bus[~g.tech.isin(STORAGE)].unique():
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


def save(month, root=ROOT, name=None, *, buses=BUSES, storage=False, overwrite=False, study=None):
    """Save a month of 2018 as an Arras project

    Arguments
    ---------

      - `month`: 1 to 12

      - `root`: folder of the projects (default `~/arras-projects`)

      - `name`: project name (default `east_2018_MM`)

      - `buses`: number of buses of the reduced network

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

      - `ValueError`: bad `month`, `buses`, or `name`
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
    study = study or Study(month, buses)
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
    study.generators.assign(gen_i=range(1, len(study.generators)+1)).round(3).set_index("gen_i").to_csv(
        os.path.join(data, f"{stem}_generators.csv"))
    shutil.copy(os.path.join(os.path.dirname(__file__), "README.md"), os.path.join(data, "README.md"))
    write(".", "arras-project.json", json.dumps(record(name, study, f"{stem}.py"), indent=2)+"\n")
    return path
