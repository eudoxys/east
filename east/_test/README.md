Testing
-------

From the repository root:

	python3 -m venv .venv
	. .venv/bin/activate
	python3 -m pip install --upgrade pip
	pip install -e . pytest
	pytest

No credentials or downloads are needed, and the tests take a few seconds.

Environment variables:

  - `EAST_CACHEDIR`: cache folder (default: the `cache` package default)

test_cli.py
-----------

The package imports and reports a version, and the CLI handles `--help`,
`--version`, and an unknown command.

test_network.py
---------------

On small made-up line tables: naming of line ends, missing voltages, parallel
circuits, taps, voltage levels and transformers, county load shares, and the
matching of Census and `fips` county names.

test_powerflow.py
-----------------

On a four-bus ring: the dispatch, load shedding, the AC power flow with
compensation (power balance, voltage band, MVAr limits), and the case file.

test_arras.py
-------------

On three 345 kV substations, each with a 138 kV one, for six hours and with no EIA downloads: the
reduction, the hourly dispatch, both models and their time series, and the
rules for project names and existing projects.
