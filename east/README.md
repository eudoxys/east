# How the model was made

This page follows the data from the original sources to the network in
`east.model.Model` and the Arras project written by `east.arras.save`. A copy is
in the `data` folder of each project.

The catalogs give where lines and plants are, how large they are, and what they
connect. They do not give impedances, ratings, transformers, shunts, costs, or
reactive limits. Those are **assumptions**, listed [below](#assumptions).

```mermaid
flowchart TD
    lines[(Power lines)] --> net[1. Network]
    county[(County boundaries)] --> net
    fips[(County interconnection)] --> net
    net --> volt[2. Buses and transformers]
    plants[(Power plants)] --> gen[3. Generators]
    volt --> gen
    bldg[(ResStock, ComStock, industry, agriculture)] --> load[4. County loads]
    load --> share[5. Loads at buses]
    volt --> share
    gen --> Model[6. Model: one hour, all buses]
    share --> Model
    gen --> red[7. High-voltage network]
    share --> red
    red --> series[8. Hours of the month]
    f923[(EIA Forms 923 and 930)] --> series
    series --> project[9. Arras project]
```

## Original sources

| Data | Original source | Read from | Retrieved |
|---|---|---|---|
| Power lines (94,216 rows) | Transmission line layer of the Homeland Infrastructure Foundation-Level Data (HIFLD)[^1]. Rows are dated up to June 2022 | `infrastructure/powerlines.csv.zip` of the Eudoxys data archive | 2026-12-22 |
| Power plants (13,233 rows) | Power plant layer of HIFLD[^1], compiled mostly from EIA Forms 860 and 923. Rows are dated up to June 2022 | `infrastructure/powerplants.csv.zip` of the archive | 2026-12-22 |
| County boundaries | US Census Bureau 2017 cartographic boundaries, in [us-atlas](https://github.com/topojson/us-atlas) 3.0.0 | `east/data/counties-10m.json` | 2026-12-22 |
| Interconnection of each county | [`fips`](https://www.eudoxys.com/fips) | package | 2026-12-22 |
| Residential loads | [ResStock](https://resstock.nlr.gov/) `resstock_amy2018_release_1`, scaled by Census housing units | [`loads`](https://www.eudoxys.com/loads) | 2026-12-22 |
| Commercial loads | [ComStock](https://comstock.nlr.gov/) `comstock_amy2018_release_1`, scaled by floor area | `loads` | 2026-12-22 |
| Industrial and agricultural loads | [County-Level Industrial Energy Use](https://data.nrel.gov/submissions/97) (2014), as constant loads | `loads` | 2026-12-22 |
| Monthly generation of each plant | [EIA Form 923](https://www.eia.gov/electricity/data/eia923/), 2018 | [`eia`](https://www.eudoxys.com/eia) | when a project is made |
| Hourly generation by fuel | [EIA Form 930](https://www.eia.gov/electricity/gridmonitor/), from July 2018 | `eia` | when a project is made |

[^1]: The archive does not record where its two catalogs came from. Their columns
    and values are those of the HIFLD layers, so that is taken to be the source.

The archive is `https://eudoxys-archive.s3.us-west-2.amazonaws.com`. Two of its
other catalogs are not used: `substations` lists only California, and the solar
and wind farm catalogs (`uspvdb`, `uswtdb`) cover only western states.

## Building the full model

**1. Network** (`east.network`). The line catalog has 94,216 lines, each with the
names of the substations at its ends.

- Kept: lines of 100 kV and above with both ends in counties that `fips` labels
  `EAST`. Left out: DC lines, lines that are inactive, proposed, or under
  construction, and lines to Canada, the West, and ERCOT.
- A missing voltage is taken from the voltage class, then from neighboring lines.
- Line ends at the same place are one point. Points with the same substation name
  within 2 km are one substation.
- Parallel circuits are combined. Taps between two lines are joined through, and
  dead-end taps dropped.
- The largest connected network is kept: 20,445 substations and 7,380
  junctions, where three or more lines meet with no substation in the catalog.

**2. Buses and transformers** (`east.network.split_voltages`). Each substation or
junction has one bus per voltage, joined by transformers. The result is 29,915
buses, 35,171 lines, and 2,090 transformers.

**3. Generators** (`east.attach`). Plants in operation or on standby in the same
counties are kept: 6,923 plants, 775 GW. Capacity is the summer capacity, or the
operating capacity if there is none. A plant connects to the substation its row
names if that is within 15 km (1,439 plants), else to the nearest one that can
carry it.

| Technology | Plants | GW | | Technology | Plants | GW |
|---|---|---|---|---|---|---|
| gas combined cycle | 345 | 207.8 | | gas steam | 139 | 29.5 |
| coal | 230 | 182.0 | | solar | 2,732 | 20.3 |
| gas turbine | 671 | 106.7 | | oil | 691 | 19.0 |
| nuclear | 51 | 85.6 | | biomass | 474 | 10.5 |
| wind | 740 | 65.1 | | other | 45 | 2.3 |
| hydro (with pumped storage) | 746 | 45.8 | | battery | 59 | 0.5 |

**4. County loads** (`east.demand`). `loads.Total` gives the hourly 2018 load of
each county. Three corrections are made for errors of the `loads` version used,
commit `f0b38b1` ([eudoxys/loads#89](https://github.com/eudoxys/loads/issues/89)):

- Homes were counted for the wrong county where one name begins with another. The
  load of these counties is rebuilt from the housing units of the full name.
- Connecticut had no homes, because the Census table does not list its counties.
  The state's homes are shared by the number ResStock has in each.
- Negative net industrial load is set to 0.

The total is 2,602 TWh in 2018, with a peak of 543 GW.

**5. Loads at buses** (`east.attach.load_shares`). The load of a county is shared
among its buses below 300 kV in proportion to the capacity of their lines. No bus
is given more than half the capacity of its lines; the excess goes to the nearest
buses with room.

**Texas.** `fips` assigns whole counties, and some Texas counties are split
between interconnections. Texas plants whose nearest line is not on the network,
and the load of nine Texas counties with lines but no substation on it, are
taken to be in ERCOT and left out.

**6. Solution** (`east.model.Model`). For one hour, a least-cost DC dispatch gives
the output of each plant. Losses are added, shunts are sized to hold voltage, and
an AC power flow is solved.

## Making an Arras project

`east.arras.save(month)` or `east arras --month MONTH` continues from step 5.

**7. High-voltage network.** Arras cannot study a month with 29,915 buses in the
memory of a normal computer, so the project keeps the network at 345 kV and
above, as it is in the full model.

- *Real*: 1,520 buses, 1,894 lines, and 30 transformers.
- *Moved*: the load and plants at lower voltages go to the kept bus that is
  nearest along the lines, by reactance. Plants are combined by bus and
  technology.
- *Equivalents*: 150 branches stand for lower-voltage lines. Of these, 40 join
  parts of the network that would be separate, and 110 would carry a third or
  more of the power between their ends. They are marked `equivalent` in
  `east_2018_MM_branches.csv`.
- *Raised ratings*: a few lines beside large loads could not carry them within
  their assumed rating. It is raised to 1.1 times the highest flow of the month.
  The branch file has both ratings.
- *Reactive support*: generators with no real power at about 750 buses hold
  voltage between the highest and lowest load of the month.

**8. Hours of the month.** All times are UTC, at the beginning of the hour.

- *Load*: the county loads of step 4, at the buses of step 7.
- *Wind, solar, and hydro*: the output of each plant in Form 923 for the month,
  shaped by the hourly output of its balancing authority in Form 930. Form 930
  has fuels only from July 2018. Before that, solar follows the height of the
  sun, and wind and hydro are constant. Plants that are not in Form 923 use the
  capacity factor of the plant catalog. `east.arras.Study.source` records which was
  used for each plant.
- *Other plants*: available at full capacity in every hour.

**9. Two models.** Both have the same network, loads, and limits.

| File in `models` | For | Dispatch |
|---|---|---|
| `east_2018_MM.py` (active) | CVXOPF, one hour or a window of hours | decided by the optimal power flow |
| `east_2018_MM_qsts.glm` | QSTS, one AC power flow per hour | given: least cost in each hour, with losses |

`save` solves the AC power flow of every hour before it writes anything, and
stops with an error if one has no solution.

| File in `data` | Contents |
|---|---|
| `east_2018_MM_players/` | load of each bus and output of its plants, read by the QSTS model |
| `east_2018_MM_dispatch.csv.gz` | the given dispatch by bus and technology (MW) |
| `east_2018_MM_hours.csv` | load, losses, voltage range, and limits exceeded, by hour |
| `east_2018_MM_branches.csv` | type, length, and ends of each branch: real line, transformer, or equivalent |
| `east_2018_MM_busmap.csv` | the bus that stands for each bus of the full model |
| `east_2018_MM_generators.csv` | the generators, by bus and technology |
| `east_2018_MM_geodata.csv` | location, name, balancing authority, and county of each bus |

## Assumptions

| Item | Value | Set in |
|---|---|---|
| Line impedance, charging, and rating | typical values by voltage | `east.network.LINE` |
| Least share of an equivalent | 1/3 | `east.arras.SHARE` |
| Angle across an equivalent at its rating | at most 45 degrees | `east.arras.ANGLE` |
| Transformer reactance, X/R | 10% on its rating, 30 | `east.network` |
| Marginal cost | typical values by technology | `east.attach.COST` |
| Rise of marginal cost with output | 20% | `east.arras.CURVATURE` |
| Discount for output running in the hour before | 5% of marginal cost | `east.arras.STAY` |
| Load power factor | 0.98 | `Model.FACTOR` |
| Generator MVAr limits | +40% and -20% of capacity | `east.powerflow` |
| Shunts of the full model | what the hour needs to hold voltage | `east.powerflow.compensate` |
| Shunts and reactive support of an Arras project | sized for the highest and lowest load of the month | `east.arras.Study` |
| Storage energy and efficiency | by technology; storage is out of service unless asked for | `east.arras.STORAGE` |

## What to be careful about

- **The model has not been compared with measured flows or voltages.** Neither
  has the dispatch: it is least cost with typical costs, not what happened in 2018.
- **The years differ.** Lines and plants are those of the catalogs, dated up to
  2022; loads and renewable output are for 2018. Plants that opened after 2018
  are included, and are not in Form 923 for 2018.
- **Loads have changed since.** `loads` has fixed the errors above and now adds
  data centers and other loads. Rebuilding with a later version gives other
  loads than those described here.
- **New York City** has few substations in the catalog, so some of its load is
  served from up to 36 km away.

The checks that were made are in
[`east/_validate/README.md`](https://github.com/eudoxys/east/blob/main/east/_validate/README.md),
and the reasons for each choice in
[`DESIGN.md`](https://github.com/eudoxys/east/blob/main/DESIGN.md).
