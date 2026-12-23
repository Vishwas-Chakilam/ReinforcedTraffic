"""These run real SUMO, on short scenarios."""

import os
import subprocess
import sys

import pytest

from rtraffic.compare import explain
from rtraffic.controllers import Controller, Fixed, Native, Pressure
from rtraffic.prove import prove
from rtraffic.scenario import PRESETS, Scenario
from rtraffic.sim import Simulation, run

SHORT = Scenario(name="short", volume=2400, minutes=3, clearance_minutes=8)


@pytest.fixture(scope="module")
def results():
    return {c.name: run(c, SHORT, 1) for c in (Native(), Fixed(), Pressure())}


def test_everyone_gets_the_same_traffic_and_every_vehicle_is_counted(results):
    assert len({r.manifest["demand_fingerprint"] for r in results.values()}) == 1
    for r in results.values():
        s = r.summary
        assert s["completed"] + s["unfinished_inside"] + s["never_entered"] == s["demand"] == len(r.vehicles)


def test_staged_controllers_are_safe_in_sumo_and_native_is_not(results):
    for name in ("fixed", "pressure"):
        safety = results[name].manifest["safety"]["J"]
        assert safety["conflicting_green_seconds"] == 0
        assert safety["greens_without_yellow"] == 0
        assert safety["shortest_yellow"] == 4
        assert safety["shortest_all_red_between_conflicts"] >= 2
        assert safety["shortest_green"] >= 10
    assert results["native"].manifest["safety"]["J"]["conflicting_green_seconds"] > 100


def test_runs_repeat_exactly(results):
    again = run(Pressure(), SHORT, 1)
    assert again.summary == results["pressure"].summary
    assert again.vehicles == results["pressure"].vehicles
    assert again.series == results["pressure"].series


def test_waiting_time_matches_sumo():
    """Our own second-by-second count of stopped vehicles against SUMO's trip report."""
    sim = Simulation(SHORT, 2, staged=False)
    for _ in sim.loop():
        pass
    reported = sum(v["wait"] - v["held"] for v in sim.vehicles.values())
    assert reported > 100
    assert sim.standing_seconds == pytest.approx(reported, rel=0.02)


def test_unfinished_and_blocked_vehicles_still_count():
    jam = Scenario(name="jam", volume=6000, minutes=3, clearance_minutes=0)
    s = run(Native(), jam, 1).summary
    assert s["stop_reason"] == "time limit"
    assert s["unfinished_inside"] > 50
    assert s["completed"] + s["unfinished_inside"] + s["never_entered"] == s["demand"]


def test_held_vehicles_are_charged_for_their_wait():
    """Close every light: nobody finishes, and those stuck off the map must carry delay."""

    class AlwaysHold(Controller):
        name = "stuck"

        def decide(self, d):
            return (d.view.stage if d.view.stage in d.legal else d.legal[0]), ""

    from rtraffic.signals import Timing

    flood = Scenario(name="flood", volume=8000, shares={"NW": 100}, minutes=6, clearance_minutes=0)
    r = run(AlwaysHold(), flood, 1, Timing(max_red=600))
    blocked = [v for v in r.vehicles.values() if v["status"] == "never entered"]
    assert blocked and r.summary["never_entered"] == len(blocked)
    assert max(v["delay"] for v in blocked) > 30


def test_an_illegal_choice_stops_the_run():
    class Rogue(Controller):
        name = "rogue"

        def decide(self, d):
            return 99, ""

    with pytest.raises(ValueError, match="not legal"):
        run(Rogue(), SHORT, 1)
    assert run(Pressure(), SHORT, 1).summary["demand"]  # SUMO was closed properly


def test_one_decision_changes_who_gets_through():
    proof = prove(PRESETS["busy"][0], seed=7)
    assert proof["identical_until"] == proof["decision_at"] == 180
    a = proof["approaches"]
    assert a["NW"]["switch"]["crossed"] > a["NW"]["hold"]["crossed"] == 0
    assert a["NE"]["switch"]["crossed"] < a["NE"]["hold"]["crossed"]
    assert a["NW"]["switch"]["signal"].startswith("rrrrrrg") and a["NE"]["switch"]["signal"].startswith("yyyyr")


def test_explanation_adds_up_and_refuses_unmatched_runs(results):
    e = explain(results["native"], results["fixed"])
    assert sum(x["contribution_s"] for x in e["effect"].values()) == pytest.approx(e["change_s"], abs=0.1)
    with pytest.raises(ValueError, match="different traffic"):
        explain(results["native"], run(Fixed(), SHORT, 2))


def test_the_slower_link_gives_the_same_answer(results):
    code = (
        "from rtraffic.sim import run; from rtraffic.controllers import Pressure; from rtraffic.scenario import Scenario;"
        "r = run(Pressure(), Scenario(name='short', volume=2400, minutes=3, clearance_minutes=8), 1);"
        "print(r.manifest['backend'], r.summary['mean_delay_s'], r.summary['completed'])"
    )
    out = subprocess.run([sys.executable, "-c", code], env={**os.environ, "RTRAFFIC_BACKEND": "traci"},
                         capture_output=True, text=True, timeout=300)
    assert out.returncode == 0, out.stderr
    s = results["pressure"].summary
    assert out.stdout.split()[-3:] == ["traci", str(s["mean_delay_s"]), str(s["completed"])]
