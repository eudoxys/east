"""County loads for the model, from `loads.Total`

`demand` returns the hourly 2018 total electric load (MW, hour-beginning, UTC)
of every county that `fips` labels `EAST`, one column per FIPS code.

Corrections
-----------

These are applied here until `loads` is corrected
(https://github.com/eudoxys/loads/issues/89):

  - `loads.Units` finds counties by name prefix, so some counties get no
    homes, or a neighbor's too. Their residential load is rebuilt from
    ResStock, or rescaled, with the housing units of the full Census name.

  - The Census table has no Connecticut counties. The state's homes are shared
    in proportion to ResStock's number of homes in each county.

  - Net industrial load is negative where plants export power. It is set to 0.

Caveats
-------

  - Large loads such as data centers are not included (see `loads.total`).

  - Once `loads` and its archived files are corrected, remove `corrected`: it
    compares `loads.Units` with the Census table, and cannot tell whether an
    archived file was rebuilt.
"""

import contextlib
import logging
import re
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor

import pandas as pd

from cache import Cache
from fips import Counties
from loads import RESstock, Residential, Total
from loads import units as units_module
from loads.units import Units

YEAR = 2018
"""Year of the loads"""

THREADS = 8
"""Number of counties read at once"""

SECTORS = [f"elec_{x}_MW" for x in Total.SECTORS]

_logger = logging.getLogger(__file__)


def counties():
    """`fips` county table indexed by five-digit FIPS code"""
    data = pd.DataFrame(Counties())
    data["FIPS"] = data.FIPS.astype(str).str.zfill(5)
    return data.set_index("FIPS")


@contextlib.contextmanager
def _quiet():
    """Hide the warning `loads.units` logs for each county read before 2020"""
    logger = units_module._logger  # pylint: disable=protected-access
    level = logger.level
    logger.setLevel(logging.ERROR)
    try:
        yield
    finally:
        logger.setLevel(level)


def census_key(name):
    """(name, is a city) of a Census area such as `.Baltimore city, Maryland`"""
    name = name.lstrip(".").split(",")[0].strip()
    city = name.endswith(" city")  # lower case marks an independent city
    name = re.sub(r"\s+(county|parish|city|planning region)$", "", name, flags=re.I if not city else 0)
    return name.lower(), city


def fips_key(name, kind):
    """The `census_key` of a `fips` county"""
    city = kind == "city"
    return (re.sub(r" City$", "", name) if city else name).lower(), city


def housing_units(table):
    """Housing units used by `loads` and those of the exact Census name

    TABLE is a `fips` county table indexed by FIPS code. `exact` is missing
    where the Census has no such county.
    """
    rows = []
    for state, group in table.groupby("ST"):
        Units(state)  # fills the cache
        census = pd.read_csv(Cache(package="loads", version=0, path=[state, "units.csv.gz"]).pathname, index_col=[0])
        first = census[min(census.columns)]
        exact = {census_key(str(x)): float(v) for x, v in first.items() if str(x).startswith(".")}
        for fips, r in group.iterrows():
            rows.append((fips, float(Units(state, r.COUNTY, YEAR)), exact.get(fips_key(r.COUNTY, r.TYPE))))
    return pd.DataFrame(rows, columns=["fips", "used", "exact"]).set_index("fips").astype(float)


def state_units(state):
    """Total housing units of a state in the first year of the Census table"""
    Units(state)
    census = pd.read_csv(Cache(package="loads", version=0, path=[state, "units.csv.gz"]).pathname, index_col=[0])
    return float(census.loc[[str(x).startswith(".") for x in census.index], min(census.columns)].sum())


def residential(state, county):
    """ResStock residential load (MW) of a county, and ResStock's number of homes

    The same calculation as `loads.Residential`, before it is scaled to the
    actual number of homes.
    """
    columns = [c for k in ("elec_baseload", "elec_cooling", "elec_heating") for c in Residential.COLLECT[k]]
    load, homes = 0.0, 0.0
    for kind in RESstock.BUILDING_TYPES:
        data = RESstock(state, county, kind)
        n = data["units"].max()
        load = load+data[columns].sum(axis=1)/1e6*n
        homes += n
    if load.index.tz is None:
        load.index = load.index.tz_localize("UTC")
    return load, homes


def corrected(table, pool):
    """Rebuilt residential load of some counties, and factors to rescale others by

    ResStock files are slow to parse, so POOL (a process pool) reads them.
    """
    units = housing_units(table)
    group = units.index[units.used == 0]  # `loads` has no load to rescale
    built = dict(zip(group, pool.map(residential, table.ST[group], table.COUNTY[group])))
    homes = pd.Series({f: n for f, (_, n) in built.items()})
    for state in table.ST[units.index[units.exact.isna()]].unique():
        unknown = units.index[units.exact.isna() & (table.ST[units.index] == state).values]
        units.loc[unknown, "exact"] = homes[unknown]/homes[unknown].sum()*state_units(state)
    rebuilt = {f: load*(units.exact[f]/homes[f]) for f, (load, _) in built.items()}
    scaled = units[(units.used > 0) & (units.used != units.exact)]
    return rebuilt, scaled.exact/scaled.used


def demand(refresh=False):
    """Hourly load of the `EAST` counties (MW), one column per FIPS code

    The result is cached. The first run reads about 2,500 files from the
    Eudoxys data archive and rebuilds 48 counties from ResStock, which takes
    10 to 15 minutes on two processors.
    """
    cache = Cache(["county_2018.parquet"], package="east", version=1)
    if not refresh and cache.download():
        try:
            return pd.read_parquet(cache.pathname)
        except Exception as err:  # pylint: disable=broad-exception-caught
            _logger.debug(f"{cache=} {err}")
            cache.delete()
    table = counties()
    table = table[table.SYSTEM == "EAST"]
    with _quiet(), ProcessPoolExecutor() as pool:
        rebuilt, scale = corrected(table, pool)

    def county(fips):
        state, name = table.ST[fips], table.COUNTY[fips]
        data = pd.DataFrame(Total(state, name))[SECTORS]
        if fips in rebuilt:
            data[SECTORS[0]] = rebuilt[fips].reindex(data.index).values
        elif fips in scale.index:
            data[SECTORS[0]] *= scale[fips]
        return data.clip(lower=0).sum(axis=1).astype("float32")

    with ThreadPoolExecutor(THREADS) as pool:
        data = pd.DataFrame(dict(zip(table.index, pool.map(county, table.index))))
    if data.isna().any(axis=None):
        raise ValueError("some county loads are missing")
    data.to_parquet(cache.pathname)
    return data
