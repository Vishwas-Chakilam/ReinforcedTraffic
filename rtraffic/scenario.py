"""Traffic scenarios. The same scenario and seed always give the same vehicles."""

from __future__ import annotations

import json
import random
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field, fields, replace
from hashlib import sha256
from pathlib import Path

from .site import DATA, Site, get_site

COLLEGE_ROUTES = DATA / "college_2025.rou.xml"

VTYPES = """  <vType id="car" vClass="passenger" length="4.6" minGap="2.0" maxSpeed="13.9"/>
  <vType id="two_wheeler" vClass="motorcycle" length="2.2" minGap="1.0" maxSpeed="13.9" accel="3.5"/>
"""


@dataclass(frozen=True)
class Scenario:
    """Everything that shapes demand. The random seed is separate, so a scenario can be repeated."""

    name: str = "custom"
    site: str = "hitech"
    demand: str = "generated"  # or "college-2025", the team's original trip file
    volume: int = 2400  # vehicles per hour, all approaches together
    shares: dict[str, float] = field(default_factory=dict)  # relative weight per approach; missing = 1
    right_turns: float = 0.25
    left_turns: float = 0.15
    two_wheelers: float = 0.0
    surge_approach: str | None = None  # this approach gets surge_factor x traffic in the middle third
    surge_factor: float = 1.0
    minutes: float = 15.0  # how long vehicles keep arriving
    clearance_minutes: float = 10.0  # extra time allowed for the roads to empty

    def __post_init__(self):
        site = get_site(self.site)
        if self.demand not in ("generated", "college-2025"):
            raise ValueError("demand must be 'generated' or 'college-2025'")
        if self.demand == "college-2025" and self.site != "hitech":
            raise ValueError("The college-2025 demand only fits the hitech site")
        limits = {
            "volume": (100, 8000), "right_turns": (0, 0.8), "left_turns": (0, 0.8),
            "two_wheelers": (0, 1), "surge_factor": (0.1, 5), "minutes": (1, 120),
            "clearance_minutes": (0, 60),
        }
        for key, (low, high) in limits.items():
            value = getattr(self, key)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
                raise ValueError(f"{key} must be a number between {low} and {high}, got {value!r}")
        if self.right_turns + self.left_turns > 1:
            raise ValueError("right_turns + left_turns cannot exceed 1")
        for approach, share in self.shares.items():
            if approach not in site.approaches:
                raise ValueError(f"Unknown approach {approach!r}. This site has {', '.join(site.approaches)}")
            if isinstance(share, bool) or not isinstance(share, (int, float)) or not 0 <= share <= 100:
                raise ValueError(f"Share for {approach} must be a number between 0 and 100")
        if sum(self.shares.get(a, 1.0) for a in site.approaches) <= 0:
            raise ValueError("At least one approach needs traffic")
        if self.surge_approach is not None and self.surge_approach not in site.approaches:
            raise ValueError(f"Unknown surge approach {self.surge_approach!r}")

    @classmethod
    def from_dict(cls, data: dict) -> "Scenario":
        known = {f.name for f in fields(cls)}
        extra = set(data) - known
        if extra:
            raise ValueError(f"Unknown scenario setting: {', '.join(sorted(extra))}")
        return cls(**data)

    def to_dict(self) -> dict:
        return asdict(self)

    def with_(self, **changes) -> "Scenario":
        return replace(self, **changes)

    @property
    def horizon(self) -> int:
        return int(round((self.demand_minutes + self.clearance_minutes) * 60))

    @property
    def demand_minutes(self) -> float:
        return 60.0 if self.demand == "college-2025" else self.minutes

    def rate(self, approach: str, t: float) -> float:
        """Vehicles per second arriving on one approach at time t."""
        site = get_site(self.site)
        total = sum(self.shares.get(a, 1.0) for a in site.approaches)
        rate = self.volume / 3600 * self.shares.get(approach, 1.0) / total
        window = self.minutes * 60
        if approach == self.surge_approach and window / 3 <= t < 2 * window / 3:
            rate *= self.surge_factor
        return rate


@dataclass(frozen=True)
class Trip:
    id: str
    depart: float
    approach: str
    turn: str
    origin: str
    destination: str
    vtype: str


