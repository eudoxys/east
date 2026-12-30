# MANIFEST

Map of the `eudoxys/east` repository. Every tracked file is covered by
one row or glob below; check with `python .github/check_manifest.py`.
Update this file in the same PR that adds, moves, or deletes a file.

## Start here

1. `CLAUDE.md` — conventions and working rules
2. `DESIGN.md` — agreed design, decisions, assumptions
3. `east/__init__.py` — package docs and public API
4. `east/model.py` — the model and the order its parts run in

## Task index

- Change line or transformer constants: `east/network.py` (`LINE`, `XFMR_*`); `DESIGN.md` assumptions table
- Change how plants or loads are placed: `east/attach.py`; `east/_test/test_network.py`; `DESIGN.md` decisions 8–10c
- Change the dispatch: `east/dispatch.py`; `east/_test/test_powerflow.py`
- Change the AC solution or shunts: `east/powerflow.py`; `east/_test/test_powerflow.py`
- Change an output column: `east/model.py`, `east/__init__.py` Data section, `DESIGN.md`
- Remove the load corrections: `east/demand.py`, `DESIGN.md`, `TODO.md`
- Release: `pyproject.toml` version; see `RELEASE.md` and the eudoxys-package skill checklist

## Package

| Path | Purpose | Notes |
|---|---|---|
| `east/__init__.py` | package docs, re-exports | pdoc landing page |
| `east/cli.py` | CLI `main()` | entry point `east`; tested by `_test/test_cli.py` |
| `east/model.py` | `Model`: build, solve, summarize, write | not covered by the fast tests; run `east build` |
| `east/catalog.py` | catalog tables, line geometry, counties | downloads through `cache` |
| `east/network.py` | nodes, lines, voltage levels, transformers | tested by `_test/test_network.py` |
| `east/demand.py` | hourly county loads with corrections | slow on an empty cache; name matching tested by `_test/test_network.py` |
| `east/attach.py` | plants and county load shares | tested by `_test/test_network.py` |
| `east/dispatch.py` | least-cost DC dispatch | tested by `_test/test_powerflow.py` |
| `east/powerflow.py` | AC power flow, reactive compensation | tested by `_test/test_powerflow.py` |
| `east/arras.py` | Arras project of a month: high-voltage network, hourly dispatch, CVXOPF and QSTS models | tested by `_test/test_arras.py` |
| `east/README.md` | how the model was made, from the original sources | copied into each project; packaged |
| `east/case.py` | PYPOWER case file | tested by `_test/test_powerflow.py` |

## Tests and validation

| Path | Purpose | Notes |
|---|---|---|
| `east/_test/README.md` | how to run tests | |
| `east/_test/conftest.py` | cache location from env | |
| `east/_test/test_*.py` | tests | synthetic, no network, seconds |
| `east/_validate/README.md` | checks made on the full model, results | run by hand |

## Data

| Path | Purpose | Notes |
|---|---|---|
| `east/data/README.md` | source of the county boundaries | |
| `east/data/LICENSE.md` | license of the county boundaries | |
| `east/data/counties-10m.json` | county polygons (TopoJSON) | source file, 842 kB; don't read |

## Repository

| Path | Purpose | Notes |
|---|---|---|
| `README.md` | user overview | |
| `CLAUDE.md` | assistant guidance | |
| `DESIGN.md` | package design | |
| `MANIFEST.md` | this file | |
| `CONTRIBUTING.md` | contributor guide | approved-issue rule |
| `RELEASE.md` | release process | |
| `TODO.md` | roadmap | |
| `pyproject.toml` | packaging | version here |
| `requirements.txt` | dependencies | |
| `Makefile` | `make docs` | |
| `LICENSE` | MIT | |
| `COPYRIGHT.md` | copyright notice | |
| `.gitignore` | | |
| `.gitattributes` | | |
| `east/.gitignore` | generated-output ignores | |
| `.github/workflows/*.yaml` | CI: tests, docs, approved-issue check, issue assignment | |
| `.github/check_manifest.py` | checks this file | |

## Don't read

`docs/` (generated), `.venv/`, caches, `east/data/counties-10m.json`.
