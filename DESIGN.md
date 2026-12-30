# eudoxys/east — package design (draft 3)

Status: design agreed, 2026-12-22; decisions 3, 9b, 10b, 10c, 11, and 12
revised or added for AC power flow, 2026-12-22; decisions 13 to 18 added for
Arras projects, 2026-12-29 and 30 (to be reviewed)

## Purpose

`east` provides a substation-level transmission model of the US part of the
Eastern Interconnection: nodes, aggregated power lines, transformers,
generators, and county loads assigned to buses, with an AC power flow solution
for any hour of 2018. Coverage: the 2,502 counties that `fips` labels `EAST`,
less the Texas counties found to be on ERCOT (decision 10b). Excluded: WECC,
ERCOT, Canada, and lines below 100 kV.

## Decisions settled

| # | Decision |
|---|---|
| 1 | Nodes are the substations named at the line ends of `powerlines`. `substations.csv` cannot supply them: its 1,000 rows are all in California. |
| 2 | Lines of 100 kV and above are kept. A missing voltage is taken from the voltage class and neighboring lines; lines with no usable voltage are left out. |
| 3 | A substation is one node with one bus per voltage. Voltages within 10% share a bus. Adjacent voltages are joined by one equivalent transformer, rated at the smaller of the line capacities on its two sides (at least 100 MVA). Revised 2026-12-22: was one bus per substation without transformers; AC power flow needs them. |
| 4 | Taps with two branches are joined in series and dead-end taps dropped. Points where three or more lines meet with no substation stay as `junction` nodes, without load or generation. |
| 5 | One line per node pair and voltage; parallel circuits are combined. |
| 6 | Only the largest connected network is kept. |
| 7 | AC lines that cross the `fips` interconnection boundary, and DC lines, are left out. |
| 8 | Generators are the `powerplants` rows with status OP or SB. `uspvdb` and `uswtdb` cover western states only. Texas plants whose nearest line is not on the network are treated as ERCOT. |
| 9 | A plant connects to the substation its catalog row names if that is within 15 km, else to the nearest substation whose lines can carry it. |
| 9b | At its substation, a plant of 100 MW or more connects to the highest voltage whose lines can carry it, a smaller one to the lowest. |
| 10 | County loads come from `loads.Total`. A county's load is shared among its buses below 300 kV by the capacity of their lines. A county with none is served from the nearest substation. |
| 10b | The load of a Texas county that has transmission lines but no substation on the network is treated as ERCOT load and left out. Added 2026-12-22: 1.3 GW from Smith, Wood, and Van Zandt counties was otherwise served from one 138 kV bus up to 108 km away. |
| 10c | A bus is given at most half the capacity of its lines in county load, at each county's highest load of the year. The excess goes to the nearest substations with room. Added 2026-12-22: the catalog lists one substation in Kings County NY, and the summer load could not cross its lines. It moves 1.5% of the load, in 48 counties, about 83% of it from New York City and Nassau County. |
| 11 | Dispatch is least-cost DC, solved twice so that the second pass includes losses. Overloads and load shedding are allowed at a high price, so that data problems show up as numbers and not as failures. The angle across a branch is limited to 30 degrees. |
| 12 | Reactive compensation is sized by the model: voltage is held at 1 pu everywhere, buses that need little support are released, and the rest get fixed shunts. The final solution holds voltage only at running generators. |
| 13 | An Arras project holds the buses, lines, and transformers at 345 kV and above, because CVXOPF and QSTS cannot run a month on 29,915 buses (measured, see `east/_validate/README.md`). A first version grouped substations into 500 buses. It was replaced on 2026-12-30 because its branches were not real lines. |
| 14 | Lower-voltage load and plants move to the kept bus nearest by reactance along the lines. Equivalents of lower-voltage lines are kept if they join separate parts or would carry a third or more of the power between their ends (150). With only those that join parts (40), flows were worse and an hour of July had no solution; with all 1,526, flows are better but the network is no longer mostly real lines. |
| 15 | Hourly limits of wind, solar, and hydro come from Form 923 energy by plant with the Form 930 hourly shape of its balancing authority. |
| 16 | A project has two models. CVXOPF reads the PYPOWER case with time series. QSTS plays a dispatch found beforehand through an AC power flow, because the AC optimal power flow of PYPOWER failed in 18 of 21 hours tried. |
| 17 | `save` solves the AC power flow of all hours before writing, and fails if one has no solution. Storage is out of service by default, because QSTS does not limit its energy. |
| 18 | Voltage in a project is held by fixed shunts and by adjustable reactive support, sized for the hours of highest and lowest load. With fixed shunts only, the high-voltage network had hours without a solution. |

