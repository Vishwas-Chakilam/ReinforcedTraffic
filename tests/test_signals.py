"""The engine must stay safe no matter what a controller asks for."""

import random

import pytest

from rtraffic.signals import SafetyAudit, SignalEngine, Timing
from rtraffic.site import HITECH


class FakeLights:
    """Stands in for SUMO's signal interface."""

    def __init__(self):
        self.trafficlight = self
        self.state = {h.tls: "r" * len(h.links) for h in HITECH.junctions[0].heads.values()}

    def getRedYellowGreenState(self, tls):
        return self.state[tls]

    def setRedYellowGreenState(self, tls, state):
        assert len(state) == len(self.state[tls])
        self.state[tls] = state


JUNCTION = HITECH.junctions[0]


def shown(api):
    return {a: api.state[h.tls][h.links[0]] for a, h in JUNCTION.heads.items()}


def trace(engine, api, seconds):
    out = []
    for _ in range(seconds):
        out.append(shown(api))
        engine.tick()
    return out


def test_switch_shows_yellow_then_all_red_then_green():
    api = FakeLights()
    engine = SignalEngine(JUNCTION, Timing(min_green=10, yellow=4, all_red=2), api)
    trace(engine, api, 10)
    assert engine.request(1)
    seconds = trace(engine, api, 8)
    assert [s["NE"] for s in seconds] == list("yyyyrrrr")
    assert [s["NW"] for s in seconds] == list("rrrrrrGG")


def test_minimum_green_blocks_an_early_switch():
    api = FakeLights()
    engine = SignalEngine(JUNCTION, Timing(min_green=10), api)
    trace(engine, api, 9)
    assert not engine.request(1) and engine.legal() == [0]
    trace(engine, api, 1)
    assert engine.request(1)


def test_an_approach_shared_by_both_stages_never_stops():
    api = FakeLights()
    engine = SignalEngine(JUNCTION, Timing(), api)
    trace(engine, api, 10)
    engine.request(2)  # NE+SW to NE alone
    assert {s["NE"] for s in trace(engine, api, 12)} == {"G"}
    engine.request(0)  # and back: SW joins without a clearance
    assert shown(api) == {"NE": "G", "SW": "G", "SE": "r", "NW": "r"}


def test_no_request_is_accepted_during_clearance():
    api = FakeLights()
    engine = SignalEngine(JUNCTION, Timing(), api)
    trace(engine, api, 10)
    engine.request(1)
    assert not engine.request(3) and not engine.decision_due


def test_starved_approach_must_be_served():
    api = FakeLights()
    engine = SignalEngine(JUNCTION, Timing(max_red=60), api)
    trace(engine, api, 60)
    served = {JUNCTION.stages[i].name for i in engine.legal({"SE"})}
    assert served == {"NW+SE", "SE"}
    assert 0 in engine.legal(set())  # nobody waiting, nothing forced


@pytest.mark.parametrize("seed", range(5))
def test_random_requests_never_break_the_rules(seed):
    rng = random.Random(seed)
    timing = Timing(min_green=rng.choice([5, 10, 15]), yellow=rng.choice([3, 4]), all_red=rng.choice([1, 2, 3]))
    api = FakeLights()
    engine, audit = SignalEngine(JUNCTION, timing, api), SafetyAudit(JUNCTION, timing)
    for _ in range(4000):
        engine.request(rng.randrange(-2, 9))
        audit.observe(shown(api))
        engine.tick()
    found = audit.summary()
    assert engine.switches > 100
    assert found["conflicting_green_seconds"] == 0
    assert found["greens_without_yellow"] == 0
    assert found["shortest_green"] >= timing.min_green
    assert found["shortest_yellow"] == timing.yellow
    assert found["shortest_all_red_between_conflicts"] >= timing.all_red


def test_audit_notices_unsafe_signals():
    audit = SafetyAudit(JUNCTION, Timing())
    audit.observe({"NE": "G", "SE": "r", "SW": "r", "NW": "r"})
    audit.observe({"NE": "r", "SE": "G", "SW": "r", "NW": "G"})
    audit.observe({"NE": "G", "SE": "G", "SW": "r", "NW": "r"})
    found = audit.summary()
    assert found["conflicting_green_seconds"] == 1
    assert found["greens_without_yellow"] == 2
    assert found["shortest_all_red_between_conflicts"] == 0


@pytest.mark.parametrize("bad", [{"min_green": 0}, {"yellow": 1}, {"min_green": 10.5}, {"max_red": True}])
def test_unsafe_timings_are_rejected(bad):
    with pytest.raises(ValueError):
        Timing(**bad)
