"""One runner for every controller, so everyone gets the same traffic, rules and measurements."""

from __future__ import annotations

import statistics
import tempfile
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from typing import Generator

from . import __version__, backend
from .scenario import Scenario, Trip, write_demand
from .signals import SafetyAudit, SignalEngine, Timing
from .site import Junction, get_site

DETECTOR_M = 120.0  # controllers see this far behind each stop line, like a camera would
QUEUED = 5 / 3.6  # m/s. Slower than walking counts as queued, so a crawling line is not mistaken for free flow
FREE_SPEED = 13.9  # m/s, the top speed of generated vehicles


@dataclass
class ApproachView:
    """What a controller can see on one approach."""

    queued: int = 0
    moving: int = 0
    longest_wait: float = 0.0
    lane_queue: int = 0  # queued vehicles on the fullest lane
    lanes: int = 1
    green: bool = False
    age: int = 0  # seconds since the light turned green, or stopped being green

    @property
    def count(self) -> int:
        return self.queued + self.moving


@dataclass
class View:
    time: int
    junction: Junction
    stage: int
    approaches: dict[str, ApproachView]
    box: int  # vehicles still inside the junction

    def total(self, stage: int, attr: str = "queued") -> int:
        return sum(getattr(self.approaches[a], attr) for a in self.junction.stages[stage].approaches)


@dataclass
class Decision:
    """A moment when a controller may choose. ``cost`` is vehicle-seconds of delay since its last choice."""

    view: View
    legal: list[int]
    cost: float
    elapsed: int


@dataclass
class Result:
    summary: dict
    approaches: dict[str, dict]
    series: dict
    decisions: list[dict]
    vehicles: dict[str, dict]
    manifest: dict
    replay: dict | None = None

    def to_dict(self, vehicles: bool = True) -> dict:
        out = {k: getattr(self, k) for k in ("summary", "approaches", "series", "decisions", "manifest")}
        if vehicles:
            out["vehicles"] = self.vehicles
        return out


