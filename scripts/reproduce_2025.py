"""Rebuild the college project's 2025 numbers and show where they came from.

Needs the SUMO release the team used, in its own environment:

    python -m venv old && old/Scripts/pip install eclipse-sumo==1.22.0 traci==1.22.0
    old/Scripts/python scripts/reproduce_2025.py

It runs the original demand twice: once on the network's own signals, and once holding action 0
on the first signal. The archived PPO, A2C and DQN files can only output action 0, so no model
is loaded. If the second run matches their published scores, the scores came from that constant.
"""

import json
import os
import sys
from collections import defaultdict
from pathlib import Path

import sumo
import traci

ROOT = Path(__file__).resolve().parent.parent / "college-2025"


def replay(hold_action_zero: bool) -> dict:
    exe = Path(sumo.SUMO_HOME) / "bin" / ("sumo.exe" if os.name == "nt" else "sumo")
    traci.start([str(exe), "-c", str(ROOT / "simulation_files/simulation.sumocfg"), "--no-warnings", "--no-step-log"])
    first = traci.trafficlight.getIDList()[0]
    step, teleports, entered, travel = 0, 0, {}, []
    published, standing = defaultdict(float), defaultdict(int)
    if hold_action_zero:
        traci.trafficlight.setPhase(first, 0)
    while traci.simulation.getMinExpectedNumber() > 0 and step < 20_000:
        if hold_action_zero:
            traci.trafficlight.setPhase(first, 0)
        traci.simulationStep()
        step += 1
        teleports += len(traci.simulation.getStartingTeleportIDList())
        for v in traci.vehicle.getIDList():
            wait = traci.vehicle.getWaitingTime(v)
            published[v] += wait  # the original sum: a wait of 1, 2, 3 seconds counts as 6
            standing[v] += wait > 0
            entered.setdefault(v, step)
        travel += [step - entered[v] for v in traci.simulation.getArrivedIDList()]
    version = traci.getVersion()[1]
    traci.close()
    return {
        "run": "hold action 0 on " + first if hold_action_zero else "native signals", "sumo": version,
        "avg_waiting_time as published": sum(published.values()) / len(published),
        "average seconds standing still": round(sum(standing.values()) / len(standing), 1),
        "avg_travel_time": sum(travel) / len(travel), "throughput": len(travel), "teleport_count": teleports,
    }


if __name__ == "__main__":
    for hold, saved in ((False, "baseline_summary.json"), (True, "PPO_summary.json")):
        now = replay(hold)
        then = json.loads((ROOT / "results" / saved).read_text(encoding="utf-8"))
        same = (now["avg_waiting_time as published"], now["avg_travel_time"], now["teleport_count"]) == (
            then["avg_waiting_time"], then["avg_travel_time"], then["teleport_count"])
        print(json.dumps(now, indent=2))
        print(f"{'Matches' if same else 'Does not match'} results/{saved}\n")
    sys.exit(0)
