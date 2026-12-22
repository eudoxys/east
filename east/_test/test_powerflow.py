"""Fast tests of the dispatch, the AC power flow, and the case file on a small network"""

import importlib.util

import numpy as np
import pandas as pd
import pytest

from east import powerflow
from east.case import write_case
from east.dispatch import dispatch, dispatch_with_losses

@pytest.fixture(name="grid")
def fixture_grid():
    """Four buses in a ring; plants at buses 1 and 2, load at 3 and 4"""
    buses = pd.DataFrame({"name":list("ABCD"),"kind":"substation","ST":"AL","COUNTY":"Autauga","fips":"01001",
        "lat":32.5,"lon":-86.6,"base_kV":138.0},index=pd.Index([1,2,3,4],name="bus"))
    branches = pd.DataFrame({"from_bus":[1,2,3,4],"to_bus":[2,3,4,1],"r_pu":.01,"x_pu":.1,"b_pu":.02,"rate_MVA":200.0,"type":"line"})
    gens = pd.DataFrame({"bus":[1,2],"Pmax_MW":[300.0,100.0],"cost":[10,50]})
    return buses,branches,gens,np.array([0,0,120.0,80.0])

def test_dispatch(grid):
    """The cheap plant serves the load, and generation equals load"""
    buses,branches,gens,load = grid
    _,flow,pg,shed = dispatch(buses,branches,gens,load,gens.Pmax_MW.values)
    assert pg == pytest.approx([200,0],abs=1e-3) and shed == pytest.approx(0,abs=1e-3)
    assert (np.abs(flow) <= 200+1e-3).all()

def test_shedding(grid):
    """Load beyond the available capacity is shed"""
    buses,branches,gens,load = grid
    *_,shed = dispatch(buses,branches,gens,load,np.array([100.0,50.0]))
    assert shed == pytest.approx(50,abs=1e-2)

def solved(grid,**options):
    """Compensated AC solution of the grid"""
    buses,branches,gens,load = grid
    theta,_,pg,_,_ = dispatch_with_losses(buses,branches,gens,load,gens.Pmax_MW.values)
    return powerflow.compensate(buses,branches,gens,load,pg,gens.Pmax_MW.values,theta-theta[0],0,**options)

def test_compensate(grid):
    """The solution balances power, stays in the voltage band, and respects MVAr limits"""
    buses,branches,_,load = grid
    result = solved(grid)
    assert result["converged"]
    assert np.abs(np.abs(result["V"])-1).max() <= .05
    losses = (result["s_from"]+result["s_to"]).real.sum()
    assert losses > 0
    assert result["pg"].sum()+result["slack_extra"] == pytest.approx(load.sum()+losses,abs=1e-3)
    assert (result["qg"] <= result["qmax"]+1).all() and (result["qg"] >= result["qmin"]-1).all()
    assert abs(result["slack_extra"]) < powerflow.SLACK_MW
    ybus,_,_ = powerflow.admittance(branches,len(buses))
    assert abs(ybus-ybus.T).max() < 1e-12

def test_slack_must_run(grid):
    """The reference bus needs a running unit"""
    buses,branches,gens,load = grid
    with pytest.raises(ValueError):
        powerflow.compensate(buses,branches,gens,load,np.array([0.0,200.0]),gens.Pmax_MW.values,np.zeros(4),0)

def test_write_case(grid,tmp_path):
    """The written case loads and holds the operating point"""
    buses,branches,gens,load = grid
    result = solved(grid)
    path = tmp_path/"small.py"
    write_case(path,"small","test",buses,branches,gens,load,result,.98)
    spec = importlib.util.spec_from_file_location("small",path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    ppc = module.small()
    assert ppc["bus"].shape == (4,13) and ppc["gen"].shape == (2,21) and ppc["branch"].shape == (4,13)
    assert ppc["bus"][:,2].sum() == pytest.approx(200)
    assert (ppc["bus"][:,1] == 3).sum() == 1
    assert len(ppc["geodata"][0]) == 3+len(ppc["geotags"])
