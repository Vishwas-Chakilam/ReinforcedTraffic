"""The published benchmark: a volume sweep plus fixed patterns, all on demand held out from training."""

from __future__ import annotations

import csv
import json
from datetime import date
from pathlib import Path

from . import backend
from .compare import TITLES, compare, table
from .scenario import PRESETS, Scenario

VOLUMES = (800, 1400, 2000, 2600, 3200)
PATTERNS = ("one-sided", "surge", "right-turners")


def benchmark(out: Path, seeds: int = 8, workers: int | None = None, progress=None, say=print) -> dict:
    names = list(TITLES)
    seed_list = list(range(1, seeds + 1))
    sweep_scenarios = [Scenario(name=f"volume-{v}", volume=v) for v in VOLUMES]
    pattern_scenarios = [PRESETS[p][0] for p in PATTERNS]
    result = compare(sweep_scenarios + pattern_scenarios, names, seed_list, workers=workers, progress=progress)
    blocks = result["scenarios"]
    sweep, presets = blocks[:len(VOLUMES)], blocks[len(VOLUMES):]
    data = {
        "date": date.today().isoformat(), "sumo_version": backend.sumo_version(), "seeds": seed_list,
        "controllers": names, "runs": len(result["runs"]), "wall_s": result["wall_s"],
        "checkpoint": next(r["manifest"]["controller_details"] for r in result["runs"] if r["controller"] == "dqn"),
        "sweep": sweep, "presets": presets, "findings": findings(sweep, presets),
    }
    out.mkdir(parents=True, exist_ok=True)
    (out / "benchmark.json").write_text(json.dumps(data, indent=1), encoding="utf-8")
    write_runs(out / "runs.csv", result["runs"])
    for block in blocks:
        say(table(block) + "\n")
    for line in data["findings"]:
        say(line)
    return data


def write_runs(path: Path, runs: list[dict]) -> None:
    """One row per run, so every average can be recomputed."""
    fields = [k for k in runs[0]["summary"] if k != "controller"]
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["scenario", "seed", "controller", "demand_fingerprint", "conflicting_green_s", *fields])
        for r in runs:
            conflict = sum(s["conflicting_green_seconds"] for s in r["manifest"]["safety"].values())
            w.writerow([r["scenario"], r["seed"], r["controller"], r["manifest"]["demand_fingerprint"], conflict,
                        *(r["summary"][k] for k in fields)])


def findings(sweep: list[dict], presets: list[dict]) -> list[str]:
    """Plain sentences computed from the numbers, including the unflattering ones."""
    out = []
    ahead = {}
    for block in sweep:
        best = block["best"]
        rivals = [block["paired_delay"][f"{best}-{c}"]["interval_95"][1] < 0 for c in block["table"] if c != best]
        ahead[block["scenario"]["volume"]] = (best, all(rivals))
    native = []  # the unbroken run of volumes, from the lightest up, where native is clearly best
    for v, (best, clear) in ahead.items():
        if best != "native" or not clear:
            break
        native.append(v)
    if native:
        t = lambda v, c: next(b for b in sweep if b["scenario"]["volume"] == v)["table"][c]["mean_delay_s"]
        low = min(native)
        rival = min((c for c in sweep[0]["table"] if c != "native"), key=lambda c: t(low, c))
        out.append(
            f"In light traffic the native program, which lets every approach go at once, has the lowest delay up to {max(native):,} vehicles per hour, the "
            f"{'only volume' if len(native) == 1 else 'volumes'} tested where it clearly leads. At {low:,} it averages {t(low, 'native'):.0f} s against {t(low, rival):.0f} s for {TITLES[rival]}, the next best. Stopping traffic for a stage costs more than the conflicts it prevents."
        )
    clear = [(v, best) for v, (best, sure) in ahead.items() if sure and v not in native]
    if clear:
        text = ("Beyond that, one" if native else "One") + " controller is clearly ahead of all the others at " + ", ".join(
            f"{v:,} vehicles per hour, {TITLES[c]}" for v, c in clear) + "."
        if len(native) + len(clear) < len(sweep):
            text += " At the other volumes the leaders are too close to call."
        out.append(text)
    elif native:
        out.append("At heavier volumes the leaders are too close to call.")
    top = sweep[-1]
    ranked = sorted(top["table"], key=lambda c: top["table"][c]["mean_delay_s"])
    out.append(
        f"At {top['scenario']['volume']:,} vehicles per hour the order is " + ", ".join(
            f"{TITLES[c]} ({top['table'][c]['mean_delay_s']:.0f} s)" for c in ranked) + "."
    )
    tail = {c: top["table"][c]["p95_wait_s"] for c in ranked}
    kindest = min(tail, key=tail.get)
    if tail[ranked[0]] > 1.2 * tail[kindest]:
        out.append(
            f"The lowest average is not the fairest there. One driver in twenty stands still for {tail[ranked[0]]:.0f} s or more under "
            f"{TITLES[ranked[0]]}, against {tail[kindest]:.0f} s under {TITLES[kindest]}."
        )
    if "dqn" in sweep[0]["table"]:
        win = lose = tie = 0
        for block in sweep + presets:
            low, high = block["paired_delay"]["dqn-pressure"]["interval_95"]
            win, lose, tie = win + (high < 0), lose + (low > 0), tie + (low <= 0 <= high)
        out.append(
            f"Against the simple queue-responsive rule, the trained policy has clearly lower delay in {win} of {win + lose + tie} traffic settings, "
            f"clearly higher delay in {lose}, and is too close to call in {tie}."
        )
    return out