def generate(scenario: Scenario, seed: int) -> list[Trip]:
    """Poisson arrivals. Each approach has its own random stream, so changing one
    approach's demand leaves the vehicles on the others exactly as they were."""
    site: Site = get_site(scenario.site)
    window = scenario.minutes * 60
    trips = []
    for approach, origin in site.entries.items():
        rng = random.Random(f"{seed}/{approach}")
        peak = max(scenario.rate(approach, 0), scenario.rate(approach, window / 2))
        t, i = 0.0, 0
        while peak > 0:
            t += rng.expovariate(peak)
            keep, u, pick, kind = rng.random(), rng.random(), rng.random(), rng.random()
            if t >= window:
                break
            if keep * peak > scenario.rate(approach, t):
                continue
            if u < scenario.right_turns:
                turn = "right"
            elif u < scenario.right_turns + scenario.left_turns:
                turn = "left"
            else:
                turn = "through"
            exits = site.turns[approach][turn]
            trips.append(Trip(
                id=f"{approach}.{i}", depart=round(t, 1), approach=approach, turn=turn,
                origin=origin, destination=exits[int(pick * len(exits))],
                vtype="two_wheeler" if kind < scenario.two_wheelers else "car",
            ))
            i += 1
    trips.sort(key=lambda trip: (trip.depart, trip.id))
    return trips


def college_trips() -> list[Trip]:
    """The team's 1,184 original trips, labelled by where they begin."""
    site = get_site("hitech")
    behind = {e: a for a, edges in site.junctions[0].upstream.items() for e in edges}
    return [
        Trip(id=t.get("id"), depart=float(t.get("depart")), approach=behind.get(t.get("from"), "inside"),
             turn="original", origin=t.get("from"), destination=t.get("to"), vtype="original")
        for t in ET.parse(COLLEGE_ROUTES).getroot().iter("trip")
    ]


def write_demand(scenario: Scenario, seed: int, folder: Path) -> tuple[Path, list[Trip], str]:
    """Return the route file for SUMO, the trips in it, and a fingerprint of the demand."""
    if scenario.demand == "college-2025":
        return COLLEGE_ROUTES, college_trips(), sha256(COLLEGE_ROUTES.read_bytes()).hexdigest()[:16]
    trips = generate(scenario, seed)
    path = folder / "demand.rou.xml"
    rows = [
        f'  <trip id="{t.id}" type="{t.vtype}" depart="{t.depart}" from="{t.origin}" to="{t.destination}" '
        f'departLane="best" departSpeed="max"/>'
        for t in trips
    ]
    text = "<routes>\n" + VTYPES + "\n".join(rows) + "\n</routes>\n"
    path.write_text(text, encoding="utf-8")
    return path, trips, sha256(text.encode()).hexdigest()[:16]


PRESETS: dict[str, tuple[Scenario, str]] = {
    "quiet": (
        Scenario(name="quiet", volume=1000),
        "Light, even traffic. Is a signal earning its keep at all?",
    ),
    "busy": (
        Scenario(name="busy", volume=2600),
        "Heavy, even traffic from all four approaches.",
    ),
    "one-sided": (
        Scenario(name="one-sided", volume=2400, shares={"NE": 3.0}),
        "Half of all traffic arrives from the north-east.",
    ),
    "surge": (
        Scenario(name="surge", volume=2000, surge_approach="NW", surge_factor=3.0),
        "The north-west approach triples for the middle third of the run.",
    ),
    "right-turners": (
        Scenario(name="right-turners", volume=2200, right_turns=0.5),
        "Half of all drivers turn right, across oncoming traffic.",
    ),
    "college-2025": (
        Scenario(name="college-2025", demand="college-2025"),
        "The team's original 1,184 trips. 814 of them begin at or past the stop lines.",
    ),
    "corridor": (
        Scenario(name="corridor", site="corridor", volume=3000, shares={"A:W": 3.0, "C:E": 3.0}),
        "Three synthetic junctions in a row. Each one decides for itself.",
    ),
}

def load(name_or_path: str) -> Scenario:
    if name_or_path in PRESETS:
        return PRESETS[name_or_path][0]
    path = Path(name_or_path)
    if path.suffix == ".json" and path.exists():
        return Scenario.from_dict(json.loads(path.read_text(encoding="utf-8")))
    raise ValueError(f"Unknown scenario {name_or_path!r}. Choose {', '.join(PRESETS)}, or give a .json file.")
