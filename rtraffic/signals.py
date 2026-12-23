"""The only code that writes signal colours.

Controllers ask for a stage. The engine decides when that is legal and inserts yellow
and all-red, so no policy can skip clearance or cut a green short.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

from .site import Junction


@dataclass(frozen=True)
class Timing:
    min_green: int = 10
    yellow: int = 4
    all_red: int = 2
    max_red: int = 120  # a waiting approach must be served once its red reaches this age
    decide_every: int = 5

    def __post_init__(self):
        limits = {"min_green": (5, 60), "yellow": (3, 8), "all_red": (0, 10), "max_red": (40, 600), "decide_every": (1, 30)}
        for key, (low, high) in limits.items():
            value = getattr(self, key)
            if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
                raise ValueError(f"{key} must be a whole number of seconds between {low} and {high}, got {value!r}")

    def to_dict(self) -> dict:
        return asdict(self)


class SignalEngine:
    def __init__(self, junction: Junction, timing: Timing, api):
        self.junction, self.timing, self.api = junction, timing, api
        self.stage = 0
        self.target = 0
        self.clock = 0  # seconds left in the current clearance
        self.colour = {a: "G" if a in junction.stages[0].approaches else "r" for a in junction.approaches}
        # Seconds since each approach last changed between green and not green.
        self.age = {a: 0 for a in junction.approaches}
        self.switches = 0
        self.cooldown = timing.min_green
        self._links = {}
        for tls in {h.tls for h in junction.heads.values()}:
            self._links[tls] = len(api.trafficlight.getRedYellowGreenState(tls))
        self._shown: dict[str, str] = {}
        self._write()

    # -- what is allowed ---------------------------------------------------------
    @property
    def changing(self) -> bool:
        return self.clock > 0

    def can_switch(self, stage: int) -> bool:
        if self.changing:
            return False
        keep = self.junction.stages[stage].approaches
        return all(
            self.age[a] >= self.timing.min_green
            for a, c in self.colour.items() if c == "G" and a not in keep
        )

    def legal(self, waiting: set[str] = frozenset()) -> list[int]:
        """Stages a controller may ask for now. ``waiting`` lists approaches with queued vehicles."""
        if self.changing:
            return [self.stage]
        options = [i for i in range(len(self.junction.stages)) if i == self.stage or self.can_switch(i)]
        starved = [a for a in waiting if self.colour[a] == "r" and self.age[a] >= self.timing.max_red]
        if starved:
            worst = max(starved, key=lambda a: (self.age[a], a))
            forced = [i for i in options if worst in self.junction.stages[i].approaches]
            if forced:
                return forced
        return options

    # -- changing stage ----------------------------------------------------------
    def request(self, stage: int) -> bool:
        """Start moving to a stage. Returns False, and changes nothing, if that is not legal now."""
        if stage == self.stage:
            return not self.changing
        if not 0 <= stage < len(self.junction.stages) or not self.can_switch(stage):
            return False
        new = self.junction.stages[stage].approaches
        losing = [a for a, c in self.colour.items() if c == "G" and a not in new]
        gaining = [a for a in new if self.colour[a] != "G"]
        self.target = stage
        self.switches += 1
        if losing:
            for a in losing:
                self._set(a, "y")
            # Nothing new starts when an approach is only dropped, so all-red has no job to do.
            self.clock = self.timing.yellow + (self.timing.all_red if gaining else 0)
        else:
            self._arrive()
        self._write()
        return True

    def tick(self) -> None:
        """Advance one second. Call after every simulation step."""
        for a in self.age:
            self.age[a] += 1
        if self.clock > 0:
            self.clock -= 1
            gaining = any(self.colour[a] != "G" for a in self.junction.stages[self.target].approaches)
            if self.clock == (self.timing.all_red if gaining else 0):
                for a, c in list(self.colour.items()):
                    if c == "y":
                        self._set(a, "r")
            if self.clock == 0:
                self._arrive()
            self._write()
        elif self.cooldown > 0:
            self.cooldown -= 1

    @property
    def decision_due(self) -> bool:
        return not self.changing and self.cooldown == 0

    def defer(self) -> None:
        self.cooldown = self.timing.decide_every

    def _arrive(self) -> None:
        self.stage = self.target
        for a in self.junction.stages[self.stage].approaches:
            if self.colour[a] != "G":
                self._set(a, "G")
        self.cooldown = self.timing.min_green

    def _set(self, approach: str, colour: str) -> None:
        old = self.colour[approach]
        self.colour[approach] = colour
        # Red age counts from the end of green, so yellow does not restart it.
        if (old == "G") != (colour == "G"):
            self.age[approach] = 0

    def _write(self) -> None:
        states = {tls: ["r"] * n for tls, n in self._links.items()}
        for a, head in self.junction.heads.items():
            for link in head.links:
                c = self.colour[a]
                states[head.tls][link] = "g" if c == "G" and link in head.permissive else c
        for tls, chars in states.items():
            text = "".join(chars)
            if self._shown.get(tls) != text:
                self.api.trafficlight.setRedYellowGreenState(tls, text)
                self._shown[tls] = text


class SafetyAudit:
    """Checks the colours SUMO actually showed, second by second, not what the engine meant to show."""

    def __init__(self, junction: Junction, timing: Timing):
        self.junction, self.timing = junction, timing
        self.compatible = {
            frozenset((a, b)) for s in junction.stages for a in s.approaches for b in s.approaches if a != b
        }
        self.last = {a: None for a in junction.approaches}
        self.run = {a: 0 for a in junction.approaches}
        self.closed: list[tuple[str, str, int]] = []
        self.conflict_seconds = 0
        self.green_seconds = {a: 0 for a in junction.approaches}
        self.lost_seconds = 0
        self.missing_yellow = 0
        self.since_release: dict[str, int] = {a: 10**6 for a in junction.approaches}
        self.min_gap = 10**6

    def observe(self, shown: dict[str, str]) -> None:
        active = [a for a, c in shown.items() if c in "GgyY"]
        self.conflict_seconds += any(
            frozenset((a, b)) not in self.compatible for i, a in enumerate(active) for b in active[i + 1:]
        )
        green = [a for a, c in shown.items() if c in "Gg"]
        self.lost_seconds += not green
        for a, c in shown.items():
            c = "G" if c in "Gg" else c.lower()
            if c == "G":
                self.green_seconds[a] += 1
                if self.last[a] not in (None, "G"):
                    others = [self.since_release[b] for b in shown if b != a and frozenset((a, b)) not in self.compatible]
                    self.min_gap = min([self.min_gap, *others])
            if c == self.last[a]:
                self.run[a] += 1
            else:
                if self.last[a] is not None:
                    self.closed.append((a, self.last[a], self.run[a]))
                    self.missing_yellow += self.last[a] == "G" and c == "r"
                self.last[a], self.run[a] = c, 1
            self.since_release[a] = 0 if c in "Gy" else self.since_release[a] + 1

    def summary(self) -> dict:
        greens = [n for _, c, n in self.closed if c == "G"]
        yellows = [n for _, c, n in self.closed if c == "y"]
        return {
            "conflicting_green_seconds": self.conflict_seconds,
            "greens_without_yellow": self.missing_yellow,
            "shortest_green": min(greens) if greens else None,
            "shortest_yellow": min(yellows) if yellows else None,
            "shortest_all_red_between_conflicts": self.min_gap if self.min_gap < 10**5 else None,
            "green_seconds": self.green_seconds,
            "seconds_with_no_green": self.lost_seconds,
        }
