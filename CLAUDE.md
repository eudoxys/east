# CLAUDE.md

Guidance for Claude when working in the `eudoxys/east` repository.
General Eudoxys package conventions are in the `eudoxys-package` skill
([eudoxys/claude](https://github.com/eudoxys/claude)); this file records only
what is specific to this package.

## What this is

A substation-level model of the Eastern Interconnection for 2018 (Python 3.12,
alpha), built from the Eudoxys infrastructure catalogs and `loads`, with an AC
power flow solution and a PYPOWER case.

- Docs site: https://www.eudoxys.com/east (pdoc from docstrings)
- Maintainer: David P. Chassin
- CLI entry point: `east` -> `east.cli:main`

## Where things are

- `MANIFEST.md`: map of every file, a task index, and what not to read.
  Read it first instead of listing folders.
- `DESIGN.md`: agreed design, numbered decisions, and assumptions. Follow its
  decisions; ask before departing from one.

Sibling Eudoxys dependencies: `cache` (catalog downloads), `fips` (county
index and `SYSTEM`), `loads` (county loads), `geohash` (case `geodata`), `eia`
and `generation` (hourly wind, solar, and hydro of Arras projects).

## Core conventions

- Bus and node numbers start at 1 and are positions in their table, so
  `bus-1` indexes an array. Keep tables in that order.
- Power is in MW and MVAr; impedance is per unit on 100 MVA. Shunts are MVAr
  at 1 pu, positive for capacitors.
- Values that are not in a catalog are module constants marked ASSUMPTION and
  listed in `DESIGN.md`. Never present one as data.
- The dispatch solves angles in units of 1e-4 rad. Without that scaling the
  solver reports the problem as infeasible, because very short lines have tiny
  reactances.

## Build, test, docs

```bash
python3.12 -m venv .venv && . .venv/bin/activate
pip install --upgrade pip && pip install -e . pytest
pytest
make docs
```

The tests are synthetic, need no network, and take a few seconds. A full build
(`east build`) downloads the catalogs (about 40 MB) and county loads, and is
slow the first time (see README).

## Known rough edges (don't "fix" silently; mention or ask)

- `east.demand.corrected` works around eudoxys/loads#89. Remove it when `loads`
  and its archived files are corrected. (`loads` is corrected since 2026-12-27;
  the change of version is pending because it also adds loads.)
- The AC power flow needs the angles stored in the case as its starting point.
  From a flat start PYPOWER fails, and other solvers can reach another solution.

## Working rules

- Don't commit model output or downloaded catalogs.
- `east/README.md` is the record of the sources and steps, with counts. Update it
  when a source, a step, or a count changes.
- When a column, constant, or decision changes, update the docstrings,
  `README.md`, and `DESIGN.md`.
- Update `MANIFEST.md` when adding, moving, or deleting files.
