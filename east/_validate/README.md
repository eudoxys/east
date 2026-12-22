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
