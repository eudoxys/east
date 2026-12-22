"""Write the model as a PYPOWER case

The case opens in `pptools` and runs in `pypower`. Coordinates are in
`geodata`, with the columns `BUS_I LAT LON` and those named in `geotags`.
"""

import numpy as np

from geohash import geohash

from east.powerflow import QMAX, QMIN


def _table(name, header, rows):
    body = ",\n".join("        ["+", ".join(f"{x:.8g}" for x in r)+"]" for r in rows)
    return f'\n    # {header}\n    ppc["{name}"] = array([\n{body},\n    ])\n'


def _quote(x):
    return '"'+str(x).replace("\\", "/").replace('"', "'")+'"'


def write_case(path, name, note, buses, branches, gens, load, result, factor):
    """Write a solved operating point (see `east.powerflow.compensate`)

    Units that are off have status 0; set it to 1 to let an optimal power flow
    commit them.
    """
    # pylint: disable=too-many-arguments,too-many-positional-arguments,too-many-locals
    q = np.tan(np.arccos(factor))
    vm, va = np.abs(result["V"]), np.degrees(np.angle(result["V"]))
    on = result["pg"] > 0
    types = np.where(buses.index.isin(gens.bus[on]), 2, 1)
    types[result["slack"]] = 3
    area = {s: i+1 for i, s in enumerate(sorted(buses.ST.unique()))}
    bus = [(b, t, p, p*q, 0, sh, area[s], v, a, kv, 1, 1.1, 0.9) for b, t, p, sh, v, a, kv, s in
           zip(buses.index, types, load, result["shunt"], vm, va, buses.base_kV, buses.ST)]
    i = gens.bus.values-1
    cap = gens.Pmax_MW.values
    share = np.where(on, cap, 0)/np.maximum(np.bincount(i, np.where(on, cap, 0), len(buses))[i], 1e-9)
    gen = [(b, p, g, QMAX*m, -QMIN*m, v, 100, s, m, 0)+(0,)*11 for b, p, g, m, v, s in
           zip(gens.bus, result["pg"], result["qg"][i]*share, cap, vm[i], on.astype(int))]
    branch = [(f, t, r, x, b, m, m, m, int(k == "transformer"), 0, 1, -360, 360) for f, t, r, x, b, m, k in
              branches[["from_bus", "to_bus", "r_pu", "x_pu", "b_pu", "rate_MVA", "type"]].itertuples(index=False)]
    cost = [(2, 0, 0, 3, 0, c, 0) for c in gens.cost]
    gen_gw = np.bincount(i, cap, len(buses))/1e3
    geo = ",\n".join(
        f"        [{b}, {la:.5f}, {lo:.5f}, {_quote(geohash(la, lo))}, {_quote(n)}, {g:.5g}, {p/1e3:.5g}, {int(c)}, {_quote(k)}]"
        for b, la, lo, n, g, p, c, k in
        zip(buses.index, buses.lat, buses.lon, buses.name, gen_gw, load, buses.fips, buses.kind))
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(f'"""PYPOWER case {name}\n\n{note}\n"""\n\nfrom numpy import array\n\n\ndef {name}():\n'
                 f'    """Power flow data for {len(bus)} bus, {len(gen)} generator case.\n\n    @return: PYPOWER case dict\n    """\n'
                 '    ppc = {"version": "2"}\n    ppc["baseMVA"] = 100.0\n')
        fh.write(_table("bus", "bus_i type Pd Qd Gs Bs area Vm Va baseKV zone Vmax Vmin", bus))
        fh.write(_table("gen", "bus Pg Qg Qmax Qmin Vg mBase status Pmax Pmin Pc1..apf", gen))
        fh.write(_table("branch", "fbus tbus r x b rateA rateB rateC ratio angle status angmin angmax", branch))
        fh.write(_table("gencost", "model startup shutdown n c2 c1 c0", cost))
        fh.write(f'\n    ppc["geodata"] = [\n{geo},\n    ]\n'
                 '    ppc["geotags"] = ["GEOHASH", "NAME", "GEN", "LOAD", "COUNTY", "KIND"]\n    return ppc\n')
