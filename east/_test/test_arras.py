"""Fast tests of the Arras project of a month, on a small made-up network"""

import ast
import json

import numpy as np
import pandas as pd
import pytest

from east import arras
from east.cli import main

TIMES = pd.date_range("2018-07-01",periods=6,freq="h",tz="UTC")
"""Hours of the short month"""

@pytest.fixture(name="parts")
def fixture_parts():
    """Six substations in three close pairs; a coal, a wind, and a storage plant"""
    index = pd.Index(range(1,7),name="bus")
    buses = pd.DataFrame({"node":range(1,7),"name":list("ABCDEF"),"kind":"substation","ST":"AL","COUNTY":"Autauga","fips":"01001",
        "lat":[32.0,32.01,33.0,33.01,32.0,32.01],"lon":[-86.0,-86.0,-86.0,-86.0,-87.0,-87.0],"base_kV":230.0},index=index)
    ends = [(1,2),(2,3),(1,3),(3,4),(4,5),(5,6),(6,1)]
    branches = pd.DataFrame({"from_bus":[a for a,_ in ends],"to_bus":[b for _,b in ends],"kV":230.0,"r_pu":.01,"x_pu":.1,"b_pu":.02,
        "rate_MVA":450.0,"km":100.0,"circuits":1,"type":"line"})
    generators = pd.DataFrame({"bus":[1,3,3],"Pmax_MW":[400.0,100.0,20.0],"group":["coal","wind","storage"],
        "TYPE":"","PLANT_CODE":[1,2,3],"CAP_FACTOR":0.3})
    shares = pd.DataFrame({"bus":[4,5,6],"fips":"01001","share":[0.5,0.3,0.2]})
    hourly = pd.DataFrame({"01001":np.linspace(100,200,len(TIMES))},index=TIMES)
    return {"buses":buses,"branches":branches,"generators":generators,"shares":shares,"hourly":hourly}

@pytest.fixture(name="study")
def fixture_study(parts,monkeypatch):
    """Study of the short month, without EIA downloads"""
    wind = np.zeros((len(TIMES),3))
    wind[:,1] = [10,20,30,40,50,0]
    monkeypatch.setattr(arras,"hours",lambda month: TIMES)
    monkeypatch.setattr(arras,"renewable",lambda plants,times: (wind,np.array(["","test",""])))
    monkeypatch.setattr(arras,"authorities",lambda plants,group,number,buses,times: pd.Series("TVA",index=buses.index))
    return arras.Study(7,3,parts)

def test_hours():
    """A month has all of its UTC hours and no others"""
    times = arras.hours(2)
    assert len(times) == 28*24 and times[0] == pd.Timestamp("2018-02-01",tz="UTC")
    assert arras.hours(12)[-1] == pd.Timestamp("2018-12-31 23:00",tz="UTC")

@pytest.mark.parametrize("month",[0,13,"7",None])
def test_bad_month(month):
    """A month that does not exist is refused"""
    with pytest.raises(ValueError,match="month"):
        arras.hours(month)

def test_sun():
    """The sun is highest near noon and down at midnight (86 W, summer)"""
    height = arras.sun(pd.date_range("2018-07-01",periods=24,freq="h",tz="UTC"),32.0,-86.0)
    assert height.argmax() == 17 and height[6] == 0 and 0.95 < height.max() < 1

def test_reduction(study,parts):
    """Close substations share a bus, the lines between groups stay, and nothing is lost"""
    group = study.busmap.bus
    assert group[1] == group[2] and group[3] == group[4] and group[5] == group[6] and group.nunique() == 3
    lines = {tuple(sorted((r.from_bus,r.to_bus))):r.lines for r in study.branches.itertuples()}
    assert lines[tuple(sorted((group[1],group[3])))] == 2 and sum(lines.values()) == 4
    assert study.generators.Pmax_MW.sum() == parts["generators"].Pmax_MW.sum()
    assert np.allclose(study.load.sum(axis=1),parts["hourly"].sum(axis=1))

