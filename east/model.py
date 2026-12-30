"""Build the Eastern Interconnection model

Examples
--------

    from east import Model
    model = Model()
    print(model.summary())
    model.write("east_2018")

The first run downloads the catalogs and the county loads. After that a build
takes about five minutes, most of it in the DC dispatch.
"""

import logging
import os

import numpy as np
import pandas as pd

from east import attach, powerflow
from east.case import write_case
from east.demand import counties, demand
from east.dispatch import available, dispatch_with_losses
from east.network import network, split_voltages

NOTE = """Eastern Interconnection model (https://www.eudoxys.com/east) at {time}.
Loads: eudoxys/loads 2018. Generation: least-cost DC dispatch, with losses
shared among running units. Line, transformer, cost, and power factor data are
typical values. Shunts (Bs) are sized by the model, not taken from a catalog."""

_logger = logging.getLogger(__file__)


def assemble():
    """Network, plants, county loads, and load shares, before any solution

    Returns
    -------

      - `dict`: `nodes`, `buses`, `branches`, `generators` (each with its
        `bus`), `shares` (of county loads at buses), `hourly` (2018 load of
        each county in the model, MW), and `excluded` (Texas counties whose
        load is taken to be on ERCOT)
    """
    table = counties()
    nodes, lines, plants, outside = network(table)
    buses, branches = split_voltages(nodes, lines)
    gens = attach.generators(attach.drop_ercot(plants, nodes, outside), nodes)
    gens = attach.to_voltage(gens, buses).reset_index(drop=True)
    east = table[table.SYSTEM == "EAST"]
    excluded = east.loc[attach.ercot_counties(nodes, outside, east), ["ST", "COUNTY"]]
    hourly = demand().drop(columns=excluded.index)
    shares = attach.load_shares(buses, east.drop(excluded.index), hourly.max())
    return {"nodes": nodes, "buses": buses, "branches": branches, "generators": gens,
            "shares": shares, "hourly": hourly, "excluded": excluded}


class Model:
    """Solved model of the Eastern Interconnection for one hour of 2018

    Attributes
    ----------

      - `buses`: one row per bus: `node` (substation), `name`, `kind`
        (`substation` or `junction`), `lat`, `lon`, `fips`, `base_kV`,
        `load_MW`, `shunt_MVAr` (at 1 pu, positive for capacitors), `Vm_pu`,
        and `Va_deg`

      - `branches`: one row per line or transformer (`type`): `r_pu`, `x_pu`,
        `b_pu` (100 MVA base), `rate_MVA`, `flow_MW`, and `loading`

      - `generators`: one row per plant: `Pmax_MW`, `bus`, and `Pg_MW`

      - `shares`: share of each county's load at each bus

      - `excluded`: Texas counties whose load is taken to be on ERCOT
    """
    FACTOR = 0.98
    """Load power factor (ASSUMPTION)"""

    SOLAR = None
    """Solar output as a fraction of capacity (default 0 when the sun is down
    at 90 W, else the catalog capacity factor)"""

    def __init__(self, time=None):
        """Build and solve the model

        Arguments
        ---------

          - `time`: UTC hour of 2018, e.g., `"2018-07-02 20:00"` (default is
            the hour of the highest total load)

        Exceptions
        ----------

          - `RuntimeError`: the dispatch or the AC power flow has no solution
        """
        parts = assemble()
        self.buses, self.branches, self.generators = parts["buses"], parts["branches"], parts["generators"]
        self.shares, self.excluded, hourly = parts["shares"], parts["excluded"], parts["hourly"]
        self.time = hourly.sum(axis=1).idxmax() if time is None else pd.Timestamp(time, tz="UTC")
        load = (self.shares.fips.map(hourly.loc[self.time])*self.shares.share).groupby(self.shares.bus).sum()
        load = load.reindex(self.buses.index).fillna(0).values
        ready = available(self.generators, self.solar())
        theta, _, pg, shed, _ = dispatch_with_losses(self.buses, self.branches, self.generators, load, ready)
        _logger.debug(f"dispatch done, {shed=:.2f} MW")
        self.shed_MW = shed
        slack = int(np.bincount(self.generators.bus.values-1, pg).argmax())  # the largest running plant
        self.result = powerflow.compensate(self.buses, self.branches, self.generators, load, pg, ready,
                                           theta-theta[slack], slack, factor=self.FACTOR)
        self.load = load
        v, r = self.result["V"], self.result
        self.buses = self.buses.assign(load_MW=load, shunt_MVAr=r["shunt"], Vm_pu=np.abs(v), Va_deg=np.degrees(np.angle(v)))
        mva = np.maximum(np.abs(r["s_from"]), np.abs(r["s_to"]))
        self.branches = self.branches.assign(flow_MW=r["s_from"].real, loading=mva/self.branches.rate_MVA)
        self.generators = self.generators.assign(Pg_MW=r["pg"])

    def solar(self):
        """Solar output (fraction of capacity) at the model hour"""
        if self.SOLAR is not None:
            return self.SOLAR
        t = self.time
        decl = np.radians(23.45*np.sin(np.radians(360*(284+t.dayofyear)/365)))
        hour = np.radians(15*(t.hour+0.5-12)-90)
        lat = np.radians(38)
        up = np.sin(lat)*np.sin(decl)+np.cos(lat)*np.cos(decl)*np.cos(hour) > 0
        return float(self.generators.CAP_FACTOR[self.generators.group == "solar"].clip(0, 1).mean()) if up else 0.0

    def summary(self):
        """Size and operating point of the model"""
        head = pd.Series({"time": self.time, "nodes": self.buses.node.nunique(), "buses": len(self.buses),
                          "lines": int((self.branches.type == "line").sum()),
                          "transformers": int((self.branches.type == "transformer").sum()),
                          "generators": len(self.generators), "capacity_GW": self.generators.Pmax_MW.sum()/1e3,
                          "shed_MW": self.shed_MW})
        return pd.concat([head, powerflow.summary(self.result, self.branches, self.load)])

    def write(self, folder):
        """Write the PYPOWER case `east_2018.py` and the model tables to a folder"""
        os.makedirs(folder, exist_ok=True)
        write_case(os.path.join(folder, "east_2018.py"), "east_2018", NOTE.format(time=self.time), self.buses,
                   self.branches, self.generators, self.load, self.result, self.FACTOR)
        rnd = {"lat": 5, "lon": 5, "load_MW": 4, "Vm_pu": 5, "Va_deg": 4}
        self.buses.round(rnd).to_csv(os.path.join(folder, "buses.csv"))
        self.branches.round({"r_pu": 8, "x_pu": 8, "b_pu": 8, "km": 3, "flow_MW": 2, "loading": 3}).to_csv(
            os.path.join(folder, "branches.csv"), index=False)
        keep = ["PLANT_CODE", "NAME", "STATE", "STATUS", "PRIM_FUEL", "group", "Pmax_MW", "CAP_FACTOR", "cost", "bus",
                "bus_how", "bus_km", "LATITUDE", "LONGITUDE", "fips", "Pg_MW"]
        self.generators[keep].round({"CAP_FACTOR": 4, "bus_km": 2, "Pg_MW": 3}).to_csv(
            os.path.join(folder, "generators.csv"), index=False)
        self.shares.round({"share": 8, "km": 1}).to_csv(os.path.join(folder, "load_shares.csv"), index=False)
        self.excluded.to_csv(os.path.join(folder, "ercot_counties.csv"))
