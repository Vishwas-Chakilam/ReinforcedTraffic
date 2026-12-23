import json

import pytest

from rtraffic.scenario import PRESETS, Scenario, college_trips, generate, load, write_demand


def test_same_seed_same_traffic(tmp_path):
    s = PRESETS["busy"][0]
    assert generate(s, 3) == generate(s, 3)
    assert generate(s, 3) != generate(s, 4)
    assert write_demand(s, 3, tmp_path)[2] == write_demand(s, 3, tmp_path)[2]


def test_changing_one_approach_leaves_the_others_alone():
    before = Scenario(volume=2000)
    # NE doubles while the total grows to match, so the others keep their own rate.
    after = Scenario(volume=2500, shares={"NE": 2.0})
    others = lambda trips: [t for t in trips if t.approach != "NE"]
    assert others(generate(before, 1)) == others(generate(after, 1))
    assert len(generate(after, 1)) > len(generate(before, 1))


def test_volume_and_turns_come_out_as_asked():
    trips = generate(Scenario(volume=3600, minutes=60, right_turns=0.4, left_turns=0.1), 5)
    assert len(trips) == pytest.approx(3600, rel=0.06)
    assert sum(t.turn == "right" for t in trips) / len(trips) == pytest.approx(0.4, abs=0.03)
    assert sum(t.turn == "left" for t in trips) / len(trips) == pytest.approx(0.1, abs=0.03)


def test_surge_only_touches_its_approach_and_window():
    trips = generate(Scenario(volume=2000, minutes=30, surge_approach="NW", surge_factor=3.0), 2)
    count = lambda a, lo, hi: sum(t.approach == a and lo <= t.depart < hi for t in trips)
    assert count("NW", 600, 1200) > 2 * count("NW", 0, 600)
    assert count("SE", 600, 1200) < 1.5 * count("SE", 0, 600)


def test_college_demand_is_complete_and_mostly_starts_past_the_signals():
    trips = college_trips()
    assert len(trips) == 1184
    # 513 begin inside the junction and 53 on the slip roads, where the main signals never see them.
    assert sum(t.approach == "inside" for t in trips) == 513 + 53


@pytest.mark.parametrize("bad", [
    {"volume": -5}, {"volume": "2000"}, {"shares": {"XX": 1}}, {"right_turns": 0.8, "left_turns": 0.8},
    {"shares": {"NE": 0, "SE": 0, "SW": 0, "NW": 0}}, {"surge_approach": "N"}, {"demand": "file"}, {"nonsense": 1},
])
def test_bad_settings_are_refused(bad):
    with pytest.raises(ValueError):
        Scenario.from_dict(bad)


def test_scenarios_round_trip_through_json(tmp_path):
    path = tmp_path / "mine.json"
    path.write_text(json.dumps(PRESETS["surge"][0].to_dict()))
    assert load(str(path)) == PRESETS["surge"][0]
    with pytest.raises(ValueError, match="Unknown scenario"):
        load("nowhere")
