"""Matched comparisons: every controller gets the same vehicles for every seed."""

from __future__ import annotations

import json
import random
import statistics
import time
from pathlib import Path

from .controllers import Controller, Fixed, Native, Pressure
from .parallel import run_all
from .scenario import Scenario
from .signals import Timing
from .sim import Result, run
from .site import DATA

TITLES = {"native": Native.title, "fixed": Fixed.title, "pressure": Pressure.title, "dqn": "Trained policy (DQN)"}
METRICS = ("mean_delay_s", "mean_wait_s", "p95_wait_s", "mean_queue_veh", "max_queue_veh",
           "completed", "unfinished_inside", "never_entered", "teleports")


def tuned() -> dict:
    path = DATA / "tuned.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def default_checkpoint(site: str) -> Path:
    return DATA / f"{site}_dqn.npz"


def make(name: str, site: str = "hitech", checkpoint: str | Path | None = None) -> Controller:
    settings = tuned().get(site, {})
    if name == "native":
        return Native()
    if name == "fixed":
        return Fixed(**settings.get("fixed", {}))
    if name == "pressure":
        return Pressure(**settings.get("pressure", {}))
    if name == "dqn":
        from .dqn import Policy

        path = Path(checkpoint) if checkpoint else default_checkpoint(site)
        if not path.exists():
            raise ValueError(f"No trained policy at {path}. Create one with: rtraffic train --site {site}")
        return Policy.from_file(path)
    raise ValueError(f"Unknown controller {name!r}. Choose {', '.join(TITLES)}.")


def full_run(job: dict) -> Result:
    """Pool-friendly single run, described entirely by plain data."""
    scenario = Scenario.from_dict(job["scenario"])
    controller = make(job["controller"], scenario.site, job.get("checkpoint"))
    return run(controller, scenario, job["seed"], Timing(**job.get("timing", {})))


def brief(result: Result) -> dict:
    m = result.manifest
    return {"scenario": m["scenario"]["name"], "seed": m["seed"], "controller": m["controller"],
            "summary": result.summary, "approaches": result.approaches, "manifest": m}


def one_run(job: dict) -> dict:
    return brief(full_run(job))


def paired_interval(differences: list[float], rounds: int = 4000) -> tuple[float, float]:
    """95% bootstrap interval for the mean of seed-by-seed differences."""
    if len(differences) < 2:
        return (float("nan"), float("nan"))
    rng = random.Random(0)
    n = len(differences)
    means = sorted(statistics.fmean(rng.choices(differences, k=n)) for _ in range(rounds))
    return round(means[int(0.025 * rounds)], 2), round(means[int(0.975 * rounds) - 1], 2)


def compare(scenarios: list[Scenario], controllers: list[str], seeds: list[int], reference: str | None = None,
            checkpoint: str | None = None, timing: dict | None = None, workers: int | None = None, progress=None) -> dict:
    """Run every controller on every scenario and seed, then summarise paired differences."""
    started = time.time()
    jobs = [
        {"scenario": s.to_dict(), "seed": seed, "controller": c, "checkpoint": checkpoint, "timing": timing or {}}
        for s in scenarios for seed in seeds for c in controllers
    ]
    runs = run_all(one_run, jobs, workers, progress)
    prints: dict[tuple, set] = {}
    for r in runs:
        prints.setdefault((r["scenario"], r["seed"]), set()).add(r["manifest"]["demand_fingerprint"])
    if any(len(v) != 1 for v in prints.values()):
        raise RuntimeError("Controllers were given different traffic. This comparison is not valid.")
    return {
        "seeds": seeds, "controllers": controllers, "wall_s": round(time.time() - started, 1),
        "scenarios": [summarise(s, [r for r in runs if r["scenario"] == s.name], controllers, reference) for s in scenarios],
        "runs": runs,
    }