## Conventions inherited from sibling packages

- Downloads and expensive results go through `cache.Cache`.
- Times are UTC, hour-beginning. Units are in column names.
- PYPOWER cases follow `pptools`, including `geodata` and `geotags`.

## Module layout

```
east/
  model.py       Model(time): builds and solves the model; summary(), write()
  catalog.py     catalog tables, line geometry, county polygons
  network.py     network(county), split_voltages(nodes,branches)
  demand.py      demand(): corrected hourly county loads
  attach.py      generators and county load shares
  dispatch.py    least-cost DC dispatch
  powerflow.py   AC power flow, reactive compensation
  case.py        PYPOWER case file
  arras.py       save(month): high-voltage network, hourly dispatch, Arras project
  cli.py         east build, east arras
  README.md      how the model was made, from the original sources
  data/          county polygons
```

## Assumptions (not in the catalogs)

| Item | Value | Where to change it |
|---|---|---|
| Line impedance and rating | typical values by voltage | `network.LINE` |
| Transformer reactance, X/R | 10% on its rating, 30 | `network.XFMR_X`, `network.XFMR_XR` |
| Marginal cost | typical values by technology | `attach.COST` |
| Largest county load at a bus | half its line capacity | `attach.LOAD_LIMIT` |
| Load power factor | 0.98 | `Model.FACTOR` |
| Generator MVAr limits | +40% / -20% of capacity | `powerflow.QMAX`, `powerflow.QMIN` |
| Wind and hydro output | catalog capacity factor | `dispatch.available` |
| Least share of an equivalent of lower-voltage lines | 1/3 | `arras.SHARE` |
| Angle across an equivalent at its rating | at most 45 degrees | `arras.ANGLE` |
| Rise of marginal cost with output | 20% | `arras.CURVATURE` |
| Discount for output running in the hour before | 5% of marginal cost | `arras.STAY` |
| Storage energy and efficiency | by technology | `arras.STORAGE` |
| Solar output of `Model` | 0 at night, mean catalog capacity factor by day | `Model.SOLAR` |

## Load corrections

Applied in `east.demand` until it is moved to a `loads` version with
eudoxys/loads#89 fixed: housing units are
matched by the full Census name, Connecticut's homes are shared by ResStock's
county counts, and negative net industrial load is set to 0.

## Dependencies and gaps in sibling packages

| need | status |
|---|---|
| catalogs | Eudoxys data archive `infrastructure/` ✔ |
| substation catalog for the East | none; decision 1 |
| correct residential load by county | fixed in `loads` since 2026-12-27 (eudoxys/loads#89); `east.demand` still corrects the older version |
| plant generation | `eia.Form923`, `eia.Form930Fuel` ✔ |
| county interconnection | `fips.Counties` `SYSTEM` ✔, but by whole county |

## Known issues to handle

- The catalog lists few substations and underground lines in New York City and
  Nassau County, so some of their load is served from up to 36 km away.
- Interconnection is assigned by whole county, so some Texas plants, lines,
  and loads may be on the wrong side.
- The `loads` version used excludes data centers and other large loads; later
  versions add them, so the loads will change when it is updated.

There is no pass/fail validation threshold yet.

## Open questions

1. Is there a better source for line ratings, impedances, and transformers?
2. Should junctions be eliminated so that every node is a substation?
3. Should the model be compared with published flows or ratings, and which?