@dataclass
class Simulation:
    scenario: Scenario
    seed: int
    timing: Timing = field(default_factory=Timing)
    record: bool = False
    gui: bool = False
    staged: bool = True  # False leaves every signal on the network's own program

    def loop(self) -> Generator[Decision, tuple[int, str], None]:
        """Run the simulation, pausing at each decision. Send back ``(stage, reason)``."""
        scenario, site = self.scenario, get_site(self.scenario.site)
        self.site = site
        self.started = time.perf_counter()
        with tempfile.TemporaryDirectory(prefix="rtraffic-", ignore_cleanup_errors=True) as tmp:
            folder = Path(tmp)
            routes, self.trips, self.fingerprint = write_demand(scenario, self.seed, folder)
            tripinfo = folder / "tripinfo.xml"
            api, self.backend = backend.start([
                "-n", str(site.net), "-r", str(routes), "--seed", str(self.seed),
                "--no-step-log", "--no-warnings", "--time-to-teleport", "300",
                "--tripinfo-output", str(tripinfo),
                "--tripinfo-output.write-unfinished", "--tripinfo-output.write-undeparted",
            ], gui=self.gui)
            try:
                yield from self._steps(api)
            finally:
                api.close()
            self._read_tripinfo(tripinfo)

    def _steps(self, api) -> Generator[Decision, tuple[int, str], None]:
        site, timing = self.site, self.timing
        where = {t.id: t.approach for t in self.trips}
        entry_junction = {a: j.id for j in site.junctions for a in j.approaches if a in site.entries}
        junctions = {j.id: j for j in site.junctions}
        engines = {j.id: SignalEngine(j, timing, api) for j in site.junctions} if self.staged else {}
        audits = {j.id: SafetyAudit(j, timing) for j in site.junctions}
        cost = {j.id: 0.0 for j in site.junctions}
        asked = {j.id: 0 for j in site.junctions}
        lanes = {
            (j.id, a): sum(api.edge.getLaneNumber(e) for e in edges[:1])
            for j in site.junctions for a, edges in j.upstream.items()
        }
        length = {
            e: api.lane.getLength(f"{e}_0") for j in site.junctions for edges in j.upstream.values() for e in edges
        }
        self.decisions: list[dict] = []
        self.audits = audits
        self.teleports = 0
        self.arrived_at: dict[str, int] = {}
        self.queue_series: dict[str, list[int]] = {a: [] for j in site.junctions for a in j.approaches}
        self.backlog_series: list[int] = []
        self.arrived_series: list[int] = []
        self.signal_series: dict[str, list[str]] = {a: [] for a in self.queue_series}
        self.standing_seconds = 0  # counted here to check against SUMO's own trip output
        place = {e: (j.id, a) for j in site.junctions for a, edges in j.upstream.items() for e in edges}
        # (junction, vehicle) -> when, and from which approach, it passed the stop line
        self.crossed: dict[tuple[str, str], tuple[int, str]] = {}
        last_seen: dict[str, tuple[str, str | None]] = {}
        place.update({e: (j.id, None) for j in site.junctions for e in j.box})
        free = {e: min(FREE_SPEED, api.lane.getMaxSpeed(f"{e}_0")) for e in place}
        index: dict[str, int] = {}
        # Kept on self so a run that is stopped early can still be inspected.
        frames = self.recorded_frames = []
        meta = self.recorded_vehicles = []
        x0, y0, x1, y1 = site.view
        horizon = self.scenario.horizon
        now = 0
        self.stop_reason = "time limit"
        while now < horizon:
            for jid, engine in engines.items():
                if engine.decision_due:
                    view = self._view(api, junctions[jid], engine, now, lanes, length)
                    waiting = {a for a, v in view.approaches.items() if v.queued}
                    legal = engine.legal(waiting)
                    forced = engine.stage not in legal
                    stage, reason = yield Decision(view, legal, cost[jid], now - asked[jid])
                    cost[jid], asked[jid] = 0.0, now
                    if stage not in legal:
                        raise ValueError(f"Stage {stage} is not legal at t={now}; legal stages are {legal}")
                    if stage != engine.stage:
                        self.decisions.append({
                            "t": now, "junction": jid,
                            "from": junctions[jid].stages[engine.stage].name,
                            "to": junctions[jid].stages[stage].name,
                            "reason": ("Red-time limit reached. " if forced else "") + reason,
                            "seen": {a: [v.queued, v.moving, round(v.longest_wait)] for a, v in view.approaches.items()},
                        })
                        engine.request(stage)
                    else:
                        engine.defer()
            api.simulationStep()
            now += 1
            # Measurements. Everything below is read back from SUMO.
            pending = api.simulation.getPendingVehicles()
            backlog = {}
            for vid in pending:
                backlog[where.get(vid)] = backlog.get(where.get(vid), 0) + 1
            queued = dict.fromkeys(self.queue_series, 0)
            for vid in api.vehicle.getIDList():
                speed, road = api.vehicle.getSpeed(vid), api.vehicle.getRoadID(vid)
                self.standing_seconds += 0 <= speed < 0.1
                if road in place and speed >= 0:  # speed is negative while a vehicle is teleporting
                    jid, a = place[road]
                    if a is None and last_seen.get(vid, (None, None))[1]:
                        self.crossed[jid, vid] = (now, last_seen[vid][1])
                    last_seen[vid] = (jid, a)
                    cost[jid] += max(0.0, 1 - speed / free[road])
                    if a and speed < QUEUED:
                        queued[a] += 1
            for j in site.junctions:
                shown = {}
                for a, head in j.heads.items():
                    shown[a] = api.trafficlight.getRedYellowGreenState(head.tls)[head.links[0]]
                    self.signal_series[a].append(shown[a].lower())
                    held = backlog.get(a, 0) if entry_junction.get(a) == j.id else 0
                    self.queue_series[a].append(queued[a] + held)
                    cost[j.id] += held
                audits[j.id].observe(shown)
            self.backlog_series.append(len(pending))
            self.teleports += api.simulation.getStartingTeleportNumber()
            for vid in api.simulation.getArrivedIDList():
                self.arrived_at[vid] = now
            self.arrived_series.append(len(self.arrived_at))
            if self.record:
                frame = []
                for vid in api.vehicle.getIDList():
                    x, y = api.vehicle.getPosition(vid)
                    if x0 <= x <= x1 and y0 <= y <= y1:
                        if vid not in index:
                            index[vid] = len(meta)
                            meta.append([vid, where.get(vid, ""), int(api.vehicle.getVehicleClass(vid) == "motorcycle")])
                        frame += [index[vid], round((x - x0) * 10), round((y - y0) * 10), round(api.vehicle.getAngle(vid))]
                frames.append(frame)
            # Tick last, so the colours measured above are the ones this step ran with.
            for engine in engines.values():
                engine.tick()
            if api.simulation.getMinExpectedNumber() == 0:
                self.stop_reason = "all vehicles finished"
                break
        self.now = now
        self.unfinished_inside = api.vehicle.getIDCount()
        self.never_entered = len(api.simulation.getPendingVehicles())
        self.replay = {"frames": frames, "vehicles": meta} if self.record else None
        self.trailing_cost = cost

    def _view(self, api, junction: Junction, engine: SignalEngine, now, lanes, length) -> View:
        views = {}
        for a, edges in junction.upstream.items():
            view = ApproachView(lanes=lanes[junction.id, a], green=engine.colour[a] == "G", age=engine.age[a])
            per_lane: dict[int, int] = {}
            ahead = 0.0
            for edge in edges:
                if ahead >= DETECTOR_M:
                    break
                for vid in api.edge.getLastStepVehicleIDs(edge):
                    if ahead + length[edge] - api.vehicle.getLanePosition(vid) > DETECTOR_M:
                        continue
                    if api.vehicle.getSpeed(vid) < QUEUED:
                        view.queued += 1
                        lane = api.vehicle.getLaneIndex(vid)
                        per_lane[lane] = per_lane.get(lane, 0) + 1
                        view.longest_wait = max(view.longest_wait, api.vehicle.getWaitingTime(vid))
                    else:
                        view.moving += 1
                ahead += length[edge]
            view.lane_queue = max(per_lane.values(), default=0)
            views[a] = view
        box = sum(api.edge.getLastStepVehicleNumber(e) for e in junction.box)
        return View(now, junction, engine.stage, views, box)

    def _read_tripinfo(self, path: Path) -> None:
        where = {t.id: t for t in self.trips}
        self.vehicles = {}
        for row in ET.parse(path).getroot().iter("tripinfo"):
            vid = row.get("id")
            trip = where[vid]
            entered = float(row.get("depart")) >= 0
            held = max(0.0, float(row.get("departDelay")))
            if not entered:
                held = max(0.0, self.now - trip.depart)
            self.vehicles[vid] = {
                "approach": trip.approach,
                "turn": trip.turn,
                "status": "completed" if vid in self.arrived_at else "inside" if entered else "never entered",
                "held": round(held, 1),
                "wait": round(held + (float(row.get("waitingTime")) if entered else 0.0), 1),
                "delay": round(held + (float(row.get("timeLoss")) if entered else 0.0), 1),
                "travel": round(float(row.get("duration")), 1) if vid in self.arrived_at else None,
            }

    def result(self, controller: str, details: dict | None = None) -> Result:
        demand = len(self.trips)
        if len(self.vehicles) != demand and self.stop_reason != "time limit":
            raise RuntimeError(f"SUMO reported {len(self.vehicles)} of {demand} vehicles")
        rows = list(self.vehicles.values())
        window = int(self.scenario.demand_minutes * 60)
        pad = lambda s: (s + [0] * window)[:window]
        total_queue = [sum(q) for q in zip(*(pad(s) for s in self.queue_series.values()))]
        completed = [r for r in rows if r["status"] == "completed"]
        summary = {
            "controller": controller,
            "demand": demand,
            "completed": len(completed),
            "unfinished_inside": sum(r["status"] == "inside" for r in rows),
            "never_entered": sum(r["status"] == "never entered" for r in rows),
            "completion_rate": round(len(completed) / max(1, demand), 4),
            "teleports": self.teleports,
            "mean_delay_s": _mean([r["delay"] for r in rows]),
            "mean_wait_s": _mean([r["wait"] for r in rows]),
            "p95_wait_s": _p95([r["wait"] for r in rows]),
            "mean_travel_completed_s": _mean([r["travel"] for r in completed]),
            "mean_queue_veh": _mean(total_queue),
            "max_queue_veh": max(total_queue, default=0),
            "simulated_s": self.now,
            "stop_reason": self.stop_reason,
            "stage_changes": len(self.decisions),
        }
        approaches = {}
        for a in dict.fromkeys([*self.site.approaches, *(r["approach"] for r in rows)]):
            mine = [r for r in rows if r["approach"] == a]
            approaches[a] = {
                "demand": len(mine),
                "completed": sum(r["status"] == "completed" for r in mine),
                "mean_delay_s": _mean([r["delay"] for r in mine]),
                "mean_wait_s": _mean([r["wait"] for r in mine]),
                "p95_wait_s": _p95([r["wait"] for r in mine]),
            }
            if a in self.queue_series:
                approaches[a]["max_queue_veh"] = max(self.queue_series[a], default=0)
        for j in self.site.junctions:
            audit = self.audits[j.id].summary()
            for a, seconds in audit["green_seconds"].items():
                approaches.setdefault(a, {})["green_s"] = seconds
            for (jid, _), (_, a) in self.crossed.items():
                if jid == j.id:
                    approaches[a]["released"] = approaches[a].get("released", 0) + 1
        manifest = {
            "product_version": __version__,
            "sumo_version": backend.sumo_version(),
            "backend": self.backend,
            "scenario": self.scenario.to_dict(),
            "seed": self.seed,
            "timing": self.timing.to_dict() if self.staged else "network's own program",
            "controller": controller,
            "controller_details": details or {},
            "demand_fingerprint": self.fingerprint,
            "network_sha256": sha256(self.site.net.read_bytes()).hexdigest(),
            "horizon_s": self.scenario.horizon,
            "stop_reason": self.stop_reason,
            "safety": {j.id: self.audits[j.id].summary() for j in self.site.junctions},
            "wall_seconds": round(time.perf_counter() - self.started, 2),
        }
        series = {
            "queue": self.queue_series, "signals": {a: "".join(s) for a, s in self.signal_series.items()},
            "backlog": self.backlog_series, "arrived": self.arrived_series,
        }
        return Result(summary, approaches, series, self.decisions, self.vehicles, manifest, self.replay)


def run(controller, scenario: Scenario, seed: int, timing: Timing | None = None,
        record: bool = False, gui: bool = False) -> Result:
    """Run one controller from an empty network until the traffic clears or time runs out."""
    sim = Simulation(scenario, seed, timing or Timing(), record, gui, staged=controller.staged)
    controller.reset()
    loop = sim.loop()
    try:
        decision = next(loop)
        while True:
            decision = loop.send(controller.decide(decision))
    except StopIteration:
        pass
    finally:
        loop.close()
    return sim.result(controller.name, controller.details())


def _mean(values) -> float:
    return round(statistics.fmean(values), 2) if values else 0.0


def _p95(values) -> float:
    if not values:
        return 0.0
    values = sorted(values)
    return round(values[min(len(values) - 1, int(0.95 * len(values)))], 1)