def summarise(scenario: Scenario, runs: list[dict], controllers: list[str], reference: str | None = None) -> dict:
    by = {c: {r["seed"]: r for r in runs if r["controller"] == c} for c in controllers}
    rows = {}
    for c in controllers:
        rows[c] = {m: round(statistics.fmean(r["summary"][m] for r in by[c].values()), 2) for m in METRICS}
        delays = [r["summary"]["mean_delay_s"] for r in by[c].values()]
        rows[c]["delay_sd_s"] = round(statistics.stdev(delays), 2) if len(delays) > 1 else None
        rows[c]["worst_approach"] = _worst(list(by[c].values()))
    best = min(controllers, key=lambda c: rows[c]["mean_delay_s"])
    pairs = {}
    for c in controllers:
        for other in controllers:
            if c == other:
                continue
            diff = [by[c][s]["summary"]["mean_delay_s"] - by[other][s]["summary"]["mean_delay_s"] for s in by[c]]
            low, high = paired_interval(diff)
            pairs[f"{c}-{other}"] = {
                "mean_difference_s": round(statistics.fmean(diff), 2), "interval_95": [low, high],
                "better_on": sum(d < 0 for d in diff), "seeds": len(diff),
            }
    return {"scenario": scenario.to_dict(), "table": rows, "best": best, "paired_delay": pairs}


def _worst(runs: list[dict]) -> dict:
    delays: dict[str, list[float]] = {}
    for r in runs:
        for a, v in r["approaches"].items():
            if v.get("demand"):
                delays.setdefault(a, []).append(v["mean_delay_s"])
    means = {a: statistics.fmean(v) for a, v in delays.items()}
    a = max(means, key=means.get)
    return {"approach": a, "mean_delay_s": round(means[a], 1)}


def table(block: dict) -> str:
    """One scenario as text."""
    s = block["scenario"]
    lines = [
        f"{s['name']}",
        f"  {'controller':<22}{'delay':>8}{'wait':>8}{'p95 wait':>10}{'queue':>8}{'done':>7}{'unfinished':>12}{'teleports':>11}   worst approach",
    ]
    for c, r in block["table"].items():
        lines.append(
            f"{'* ' if c == block['best'] else '  '}{TITLES[c]:<22}{r['mean_delay_s']:>7.1f}s{r['mean_wait_s']:>7.1f}s{r['p95_wait_s']:>9.1f}s"
            f"{r['mean_queue_veh']:>8.1f}{r['completed']:>7.0f}{r['unfinished_inside'] + r['never_entered']:>12.1f}{r['teleports']:>11.1f}"
            f"   {r['worst_approach']['approach']} {r['worst_approach']['mean_delay_s']:.0f}s"
        )
    best = block["best"]
    for key, p in block["paired_delay"].items():
        c, other = key.split("-")
        if c == best and p["seeds"] > 1:
            low, high = p["interval_95"]
            sure = "clear" if high < 0 else "not separable at this number of seeds"
            lines.append(f"    {best} vs {other}: {p['mean_difference_s']:+.1f} s [{low:+.1f}, {high:+.1f}], "
                         f"better on {p['better_on']} of {p['seeds']} seeds, {sure}")
    return "\n".join(lines)


# -- explaining a single pair of runs ------------------------------------------------

