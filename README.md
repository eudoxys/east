[![Validation](https://github.com/eudoxys/east/actions/workflows/validate.yaml/badge.svg)](https://github.com/eudoxys/east/actions/workflows/validate.yaml)
[![Documentation](https://github.com/eudoxys/east/actions/workflows/deploy-pages.yaml/badge.svg)](https://github.com/eudoxys/east/actions/workflows/deploy-pages.yaml)
[![Coverage](https://img.shields.io/endpoint?url=https%3A%2F%2Fwww.eudoxys.com%2Feast%2Fcoverage%2Fbadge.json)](https://www.eudoxys.com/east/coverage/)

Eastern Interconnection transmission network model

`east` builds a substation-level model of the US part of the Eastern
Interconnection, at 100 kV and above, from the power line and power plant
catalogs of the [Eudoxys data archive](https://github.com/eudoxys/archive) and
the county loads of [`loads`](https://github.com/eudoxys/loads). It finds a
least-cost dispatch for any hour of 2018, solves the AC power flow, and writes
a PYPOWER case that opens in [`pptools`](https://github.com/eudoxys/pptools).

It also saves a month of 2018 as an
[Arras Energy](https://github.com/arras-energy/arras) project, on the real
lines of 345 kV and above, ready for CVXOPF and QSTS.

The catalogs have no impedances, ratings, transformers, or shunts, so the model
uses typical values and sizes its own shunts. See
[DESIGN.md](DESIGN.md) for the assumptions, and
[east/README.md](east/README.md) for how the model was made from the original
data sources.

# Documentation

See https://www.eudoxys.com/east

# Installation

Install using Eudoxys Package Manager:

    pip install --upgrade eudoxys
    epm install east

Install using `pip`:

    pip install git+https://github.com/eudoxys/east

# Maintenance

## Update docs

    make docs

## Run tests

    pip install -e . pytest
    pytest

The tests need no network or credentials and take a few seconds; see
[`east/_test/README.md`](east/_test/README.md).

## Cache build

The first run downloads the catalogs (about 40 MB) and the 2018 loads of about
2,500 counties, and rebuilds 48 of them from ResStock because of
[eudoxys/loads#89](https://github.com/eudoxys/loads/issues/89). This takes 10 to
15 minutes on two processors. To rebuild the loads, run

    python3 -c "from east import demand; demand(refresh=True)"

on Linux. On macOS and Windows, put the call in a script under
`if __name__ == "__main__":`, because it starts other processes.

# Examples

## Command line

Build the model at the hour of the highest load:

    east build -o peak

This takes about five minutes, writes the case and tables to `peak`, and prints

    time                       2018-01-02 12:00:00+00:00
    nodes                                          27825
    buses                                          29915
    lines                                          35171
    transformers                                    2090
    generators                                      6923
    capacity_GW                                 775.1123
    shed_MW                                          0.0
    converged                                       True
    load_GW                                   543.194281
    losses_GW                                  16.313648
    V_min                                       0.951494
    V_max                                       1.008011
    buses_outside_0.95_1.05                            0
    capacitor_GVAr                              209.2822
    reactor_GVAr                                 25.3122
    shunts                                          5652
    branches_over_rating                             667
    time                       2018-06-29 21:00:00+00:00
    nodes                                          27825

Use `-t` for another hour (UTC), e.g.,

    east build -t "2018-06-29 21:00" -o summer

## Arras project

Save July 2018 as the project `~/arras-projects/east_2018_07` and open it:

    east arras --month 7
    ulimit -n 4096
    arras east_2018_07

The first command takes about five minutes. The `ulimit` command is needed on
macOS, because QSTS opens about 2,400 files. The project opens on the CVXOPF
model; the QSTS model is `east_2018_07_qsts.glm`. See `east.arras`.

## Python

    from east import Model
    model = Model()
    print(model.buses[["name","base_kV","load_MW","Vm_pu"]])
    model.write("peak")

## Power flow

The power flow must start from the voltages stored in the case. From a flat
start, PYPOWER does not find the solution.

    import sys
    sys.path.insert(0,"peak")
    from east_2018 import east_2018
    from pypower.api import runpf
    result,success = runpf(east_2018())
