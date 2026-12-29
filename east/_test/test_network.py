"""Fast tests of the network reduction, attachment, and name matching"""

import numpy as np
import pandas as pd
import pytest

from east import attach, network
from east.demand import census_key, fips_key

def lines(rows):
    """Line table with the ends, names, and voltage of each row"""
    return pd.DataFrame(rows,columns=["a","b","SUB_1","SUB_2","VOLTAGE","VOLT_CLASS","km"])

def test_resolve_names():
    """A point takes the name all of its lines share, and the other end the other name"""
    data = lines([(0,1,"A","B",138,"100-161",10),(2,0,"C","A",138,"100-161",10)])
    names,_ = network.resolve_names(data)
    assert names == {0:"A",1:"B",2:"C"}

def test_fill_voltage():
    """A missing voltage comes from a neighbor of the same class, else it stays missing"""
    data = lines([(0,1,"A","B",161,"100-161",1),(1,2,"B","C",-999999,"100-161",1),(3,4,"D","E",-999999,"NOT AVAILABLE",1)])
    kv,how = network.fill_voltage(data,pd.Series(["01"]*3))
    assert kv[1] == 161 and how[1] == "class+neighbor"
    assert np.isnan(kv[2])

def test_parallel():
    """Two equal circuits have half the impedance and twice the rating and charging"""
    out = network.parallel([(0,1,138.0,.01,.1,.02,200,10,1),(1,0,138.0,.01,.1,.02,200,10,1)])
    r,x,b,mva,_,n = out[(0,1,138.0)]
    assert (r,x,b,mva,n) == pytest.approx((.005,.05,.04,400,2))

def test_reduce_taps():
    """A two-branch tap is joined in series, a dead-end tap is dropped, a three-way tap is kept"""
    row = (138.0,.01,.1,.02,200,10,1)
    net,_ = network.reduce_taps([(0,1,*row),(1,2,*row),(2,3,*row)],[False,True,False,True])
    assert list(net) == [(0,2,138.0)] and net[(0,2,138.0)][1] == pytest.approx(.2)
    net,_ = network.reduce_taps([(0,3,*row),(1,3,*row),(2,3,*row)],[False,False,False,True])
    assert len(net) == 3

def test_split_voltages():
    """A node has one bus per voltage, close voltages share one, and transformers join them"""
    nodes = pd.DataFrame({"name":["A","B"],"kind":"substation","lat":0.0,"lon":0.0,"fips":"01001","ST":"AL","COUNTY":"Autauga"},index=[1,2])
    branches = pd.DataFrame([(1,2,kv,.01,.1,.0,mva,10,1) for kv,mva in ((345.0,1200),(138.0,200),(132.0,150))],
        columns=["from_bus","to_bus","kV","r_pu","x_pu","b_pu","rate_MVA","km","circuits"])
    buses,out = network.split_voltages(nodes,branches)
    assert buses.base_kV.tolist() == [345,138]*2
    transformers = out[out.type=="transformer"]
    assert len(transformers) == 2 and (transformers.rate_MVA == 350).all()
    assert transformers.x_pu.iloc[0] == pytest.approx(.1*100/350)

def test_load_shares():
    """Shares add up to 1 in every county, including one with no substation"""
    buses = pd.DataFrame({"kind":["substation","substation","junction"],"fips":["01001","01001","01001"],"lat":[32.0,32.1,32.2],
        "lon":-86.0,"base_kV":[138.0,230.0,138.0],"line_MVA":[200.0,600.0,200.0]},index=[1,2,3])
    counties = pd.DataFrame({"LAT":[32.0,33.0],"LON":[-86.0,-86.0]},index=["01001","01003"])
    shares = attach.load_shares(buses,counties)
    assert shares.groupby("fips").share.sum().tolist() == pytest.approx([1,1])
    assert 3 not in shares.bus.values
    assert shares.set_index(["fips","bus"]).share["01001",2] == pytest.approx(.75)

@pytest.mark.parametrize("census,county,kind",[
    (".Baltimore city, Maryland","Baltimore City","city"),
    (".Baltimore County, Maryland","Baltimore","county"),
    (".Clay County, Georgia","Clay","county"),
    (".James City County, Virginia","James City","county"),
    (".Jefferson Parish, Louisiana","Jefferson","parish"),
    (".District of Columbia, District of Columbia","District of Columbia","district"),
    ])
def test_census_names(census,county,kind):
    """Census and fips names of the same place have the same key"""
    assert census_key(census) == fips_key(county,kind)

def test_census_names_differ():
    """A city and the county of the same name, and names with a common prefix, differ"""
    assert census_key(".Baltimore city, Maryland") != census_key(".Baltimore County, Maryland")
    assert census_key(".Clayton County, Georgia") != fips_key("Clay","county")

def test_load_limit():
    """Load above the limit of a bus goes to the nearest bus with room, and none is lost"""
    buses = pd.DataFrame({"kind":"substation","fips":["01001","01003","01003"],"lat":[32.0,32.1,33.0],"lon":-86.0,
        "base_kV":138.0,"line_MVA":[200.0,400.0,4000.0]},index=[1,2,3])
    counties = pd.DataFrame({"LAT":[32.0,33.0],"LON":[-86.0,-86.0]},index=["01001","01003"])
    peaks = pd.Series({"01001":500.0,"01003":220.0})
    shares = attach.load_shares(buses,counties,peaks)
    load = (shares.share*shares.fips.map(peaks)).groupby(shares.bus).sum()
    assert load[1] == pytest.approx(100) and load[2] == pytest.approx(200)
    assert load.sum() == pytest.approx(720)
    assert shares.groupby("fips").share.sum().tolist() == pytest.approx([1,1])
