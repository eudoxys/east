"""Eastern Interconnection transmission network model

Syntax
------

    east build [-h] [--version] [-d] [-w] [-t TIME] [-o FOLDER]
    east arras [-h] [--version] [-d] [-w] -m MONTH [-r ROOT] [-n NAME] [-k KV]
               [--share SHARE] [--storage] [--overwrite]

Positional arguments
--------------------

  - `build`: build the model, print its summary, and write its files

  - `arras`: save a month of 2018 as an Arras Energy project, for CVXOPF and
    QSTS (see `east.arras`), and print its path

Optional arguments
------------------

  - `-d|--debug`: enable debug logging and traceback on exceptions

  - `-h|--help`: show this help message and exit

  - `-k|--kv`: lowest voltage of the Arras project, in kV (default 345)

  - `-m|--month`: month of 2018, 1 to 12 (required by `arras`)

  - `-n|--name`: name of the Arras project (default `east_2018_MM`)

  - `-o|--output`: output folder (default `east_2018`)

  - `--overwrite`: replace the models and data of an existing Arras project

  - `-r|--root`: folder of the Arras projects (default `~/arras-projects`)

  - `--share`: least share of an equivalent of lower-voltage lines in the Arras
    project (default 1/3; see `east.arras`)

  - `--storage`: put storage in service in the CVXOPF model

  - `-t|--time`: UTC hour of 2018 (default is the hour of the highest load)

  - `--version`: show the package version and exit

  - `-w|--warning`: enable warning messages from python

Description
-----------

`east` models the US part of the Eastern Interconnection at 100 kV and above,
from the power line and power plant catalogs of the Eudoxys data archive and
the county loads of https://www.eudoxys.com/loads.

How the model was made from the original data sources is described in
[`east/README.md`](https://github.com/eudoxys/east/blob/main/east/README.md).

Given an hour of 2018, `east.model.Model` returns a network with an AC power
flow solution that is expected to satisfy:

  1. **Nodes.** Every node is a substation named by the power line catalog, or
     a junction where three or more lines meet. A node has one bus per voltage,
     joined by transformers. All buses are connected.

  2. **Loads.** The load of every county in the model is assigned to buses in
     full. Junctions have no load and no plants.

  3. **Power balance.** Generation equals load plus losses at every bus, to
     within 1e-6 per unit (100 MVA base).

  4. **Voltage.** Every bus is within 5% of nominal voltage, and every
     generator is within its MVAr limits.

  5. **Repeatability.** The same hour and input data give the same network.
     The dispatch has many near-equal solutions, so branch flows can differ by a
     few MW between solver versions.

What is not promised
--------------------

  - Impedances, ratings, transformers, costs, power factors, and MVAr limits
    are typical values. The catalogs do not have them.

  - Shunts are sized by the model so that voltages hold. They are not a record
    of installed equipment, and they fit the hour they were sized for.

  - Some branches exceed their assumed rating (see `Model.summary`).

  - The dispatch is not historical. Every plant is available, except that wind
    and hydro run at their catalog capacity factor.

  - Some county load is served from outside the county, where the catalog lists
    too few substations to carry it. Most of it is in New York City.

  - Canada, and the ties to it, to WECC, and to ERCOT, are not included.

  - ERCOT and the Eastern Interconnection overlap in Texas, and some plants,
    lines, and loads near the border may be on the wrong side.

Data
----

`Model.write` writes these files:

  - `east_2018.py`: PYPOWER case with the solved operating point. Units that are
    off have status 0.

  - `buses.csv`, `branches.csv`, `generators.csv`: see `east.model.Model`

  - `load_shares.csv`: share of each county's load at each bus

  - `ercot_counties.csv`: Texas counties left out as ERCOT load

Units are in the column names. Impedances are per unit on a 100 MVA base.

```mermaid
flowchart LR
    lines[(powerlines)] --> network
    plants[(powerplants)] --> attach
    fips --> network
    loads --> demand --> attach
    network --> attach --> dispatch[DC dispatch] --> powerflow[AC power flow] --> Model
    Model --> case[PYPOWER case and tables]
    attach --> arras[Arras project of a month]
    eia[(EIA Forms 923 and 930)] --> arras
```

Citation
--------

To cite this dataset or package use the following:

  - Chassin, David P., "Eastern Interconnection transmission network model"
    (2026). URL: https://www.eudoxys.com/east.
"""

try:
    import importlib.metadata
    __version__ = importlib.metadata.version("east")
except Exception: # pylint: disable=broad-exception-caught
    __version__ = "dev"

from east.cli import main
from east.demand import demand
from east.model import Model
