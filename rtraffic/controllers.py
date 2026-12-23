"""Controllers. Each one looks at a Decision and answers with a stage and a reason."""

from __future__ import annotations

from .sim import Decision, View


class Controller:
    name = "controller"
    title = "Controller"
    staged = True

    def reset(self) -> None:
        pass

    def details(self) -> dict:
        return {}

    def decide(self, d: Decision) -> tuple[int, str]:
        raise NotImplementedError


class Native(Controller):
    """The signal programs that came with the network, untouched."""

    name = "native"
    title = "Native program"
    staged = False


class Fixed(Controller):
    """Alternates the two opposing pairs on a clock. Greens were tuned on training demand only."""

    name = "fixed"
    title = "Fixed two-stage"

    def __init__(self, greens: tuple[int, int] = (30, 30)):
        self.greens = tuple(greens)

    def details(self) -> dict:
        return {"greens_s": list(self.greens)}

    def decide(self, d: Decision) -> tuple[int, str]:
        view = d.view
        current = view.stage if view.stage in (0, 1) else 0
        planned = self.greens[current]
        shown = min(view.approaches[a].age for a in view.junction.stages[view.stage].approaches)
        other = 1 - current
        if d.legal == [view.stage] or (shown < planned and view.stage in d.legal):
            return view.stage, "Clock has not run out"
        if other in d.legal:
            return other, f"Clock: {planned} s of green is up"
        return d.legal[0], "Clock overridden"


class Pressure(Controller):
    """Serves the stage with the most vehicles waiting, if the gain is worth the lost clearance time."""

    name = "pressure"
    title = "Queue-responsive"

    def __init__(self, moving_weight: float = 0.5, margin: float = 4.0):
        self.moving_weight, self.margin = moving_weight, margin

    def details(self) -> dict:
        return {"moving_weight": self.moving_weight, "margin_veh": self.margin}

    def score(self, view: View, stage: int) -> float:
        return sum(
            view.approaches[a].queued + self.moving_weight * view.approaches[a].moving
            for a in view.junction.stages[stage].approaches
        )

    def decide(self, d: Decision) -> tuple[int, str]:
        view, stages = d.view, d.view.junction.stages
        # Stages are ordered pairs first, so an equal score prefers the stage that serves more approaches.
        best = max(d.legal, key=lambda s: (self.score(view, s), -s))
        now, then = self.score(view, view.stage), self.score(view, best)
        # The margin protects a stage that is still serving someone. An empty one has nothing to protect.
        margin = self.margin if now > 0 else 0
        if best == view.stage or (view.stage in d.legal and then <= now + margin):
            return view.stage, "No other stage has enough waiting to justify clearance"
        if now == 0:
            return best, f"{stages[view.stage].name} is empty, and {view.total(best, 'count')} are queued or arriving on {stages[best].name}"
        return best, (
            f"{stages[best].name} scores {then:g} against {now:g} for {stages[view.stage].name} "
            f"({view.total(best)} queued there, {view.total(view.stage)} queued here)"
        )


class Hold(Controller):
    """Stays in one stage, optionally switching once. Used to prove that decisions reach the traffic."""

    def __init__(self, switch_at: int | None = None, to: int = 1):
        self.switch_at, self.to = switch_at, to
        self.name = "hold" if switch_at is None else f"switch@{switch_at}"
        self.title = self.name

    def details(self) -> dict:
        return {"switch_at": self.switch_at, "to": self.to}

    def decide(self, d: Decision) -> tuple[int, str]:
        if self.switch_at is not None and d.view.time >= self.switch_at and self.to in d.legal:
            return self.to, f"Scripted switch at {self.switch_at} s"
        return (d.view.stage if d.view.stage in d.legal else d.legal[0]), "Scripted hold"
