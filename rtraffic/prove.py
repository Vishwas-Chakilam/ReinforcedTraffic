"""Show that one decision reaches the traffic.

Two runs share the same vehicles, seed and signals up to second T. At T one run holds its
stage and the other switches. Everything that differs afterwards was caused by that choice.
"""

from __future__ import annotations

from .controllers import Hold
from .scenario import Scenario
from .sim import Simulation
from .signals import Timing


def _drive(scenario: Scenario, seed: int, timing: Timing, controller: Hold, stop_at: int) -> Simulation:
    sim = Simulation(scenario, seed, timing, record=True)
    loop = sim.loop()
    decision = next(loop)
    try:
        while decision.view.time < stop_at:
            decision = loop.send(controller.decide(decision))
    except StopIteration:
        pass
    finally:
        loop.close()
    return sim


def prove(scenario: Scenario, seed: int = 7, at: int = 180, watch: int = 45, timing: Timing | None = None) -> dict:
    timing = timing or Timing(max_red=600)  # keep the starvation guard out of a scripted test
    end = at + watch
    # Drive a little further than needed so both runs cover every second up to `end`.
    hold = _drive(scenario, seed, timing, Hold(), end + 30)
    switch = _drive(scenario, seed, timing, Hold(switch_at=at), end + 30)
    junction = hold.site.junctions[0]
    if hold.fingerprint != switch.fingerprint:
        raise RuntimeError("The two runs did not get the same traffic")

    switched_at = switch.decisions[0]["t"] if switch.decisions else None
    if switched_at is None:
        raise RuntimeError("The switch was never legal in this window")
    frames_a, frames_b = _frames(hold), _frames(switch)
    first_signal = _first(range(end), lambda t: any(
        hold.signal_series[a][t] != switch.signal_series[a][t] for a in junction.approaches))
    first_vehicle = _first(range(end), lambda t: frames_a[t] != frames_b[t])

    approaches = {}
    for a in junction.approaches:
        ids = [t.id for t in hold.trips if t.approach == a]
        passed = [
            {v for v in ids if at <= sim.crossed.get((junction.id, v), (10**9,))[0] < end} for sim in (hold, switch)
        ]
        approaches[a] = {
            "hold": {"signal": _trace(hold, a, at, end), "crossed": len(passed[0]), "queue_at_end": hold.queue_series[a][end - 1]},
            "switch": {"signal": _trace(switch, a, at, end), "crossed": len(passed[1]), "queue_at_end": switch.queue_series[a][end - 1]},
            "crossed_only_if_held": sorted(passed[0] - passed[1], key=_order),
            "crossed_only_if_switched": sorted(passed[1] - passed[0], key=_order),
        }
    return {
        "scenario": scenario.to_dict(), "seed": seed, "demand_fingerprint": hold.fingerprint,
        "decision_at": switched_at, "window": [at, end],
        "hold": junction.stages[0].name, "switch": f"{junction.stages[0].name} -> {junction.stages[1].name}",
        "first_different_signal": first_signal, "first_different_vehicle": first_vehicle,
        "identical_until": min(first_signal, first_vehicle),
        "approaches": approaches,
        "safety": {"hold": hold.audits[junction.id].summary(), "switch": switch.audits[junction.id].summary()},
        "unchanged_signals": list(hold.site.passive_signals),
    }


def _frames(sim: Simulation) -> list:
    """Vehicle positions by name, since the two runs number vehicles in the order they appear."""
    names = [v[0] for v in sim.recorded_vehicles]
    return [
        sorted((names[f[i]], *f[i + 1:i + 4]) for i in range(0, len(f), 4)) for f in sim.recorded_frames
    ]


def _trace(sim: Simulation, approach: str, start: int, end: int) -> str:
    return "".join(sim.signal_series[approach][start:end])


def _first(times, test):
    return next((t for t in times if test(t)), None)


def _order(vid: str):
    a, n = vid.split(".")
    return a, int(n)


def describe(proof: dict) -> str:
    start, end = proof["window"]
    lines = [
        f"Same traffic (demand {proof['demand_fingerprint']}, seed {proof['seed']}). "
        f"At {proof['decision_at']} s one run holds {proof['hold']}, the other switches {proof['switch']}.",
        f"Signals first differ in second {proof['first_different_signal']}, "
        f"vehicles in second {proof['first_different_vehicle']}. Every position before that is identical.",
        "",
        f"Signals SUMO showed from {start} s to {end} s, one character per second:",
    ]
    for a, row in proof["approaches"].items():
        lines += [f"  {a:<3} hold    {row['hold']['signal']}", f"      switch  {row['switch']['signal']}"]
    lines += ["", f"  {'approach':<10}{'crossed the stop line':<26}{'queue at the end':<20}vehicles that lost / gained a crossing"]
    lines.append(f"  {'':<10}{'hold':<8}{'switch':<18}{'hold':<8}{'switch':<12}")
    for a, row in proof["approaches"].items():
        lost, won = row["crossed_only_if_held"], row["crossed_only_if_switched"]
        lines.append(
            f"  {a:<10}{row['hold']['crossed']:<8}{row['switch']['crossed']:<18}"
            f"{row['hold']['queue_at_end']:<8}{row['switch']['queue_at_end']:<12}"
            f"-{len(lost)} {_few(lost)} / +{len(won)} {_few(won)}"
        )
    safe = proof["safety"]["switch"]
    lines += [
        "",
        f"Safety in the switching run: {safe['conflicting_green_seconds']} s of conflicting green, "
        f"shortest yellow {safe['shortest_yellow']} s, "
        f"shortest all-red gap {safe['shortest_all_red_between_conflicts']} s, "
        f"{safe['greens_without_yellow']} greens ended without yellow.",
        f"The {len(proof['unchanged_signals'])} slip-road signals stayed on their own program in both runs.",
    ]
    return "\n".join(lines)


def _few(ids: list[str]) -> str:
    return "(" + ", ".join(ids[:3]) + (", ..." if len(ids) > 3 else "") + ")" if ids else ""
