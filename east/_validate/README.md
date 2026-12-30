Validation
----------

No comparison with independent data has been made yet: the flows, voltages,
and dispatch have not been checked against measurements or published models.
There is no pass/fail threshold. The checks below show only that the model is
consistent.

## Written case solves in PYPOWER

Does the written case give the model's solution in another program?

### Procedure

1. Build an hour, e.g., `east build -t "2018-04-15 08:00" -o light`.
2. Load `east_2018.py` and run `pypower.api.runpf` from the stored voltages.
3. Compare voltages and branch flows with `buses.csv` and `branches.csv`, and
   generator output with its limits.

### Results

2026-12-22, `pypower` 5.1.21. All three converge. The largest differences are
0.00001 pu and 0.01 MW, no running generator is outside its MW or MVAr limits,
no load is shed, and every bus is within 0.95 to 1.05 pu.

| | winter peak | summer | light load |
|---|---|---|---|
| hour (UTC) | 2018-01-02 12:00 | 2018-06-29 21:00 | 2018-04-15 08:00 |
| load, GW | 543.2 | 457.7 | 216.4 |
| losses, GW | 16.3 | 10.7 | 7.0 |
| voltage, pu | 0.951–1.008 | 0.953–1.014 | 0.951–1.021 |
| capacitors, GVAr | 209 | 144 | 56 |
| reactors, GVAr | 25 | 31 | 34 |
| branches over rating, of 37,261 | 667 | 301 | 52 |

### Known gaps

- Only these three hours have been built.
- Shunts are sized separately for each hour, so the network is not the same
  equipment in different hours.
- At the winter peak, 98 branches are above 150% of their assumed rating. The
  highest are mostly short ties at power plants.
- From a flat start, PYPOWER does not converge.

## County loads

`demand(refresh=True)` was compared with an independent earlier calculation that
used `loads.Residential` with corrected housing units. The hourly loads of all
2,502 counties agree to 0.0002 MW.

## Size that Arras Energy can study

How large can a network be for CVXOPF and QSTS of a month?

2026-12-29, Arras Energy 26.0.0, cvxopf 0.1.0, two processors, 15 GB of memory.
The full network of 29,915 buses:

- One hour of `CVXOPF-DC` ran out of memory.
- A QSTS run had not started its first step after 10 minutes.
- Reading a case takes about 45 MB per hour of time series, or 35 GB for a month.

## High-voltage network

Do the flows on the lines of 345 kV and above agree with the full model?

### Procedure

1. Build the three hours above. Move the load and generation of each bus to the
   bus that stands for it (`east.arras.backbone`).
2. Solve a DC power flow of the high-voltage network with these injections.
3. Compare the flows of its 1,924 real lines and transformers.

### Results

2026-12-30. The error is the sum of absolute differences over the sum of absolute
flows.

| Equivalents | number | | winter peak | summer | light load |
|---|---|---|---|---|---|
| only those that join parts | 40 | correlation | 0.912 | 0.905 | 0.921 |
| | | error | 45% | 53% | 49% |
| **share of 1/3 or more (default)** | 150 | correlation | 0.951 | 0.953 | 0.966 |
| | | error | 31% | 36% | 33% |
| all | 1,526 | correlation | 0.964 | 0.973 | 0.978 |
| | | error | 24% | 20% | 18% |

**Flows on single lines are therefore indicative only.** Use `--share 0` where
flows matter more than having only real lines.

Moving load to 345 kV and above takes it 20 km (median, weighted by load), up to
70 km for 90% of it, and 307 km at most. 45% of the generating capacity is
already connected there.

## Arras projects

Do both models run, and does QSTS give the solution that `save` found?

### Procedure

1. `east arras -m 1` and `east arras -m 7`.
2. `arras --run east_2018_MM_qsts.glm` in `models`; compare `outputs` with
   `data/east_2018_MM_hours.csv` and the dispatch.
3. Solve the `.py` model with the multistep solvers of Arras PyPower.

### Results

2026-12-30. Both months ran all 744 hours without a failure. Voltages agree
within 0.00001 pu, and generator output within 0.5 MW, the tolerance for losses
left to the reference bus.

| | January | July |
|---|---|---|
| load, GW | 222–543 | 196–455 |
| losses, GW | 5.0–9.4 | 4.4–7.6 |
| voltage, pu | 0.984–1.008 | 0.985–1.003 |
| ratings raised, branches | 10 | 2 |
| branches over their first rating, mean | 17 | 14 |
| buses over their MVAr limits, mean | 204 | 213 |

| CVXOPF solver | hours | January | July | memory |
|---|---|---|---|---|
| `CVXOPF-AC` | 1 | solved, 30 s | solved, 22 s | 4 GB |
| `CVXOPF-SOCP` | 1 | solved, 9 s | solved, 7 s | 3 GB |
| `CVXOPF-DC` | 24 | solved, 29 s | solved, 26 s | 3 GB |
| `CVXOPF-DC` | 72 | solved, 91 s | solved, 86 s | 7.5 GB |

The SOCP relaxation is not exact, so its voltages are not a power flow solution.

Before the ratings were raised, `CVXOPF-DC` had no solution for 72 hours. Before
the players held starting angles, QSTS failed at January 28 10:00.

In each of the other ten months, about 17 hours, including the six of highest and
three of lowest load, were dispatched and solved, with voltages from 0.948 to
1.018 pu.

QSTS on the `.py` model, which solves an AC optimal power flow in each hour,
stops at the first hour that PYPOWER fails to solve. On the earlier 500-bus
network, PYPOWER failed in 18 of 21 hours tried; this one was not tried.

### Known gaps

- The hourly dispatch has not been compared with generation in 2018.
- About 200 of 1,520 buses need more reactive power than their generators and
  support have. The power flow does not enforce these limits.
- The load rises by about 100 GW at 05:00 UTC on January 1, probably because
  the hours before it are filled from the end of December.
- Storage in service has not been tested in a multistep run.
- `loss` and `current` of the branches in Arras Energy 26.0.0 are not in MW and A
  (in a trial run the losses of July 1 00:00 added up to 6.86, and not to 7,787 MW), so they are not
  recorded.
