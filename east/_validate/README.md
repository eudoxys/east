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

## Reduced network

Do the flows between groups agree with the full model?

### Procedure

1. Build the three hours above and add up the branch flows between each pair of
   groups, and the net injection of each group.
2. Solve a DC power flow of the reduced network with the same injections.
3. Compare the flows of its 1,235 branches.

### Results

2026-12-29, 500 buses. The error is the sum of absolute differences over the sum
of absolute flows.

| | winter peak | summer | light load |
|---|---|---|---|
| correlation | 0.954 | 0.959 | 0.954 |
| error | 33% | 30% | 31% |

A network of 1,000 buses was no better at the winter peak (0.957, before branch
impedance was limited by angle). The remaining
error is mostly from giving each line its typical reactance over the distance
between groups. **Flows on single branches are therefore indicative only.**

## Arras projects

Do both models run, and does QSTS give the solution that `save` found?

### Procedure

1. `east arras -m 1` and `east arras -m 7`.
2. `arras --run east_2018_MM_qsts.glm` in `models`; compare `outputs` with
   `data/east_2018_MM_hours.csv` and the dispatch.
3. Solve the `.py` model with the multistep solvers of Arras PyPower.

### Results

2026-12-29. Both months ran all 744 hours without a failure, in about five
minutes each. Voltages agree within 0.00001 pu, and generator output
within 0.5 MW, the tolerance for losses left to the reference bus.

| | January | July |
|---|---|---|
| load, GW | 222–543 | 196–455 |
| losses, GW | 4.5–16.0 | 5.3–13.7 |
| voltage, pu | 0.851–1.112 | 0.939–1.040 |
| hours with a bus outside 0.9–1.1 pu | 95 (one bus) | 0 |
| branches over rating, mean | 4.9 | 2.8 |
| buses over their MVAr limits, mean | 91 | 76 |

| CVXOPF solver | hours | January | July | memory |
|---|---|---|---|---|
| `CVXOPF-AC` | 1 | solved, 21 s | solved, 46 s, "may be inaccurate" | 2 GB |
| `CVXOPF-SOCP` | 1 | solved, 8 s | solved, 8 s | 2 GB |
| `CVXOPF-DC` | 24 | solved, 22 s | solved, 26 s | 2 GB |
| `CVXOPF-DC` | 168 | solved, 113 s | solved, 108 s | 9 GB |

The SOCP relaxation is not exact, so its voltages are not a power flow solution.

In each of the other ten months, about 30 hours, including the ten of highest and
six of lowest load, were dispatched and solved, with voltages from 0.896 to 1.052 pu.

QSTS on the `.py` model, which solves an AC optimal power flow in each hour,
stops at the first hour that PYPOWER fails to solve. PYPOWER failed in 18 of 21
hours tried.

### Known gaps

- The hourly dispatch has not been compared with generation in 2018.
- Storage in service has not been tested in a multistep run.
- `loss` and `current` of the branches in Arras Energy 26.0.0 are not in MW and A
  (in a trial run the losses of July 1 00:00 added up to 6.86, and not to 7,787 MW), so they are not
  recorded.
