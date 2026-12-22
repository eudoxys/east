"""AC power flow (Newton, polar) and sizing of reactive compensation

The catalogs hold no capacitor or reactor data, so `compensate` sizes shunts:
it solves the network with voltage held at many buses, turns the
reactive power each one needed into a fixed shunt, and solves again with only
the generators holding voltage.
"""
import logging

import numpy as np
import pandas as pd
import scipy.sparse as sp
from scipy.sparse.linalg import splu

BASE_MVA = 100.0
"""System base (MVA)"""

RUNNING_MW = 0.1
"""Units dispatched below this are off"""

SLACK_MW = 0.5
"""Losses left to the reference unit are at most this"""

QMAX, QMIN = 0.4, 0.2
"""Generator MVAr limits, fraction of capacity produced and absorbed (ASSUMPTION)"""

_logger = logging.getLogger(__file__)


def admittance(branches, n):
    """Bus admittance matrix without shunts, and the from/to branch matrices"""
    f, t = branches.from_bus.values-1, branches.to_bus.values-1
    y = 1/(branches.r_pu.values+1j*branches.x_pu.values)
    c = 0.5j*branches.b_pu.values
    m = np.arange(len(branches))
    yf = sp.csr_matrix((np.r_[y+c, -y], (np.r_[m, m], np.r_[f, t])), (len(m), n))
    yt = sp.csr_matrix((np.r_[-y, y+c], (np.r_[m, m], np.r_[f, t])), (len(m), n))
    cf = sp.csr_matrix((np.ones(len(m)), (m, f)), (len(m), n))
    ct = sp.csr_matrix((np.ones(len(m)), (m, t)), (len(m), n))
    return (cf.T@yf+ct.T@yt).tocsr(), yf, yt


def solve(ybus, s, v0, pv, slack, tol=1e-6, itmax=30, vstep=0.2, astep=0.6):
    """Newton power flow; returns V (complex), converged, iterations, largest mismatch (pu)"""
    n = len(v0)
    is_pq = np.ones(n, bool)
    is_pq[pv] = False
    is_pq[slack] = False
    pq = np.flatnonzero(is_pq)
    ang = np.flatnonzero(np.arange(n) != slack)
    vm, va = np.abs(v0), np.angle(v0)
    k = 0
    while True:
        v = vm*np.exp(1j*va)
        i = ybus@v
        mis = v*np.conj(i)-s
        g = np.r_[mis.real[ang], mis.imag[pq]]
        worst = np.abs(g).max()
        if not np.isfinite(worst) or worst < tol or k == itmax:
            return v, bool(worst < tol), k, worst
        k += 1
        dv, di, du = sp.diags(v), sp.diags(i), sp.diags(v/vm)
        dva = (1j*dv@(di-ybus@dv).conj()).tocsr()
        dvm = (dv@(ybus@du).conj()+di.conj()@du).tocsr()
        jac = sp.bmat([[dva.real[ang][:, ang], dvm.real[ang][:, pq]],
                       [dva.imag[pq][:, ang], dvm.imag[pq][:, pq]]], format="csc")
        dx = -splu(jac).solve(g)
        h = min(1.0, vstep/max(np.abs(dx[len(ang):]).max(initial=0), 1e-12), astep/max(np.abs(dx[:len(ang)]).max(), 1e-12))
        va[ang] += h*dx[:len(ang)]
        vm[pq] = np.clip(vm[pq]+h*dx[len(ang):], 0.3, 2.0)


def share_losses(pg, pmax, loss):
    """Raise dispatch by LOSS MW in proportion to the headroom of running units"""
    room = np.where(pg > 0, np.maximum(pmax-pg, 0), 0)
    return pg+room*min(1.0, loss/max(room.sum(), 1e-9))


def rebalance(pg, pmax, extra):
    """Move EXTRA MW from the slack to all running units, within their limits"""
    return share_losses(pg, pmax, extra) if extra > 0 else pg*(1+extra/pg.sum())


