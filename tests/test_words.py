"""Sentences shown to users are computed, so they are tested like any other output."""

from rtraffic.benchmark import findings
from rtraffic.compare import _green_story, summarise
from rtraffic.scenario import Scenario

NAMES = ["Native program", "Queue-responsive"]


def block(volume, delays):
    """A summary from made-up runs. ``delays`` maps controller to one delay per seed."""
    runs = [
        {"scenario": "s", "seed": i, "controller": c, "approaches": {"NE": {"demand": 1, "mean_delay_s": d}},
         "summary": dict.fromkeys(("mean_wait_s", "p95_wait_s", "mean_queue_veh", "max_queue_veh", "completed",
                                   "unfinished_inside", "never_entered", "teleports"), 0) | {"mean_delay_s": d}}
        for c, values in delays.items() for i, d in enumerate(values)
    ]
    return summarise(Scenario(name="s", volume=volume), runs, list(delays))


def test_better_used_green_is_explained_only_when_it_helped():
    effect = {"green_s": [600, 400], "released": [50, 60], "delay": [250, 90]}
    text = _green_story("SE", effect, NAMES)[0]
    assert "released 5 vehicles under Native program and 9 under Queue-responsive" in text
    assert "fewer crossing vehicles" in text
    worse = effect | {"delay": [90, 250]}
    assert "fewer crossing vehicles" not in _green_story("SE", worse, NAMES)[0]
    assert _green_story("SE", {"green_s": [0, 10], "released": [0, 1], "delay": [1, 2]}, NAMES) == []


def test_native_is_only_praised_for_an_unbroken_clear_lead():
    sweep = [
        block(800, {"native": [10, 11, 10], "pressure": [20, 21, 20], "dqn": [22, 23, 22]}),
        block(1400, {"native": [30, 31, 30], "pressure": [25, 26, 25], "dqn": [35, 36, 35]}),
        block(2000, {"native": [30, 31, 30], "pressure": [40, 41, 40], "dqn": [45, 46, 45]}),
    ]
    text = findings(sweep, [])
    assert "up to 800 vehicles" in text[0]
    assert "1,400 vehicles per hour, Queue-responsive" in text[1] and "2,000 vehicles per hour, Native program" in text[1]


def test_a_trained_policy_that_loses_is_reported_as_losing():
    sweep = [block(2000, {"native": [50, 60, 55], "pressure": [40, 41, 42], "dqn": [48, 49, 50]})]
    assert "clearly lower delay in 0 of 1" in findings(sweep, [])[-1]
    assert "clearly higher delay in 1" in findings(sweep, [])[-1]


def test_a_noisy_lead_is_not_called_a_win():
    sweep = [block(2000, {"native": [50, 60, 55], "pressure": [40, 60, 41], "dqn": [45, 41, 44]})]
    assert "too close to call in 1" in findings(sweep, [])[-1]
