"""Least-cost DC dispatch

The dispatch gives the AC power flow (`east.powerflow`) its starting point. It
is not a market or unit commitment model: every plant is available, and costs
are typical values by technology.
"""

import highspy
import numpy as np
import scipy.sparse as sp

BASE_MVA = 100.0
"""System base (MVA)"""

ANGLE = 1e4
"""Angles are solved in 1/ANGLE rad: very short lines need the scaling"""


def dispatch(buses, branches, gens, load, available, overload=200.0, shed=5000.0, max_angle=30.0):
    """Least-cost DC dispatch with priced overloads and shedding ($/MWh)

    A branch is limited by its rating or by MAX_ANGLE degrees across it, which
    keeps long lines within what an AC network can transfer.
    """
    # pylint: disable=too-many-locals
    n, m, g = len(buses), len(branches), len(gens)
    f, t, rate = branches.from_bus.values-1, branches.to_bus.values-1, np.minimum(branches.rate_MVA, BASE_MVA*np.radians(max_angle)/branches.x_pu).values
    hot = np.flatnonzero(load > 1e-3)
    q = len(hot)
    inc = sp.csr_matrix((np.r_[np.ones(m), -np.ones(m)], (np.tile(np.arange(m), 2), np.r_[f, t])), (m, n))
    cg = sp.csr_matrix((np.ones(g), (gens.bus.values-1, np.arange(g))), (n, g))
    cs = sp.csr_matrix((np.ones(q), (hot, np.arange(q))), (n, q))
    d = sp.diags(branches.x_pu.values/BASE_MVA*ANGLE)
    mat = sp.vstack([sp.hstack([inc, -d, -d, d, sp.csr_matrix((m, g+q))]),
                     sp.hstack([sp.csr_matrix((n, n)), -inc.T, -inc.T, inc.T, cg, cs])]).tocsc()
    rhs = np.r_[np.zeros(m), np.where(load > 1e-3, load, 0)]
    inf = highspy.kHighsInf
    lo = np.r_[np.full(n, -inf), -rate, np.zeros(2*m+g+q)]
    up = np.r_[np.full(n, inf), rate, np.full(2*m, inf), available, load[hot]]
    lo[0] = up[0] = 0
    lp = highspy.HighsLp()
    lp.num_row_, lp.num_col_ = mat.shape
    lp.col_cost_ = np.r_[np.zeros(n+m), np.full(2*m, overload), gens.cost.values.astype(float), np.full(q, shed)]
    lp.col_lower_, lp.col_upper_, lp.row_lower_, lp.row_upper_ = lo, up, rhs, rhs
    lp.a_matrix_.format_ = highspy.MatrixFormat.kColwise
    lp.a_matrix_.start_, lp.a_matrix_.index_, lp.a_matrix_.value_ = mat.indptr, mat.indices, mat.data
    h = highspy.Highs()
    for k, v in (("output_flag", False), ("solver", "ipm"), ("run_crossover", "off")):
        h.setOptionValue(k, v)
    h.passModel(lp)
    h.run()
    status = h.modelStatusToString(h.getModelStatus())
    if status != "Optimal":
        raise RuntimeError(f"dispatch is {status}")
    th, fl, up_, dn, pg, sh = np.split(np.array(h.getSolution().col_value), np.cumsum([n, m, m, m, g]))
    return th/ANGLE, fl+up_-dn, pg, sh.sum()


def dispatch_with_losses(buses, branches, gens, load, avail, **options):
    """`dispatch` repeated once with the line losses of the first pass added to load"""
    _, flow, _, _ = dispatch(buses, branches, gens, load, avail, **options)
    half = 0.5*branches.r_pu.values*flow**2/BASE_MVA
    n = len(buses)
    loss = np.bincount(branches.from_bus.values-1, half, n)+np.bincount(branches.to_bus.values-1, half, n)
    return (*dispatch(buses, branches, gens, load+loss, avail, **options), loss)


def available(gens, solar=0.0):
    """MW available: wind and hydro at the catalog capacity factor, solar as given, no storage"""
    a = gens.Pmax_MW.copy()
    w = gens.group.isin(["wind", "hydro"])
    a[w] *= gens.CAP_FACTOR.clip(0, 1)[w]
    a[gens.group == "solar"] *= solar
    a[gens.group == "storage"] = 0
    return a.values