def compensate(buses, branches, gens, load, pg, available, theta, slack, *, factor=0.98, vset=1.0,
               minimum=15.0, band=0.05):
    """Size shunts and return the solved AC operating point

    MINIMUM is the smallest shunt (MVAr), except where a smaller one is needed
    to hold voltage within BAND of 1 pu or a generator within its limits. Only
    running units hold voltage. The result holds V, shunt MVAr per bus,
    dispatch including losses, generator MVAr per bus, and branch flows.
    """
    # pylint: disable=too-many-locals
    n = len(buses)
    ybus, yf, yt = admittance(branches, n)
    gb = gens.bus.values-1
    pg = np.where(np.asarray(pg) < RUNNING_MW, 0.0, pg)
    if not np.any(pg[gb == slack] > 0):
        raise ValueError("no unit is running at the reference bus")
    running = pg > 0
    qmax = np.bincount(gb[running], QMAX*gens.Pmax_MW.values[running], n)
    qmin = -np.bincount(gb[running], QMIN*gens.Pmax_MW.values[running], n)
    pd_, qd = load, load*np.tan(np.arccos(factor))
    gen_bus = np.unique(gb[running])
    gen_bus = gen_bus[gen_bus != slack]
    v = vset*np.exp(1j*theta)
    everywhere = np.flatnonzero(np.arange(n) != slack)

    def run(p, shunt, pv, v0, tag):
        y = ybus+sp.diags(1j*shunt/BASE_MVA)
        v0 = v0.copy()
        v0[pv] *= vset/np.abs(v0[pv])  # a bus given support is held at the setpoint, not where it sagged to
        s = (np.bincount(gb, p, n)-pd_-1j*qd)/BASE_MVA
        out, ok, k, mis = solve(y, s, v0, pv, slack)
        q = (out*np.conj(y@out)).imag*BASE_MVA+qd
        extra = (out*np.conj(y@out)).real[slack]*BASE_MVA+pd_[slack]-np.bincount(gb, p, n)[slack]
        _logger.debug(f"{tag}: converged={ok} iterations={k} mismatch={mis:.1e} pu, V {np.abs(out).min():.3f}-{np.abs(out).max():.3f}, "
            f"slack picks up {extra:.0f} MW")
        return out, ok, q, extra

    # 1. voltage held at every bus; the slack shows the losses, then share them out
    for r in range(4):
        v, ok, q, extra = run(pg, np.zeros(n), everywhere, v, f"supported {r+1}")
        if not ok:
            raise RuntimeError("power flow with voltage held everywhere did not converge")
        if abs(extra) < 20:
            break
        pg = rebalance(pg, available, extra)
    # 2. hold voltage only at generators and at substations that need MINIMUM or more
    sites = np.setdiff1d(everywhere, gen_bus)
    sites = sites[np.abs(q[sites]) >= minimum]
    fixed = np.array([], dtype=int)  # restored to hold voltage, whatever their size
    for _ in range(20):
        v, ok, q, extra = run(pg, np.zeros(n), np.union1d(gen_bus, sites), v, f"{len(sites)} sites")
        if not ok:
            raise RuntimeError("power flow with voltage held at the sites did not converge")
        low = np.flatnonzero(np.abs(np.abs(v)-1) > band)
        fixed = np.union1d(fixed, np.setdiff1d(low, gen_bus))
        keep = np.union1d(sites[np.abs(q[sites]) >= minimum], fixed)
        if np.array_equal(keep, sites):
            break
        sites = keep
    # 3. turn the support into shunts; generators beyond their limits get the excess
    shunt = np.zeros(n)
    vm2 = np.abs(v)**2
    shunt[sites] = np.round(q[sites]/vm2[sites], 1)
    allgen = np.append(gen_bus, slack)
    over = np.clip(q[allgen], 0.9*qmin[allgen], 0.9*qmax[allgen])
    shunt[allgen] += np.round((q[allgen]-over)/vm2[allgen], 1)
    for _ in range(5):
        v, ok, q, extra = run(pg, shunt, gen_bus, v, "generators only")
        if not ok:
            raise RuntimeError("power flow with voltage held only at generators did not converge")
        if abs(extra) < SLACK_MW:
            break
        pg = rebalance(pg, available, extra)
    s_f = v[branches.from_bus.values-1]*np.conj(yf@v)*BASE_MVA
    s_t = v[branches.to_bus.values-1]*np.conj(yt@v)*BASE_MVA
    qg = np.where(np.isin(np.arange(n), allgen), q, 0.0)
    return {"V": v, "converged": ok, "shunt": shunt, "pg": pg, "qg": qg, "slack_extra": extra, "s_from": s_f, "s_to": s_t,
            "qmax": qmax, "qmin": qmin, "slack": slack}


def summary(result, branches, load):
    """Headline numbers of a solved case"""
    vm, mva = np.abs(result["V"]), np.maximum(np.abs(result["s_from"]), np.abs(result["s_to"]))
    sh = result["shunt"]
    return pd.Series({"converged": result["converged"], "load_GW": load.sum()/1e3,
                      "losses_GW": (result["s_from"]+result["s_to"]).real.sum()/1e3, "V_min": vm.min(), "V_max": vm.max(),
                      "buses_outside_0.95_1.05": int(((vm < .95) | (vm > 1.05)).sum()), "capacitor_GVAr": sh[sh > 0].sum()/1e3,
                      "reactor_GVAr": -sh[sh < 0].sum()/1e3, "shunts": int((sh != 0).sum()),
                      "branches_over_rating": int((mva > branches.rate_MVA+1).sum())})