def test_schedule(study):
    """Generation is load plus losses in every hour, within limits, and storage is off"""
    limit = np.array([study.available(h) for h in range(len(TIMES))])
    assert (study.schedule <= limit+1e-6).all()
    assert (study.schedule[:,study.generators.tech == "storage"] == 0).all()
    assert np.allclose(study.hours.generation_MW-study.hours.load_MW,study.hours.losses_MW,atol=1)
    assert study.hours.losses_MW.min() > 0

def test_schedule_fails(study):
    """An hour that has no power flow solution is an error, not a result"""
    study.load = study.load*100
    with pytest.raises(RuntimeError):
        study._schedule() # pylint: disable=protected-access

def test_save(study,tmp_path):
    """The project has both models, and they hold the same load"""
    path = tmp_path/"july"
    assert arras.save(7,tmp_path,"july",study=study) == str(path)
    record = json.loads((path/"arras-project.json").read_text())
    assert record["name"] == "july" and record["model"] == "east_2018_07.py"
    assert (path/"data"/"README.md").read_text().startswith("# How the model was made")

    # CVXOPF model: literals only, with the series of the month
    body = ast.parse((path/"models"/"east_2018_07.py").read_text()).body[-1]
    names = [x.func.id for x in ast.walk(body) if isinstance(x,ast.Call)]
    assert set(names) == {"array"}
    series = next(ast.literal_eval(x.value) for x in body.body if isinstance(x,ast.Assign)
        and isinstance(x.targets[0],ast.Subscript) and x.targets[0].slice.value == "series")
    assert [x["name"] for x in series] == ["real_load","reactive_load","generation"]
    assert np.allclose(np.sum(series[0]["values"],axis=1),study.load.sum(axis=1))
    assert np.ravel(series[2]["values"]).tolist() == [10,20,30,40,50,0]

    # QSTS model: every player file exists and holds every hour
    glm = (path/"models"/"east_2018_07_qsts.glm").read_text()
    assert glm.count("{") == glm.count("}") and glm.count("type REF;") == 1
    assert "enable_opf FALSE;" in glm and "stop_on_failure TRUE;" in glm
    files = list((path/"data"/"east_2018_07_players").iterdir())
    assert all(f"../data/east_2018_07_players/{x.name}" in glm for x in files) and glm.count("object multiplayer") == len(files)
    load = sum(np.array([complex(y) for y in pd.read_csv(x)["S[MVA]"]]) for x in files if x.name.startswith("bus_"))
    assert len(load) == len(TIMES) and np.allclose(load.real,study.load.sum(axis=1),atol=1e-3)

def test_overwrite(study,tmp_path):
    """An existing project is kept unless told otherwise, and its runs always"""
    path = arras.save(7,tmp_path,study=study)
    (tmp_path/"east_2018_07"/"runs"/"mine.txt").write_text("result")
    with pytest.raises(FileExistsError):
        arras.save(7,tmp_path,study=study)
    assert arras.save(7,tmp_path,study=study,overwrite=True) == path
    assert (tmp_path/"east_2018_07"/"runs"/"mine.txt").read_text() == "result"
    (tmp_path/"other").mkdir()
    with pytest.raises(FileExistsError,match="not an Arras project"):
        arras.save(7,tmp_path,"other",study=study,overwrite=True)

@pytest.mark.parametrize("name",["../x",".hidden","a b","x"*65])
def test_bad_name(study,tmp_path,name):
    """Names that Arras does not accept are refused"""
    with pytest.raises(ValueError,match="name"):
        arras.save(7,tmp_path,name,study=study)

def test_cli_needs_month(capsys):
    """`east arras` without a month is a usage error"""
    with pytest.raises(SystemExit) as err:
        main(["arras"])
    assert err.value.code == 2 and "--month" in capsys.readouterr().err