def explain(a: Result, b: Result) -> dict:
    """Why did two runs on the same traffic end differently? Every sentence comes from the traces."""
    if a.manifest["demand_fingerprint"] != b.manifest["demand_fingerprint"]:
        raise ValueError("These runs had different traffic, so their difference is not about control")
    approaches = [x for x in a.approaches if a.approaches[x].get("demand")]
    total = max(1, a.summary["demand"])
    effect = {}
    for x in approaches:
        mine = [v for v in a.vehicles if a.vehicles[v]["approach"] == x]
        effect[x] = {
            "contribution_s": round(sum(b.vehicles[v]["delay"] - a.vehicles[v]["delay"] for v in mine if v in b.vehicles) / total, 2),
            "delay": [a.approaches[x]["mean_delay_s"], b.approaches[x]["mean_delay_s"]],
            "green_s": [a.approaches[x].get("green_s"), b.approaches[x].get("green_s")],
            "released": [a.approaches[x].get("released", 0), b.approaches[x].get("released", 0)],
            "max_queue": [a.approaches[x].get("max_queue_veh"), b.approaches[x].get("max_queue_veh")],
        }
    change = b.summary["mean_delay_s"] - a.summary["mean_delay_s"]
    names = [TITLES.get(r.summary["controller"], r.summary["controller"]) for r in (a, b)]
    same = names[0] == names[1]
    if same:
        names = ["A", "B"]
    sentences = []
    if abs(change) < 1:
        sentences.append(f"The two runs are within a second of each other on average delay ({a.summary['mean_delay_s']:.0f} s and {b.summary['mean_delay_s']:.0f} s).")
    else:
        better, worse = (names[1], names[0]) if change < 0 else (names[0], names[1])
        low, high = sorted((a.summary["mean_delay_s"], b.summary["mean_delay_s"]))
        sentences.append(f"{better} averaged {low:.0f} s of delay per vehicle, against {high:.0f} s for {worse}.")
    main = max(approaches, key=lambda x: abs(effect[x]["contribution_s"]))
    e = effect[main]
    if abs(e["contribution_s"]) >= 1:
        share = f", {abs(e['contribution_s']):.0f} s of the {abs(change):.0f} s average gap" if e["contribution_s"] * change > 0 and abs(change) >= 1 and abs(e["contribution_s"]) <= abs(change) else ""
        sentences.append(f"The biggest shift is on {main}{share}: drivers there averaged {e['delay'][0]:.0f} s under {names[0]} and {e['delay'][1]:.0f} s under {names[1]}.")
        sentences += _green_story(main, e, names)
    against = [x for x in approaches if effect[x]["contribution_s"] * change < 0 and abs(effect[x]["contribution_s"]) >= 1]
    if against:
        x = max(against, key=lambda x: abs(effect[x]["contribution_s"]))
        sentences.append(f"It was not free: {x} moved the other way, from {effect[x]['delay'][0]:.0f} s to {effect[x]['delay'][1]:.0f} s.")
    for r, name in zip((a, b), names):
        audit = next(iter(r.manifest["safety"].values()))
        if audit["conflicting_green_seconds"] > 60:
            sentences.append(f"{name} showed green to conflicting approaches for {audit['conflicting_green_seconds']} s. It wastes no time on clearance, and drivers sort out the crossing themselves.")
    lost = [next(iter(r.manifest["safety"].values()))["seconds_with_no_green"] for r in (a, b)]
    if abs(lost[0] - lost[1]) >= 30:
        sentences.append(f"Time with no green at all was {lost[0]} s under {names[0]} and {lost[1]} s under {names[1]}.")
    left = [r.summary["unfinished_inside"] + r.summary["never_entered"] for r in (a, b)]
    if max(left):
        sentences.append(f"Some trips never finished: {left[0]} under {names[0]}, {left[1]} under {names[1]}. Their delay so far is counted.")
    return {"change_s": round(change, 2), "effect": effect, "main_approach": main, "text": sentences,
            "diverged_at": _diverged(a, b)}


def _green_story(main: str, e: dict, names: list[str]) -> list[str]:
    """Separate how much green an approach got from how well that green was used."""
    green, released = e["green_s"], e["released"]
    if not all(green) or not all(released):
        return []
    rate = [60 * n / g for n, g in zip(released, green)]
    text = f"{main} was green for {green[0]} s under {names[0]} and {green[1]} s under {names[1]}."
    slow, fast = (0, 1) if rate[0] < rate[1] else (1, 0)
    if rate[fast] < 1.2 * rate[slow]:
        return [text]
    text += (f" Each minute of that green released {rate[0]:.0f} vehicles under {names[0]} and {rate[1]:.0f} under {names[1]}.")
    # Only worth explaining when the approach with the better-used green is also the better-off one.
    if e["delay"][fast] < e["delay"][slow] and green[fast] < green[slow]:
        text += f" It did better with less green because fewer crossing vehicles stood in its way."
    return [text]


def _diverged(a: Result, b: Result) -> int | None:
    """First second at which the total queues differ by five vehicles or more."""
    qa, qb = (list(map(sum, zip(*r.series["queue"].values()))) for r in (a, b))
    return next((t for t, (x, y) in enumerate(zip(qa, qb)) if abs(x - y) >= 5), None)
