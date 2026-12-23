"""What is being controlled: approaches, signal heads, stages and routes.

The college project wrote raw phase numbers to one signal. On this network a phase
number is only green, yellow or red for a single stream, so there was nothing to
choose between. The unit of control here is the *stage*: the set of approaches that
may enter the junction together.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

DATA = Path(__file__).parent / "data"


@dataclass(frozen=True)
class Head:
    """Signal links that always show the same colour."""

    tls: str
    links: tuple[int, ...]
    permissive: tuple[int, ...] = ()  # green, but must yield to oncoming traffic


@dataclass(frozen=True)
class Stage:
    name: str
    approaches: tuple[str, ...]


@dataclass(frozen=True)
class Junction:
    id: str
    heads: dict[str, Head]
    stages: tuple[Stage, ...]
    # Edges behind each stop line, nearest first.
    upstream: dict[str, tuple[str, ...]]
    # Edges where the streams cross. The all-red gap gives vehicles time to leave them, but nothing
    # waits for the last one: the safety audit checks the lights, not whether the box is empty.
    box: tuple[str, ...]

    @property
    def approaches(self) -> tuple[str, ...]:
        return tuple(self.heads)


@dataclass(frozen=True)
class Site:
    id: str
    title: str
    net: Path
    junctions: tuple[Junction, ...]
    entries: dict[str, str]
    # entry -> turn -> possible exit edges
    turns: dict[str, dict[str, tuple[str, ...]]]
    view: tuple[float, float, float, float]
    passive_signals: tuple[str, ...] = ()

    @property
    def approaches(self) -> tuple[str, ...]:
        return tuple(self.entries)


HITECH = Site(
    id="hitech",
    title="Hitech City Junction, Hyderabad",
    net=DATA / "hitech.net.xml",
    junctions=(
        Junction(
            id="J",
            heads={
                "NE": Head("1310963249", (0, 1)),
                "SE": Head("4331878163", (0, 1, 2)),
                "SW": Head("4331878172", (0, 1, 2, 3)),
                "NW": Head("4331884701", (0, 1, 2)),
            },
            stages=(
                Stage("NE+SW", ("NE", "SW")),
                Stage("NW+SE", ("NW", "SE")),
                Stage("NE", ("NE",)),
                Stage("SE", ("SE",)),
                Stage("SW", ("SW",)),
                Stage("NW", ("NW",)),
            ),
            upstream={
                "NE": ("435248360#0", "313351524"),
                "SE": ("435248358#0", "563566156"),
                "SW": ("435248363", "313352130", "1209035338"),
                "NW": ("172812915#0", "435248371", "313353057"),
            },
            box=(
                "435248360#1", "435248358#1", "1271648423", "172812915#1",
                "311521832", "311521833", "311522765", "32002539", "29253113",
            ),
        ),
    ),
    entries={"NE": "313351524", "SE": "563566156", "SW": "1209035338", "NW": "313353057"},
    turns={
        "NE": {"through": ("313352846",), "left": ("31521331",), "right": ("28656749#1",)},
        "SW": {"through": ("172812920",), "left": ("28656749#1",), "right": ("31521331",)},
        "NW": {"through": ("31521331",), "left": ("172812920",), "right": ("313352846",)},
        "SE": {"through": ("28656749#1",), "left": ("313352846",), "right": ("172812920",)},
    },
    view=(250.0, 1165.0, 680.0, 1555.0),
    passive_signals=("4331878160", "4331878177", "4331878184", "4331884704"),
)


@lru_cache(None)
def get_site(site_id: str) -> Site:
    if site_id == "hitech":
        return HITECH
    if site_id == "corridor":
        from .corridor import build_site

        return build_site()
    raise ValueError(f"Unknown site {site_id!r}. Choose hitech or corridor.")
