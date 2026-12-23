"""A synthetic three-junction corridor for asking whether local control still works in a row.

It is not a real place. Traffic keeps left. Every junction has the same four approaches and
six stages as Hitech City Junction, so a policy trained on one fits the other.
"""

from __future__ import annotations

import subprocess
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from .site import DATA, Head, Junction, Site, Stage

NET = DATA / "corridor.net.xml"
NAMES = ("A", "B", "C")
SPACING, ARM = 300, 250


def build_network(out: Path = NET) -> Path:
    """Regenerate the network file with netconvert. The result ships with the package."""
    from .backend import binary, tool_env

    nodes = [("west", 0, ARM), ("east", 2 * ARM + 2 * SPACING, ARM)]
    edges = []
    road = lambda a, b: edges.extend([(f"{a}_{b}", a, b), (f"{b}_{a}", b, a)])
    for i, j in enumerate(NAMES):
        x = ARM + i * SPACING
        nodes += [(j, x, ARM), (f"north{j}", x, 2 * ARM), (f"south{j}", x, 0)]
        road(f"north{j}", j)
        road(f"south{j}", j)
    for a, b in zip(("west", *NAMES), (*NAMES, "east")):
        road(a, b)
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        (folder / "n.nod.xml").write_text("<nodes>" + "".join(
            f'<node id="{n}" x="{x}" y="{y}" type="{"traffic_light" if n in NAMES else "priority"}"/>' for n, x, y in nodes) + "</nodes>")
        (folder / "e.edg.xml").write_text("<edges>" + "".join(
            f'<edge id="{e}" from="{a}" to="{b}" numLanes="2" speed="13.9"/>' for e, a, b in edges) + "</edges>")
        subprocess.run([
            binary("netconvert"), "-n", str(folder / "n.nod.xml"), "-e", str(folder / "e.edg.xml"), "-o", str(out),
            "--lefthand", "true", "--no-turnarounds", "true", "--tls.layout", "opposites",
            "--tls.cycle.time", "90", "--no-warnings", "true",
        ], check=True, capture_output=True, env=tool_env())
    return out


def build_site() -> Site:
    root = ET.parse(NET).getroot()
    links: dict[str, list[tuple[int, str]]] = {}
    for c in root.iter("connection"):
        if c.get("tl"):
            links.setdefault(c.get("from"), []).append((int(c.get("linkIndex")), c.get("dir")))
    inside = [e.get("id") for e in root.iter("edge") if e.get("function") == "internal"]
    junctions = []
    for i, j in enumerate(NAMES):
        arms = {"N": f"north{j}_{j}", "E": f"{NAMES[i + 1] if i < 2 else 'east'}_{j}",
                "S": f"south{j}_{j}", "W": f"{NAMES[i - 1] if i else 'west'}_{j}"}
        name = lambda *sides: tuple(f"{j}:{s}" for s in sides)
        junctions.append(Junction(
            id=j,
            # Traffic keeps left, so right turns cross oncoming vehicles and must give way.
            heads={f"{j}:{s}": Head(j, tuple(sorted(n for n, _ in links[e])), tuple(sorted(n for n, d in links[e] if d in "rR")))
                   for s, e in arms.items()},
            stages=(Stage("N+S", name("N", "S")), Stage("W+E", name("W", "E")),
                    Stage("N", name("N")), Stage("E", name("E")), Stage("S", name("S")), Stage("W", name("W"))),
            upstream={f"{j}:{s}": (e,) for s, e in arms.items()},
            box=tuple(e for e in inside if e.startswith(f":{j}_")),
        ))
    entries = {"A:W": "west_A", "C:E": "east_C"}
    turns = {
        "A:W": {"through": ("C_east",), "left": tuple(f"{j}_north{j}" for j in NAMES), "right": tuple(f"{j}_south{j}" for j in NAMES)},
        "C:E": {"through": ("A_west",), "left": tuple(f"{j}_south{j}" for j in NAMES), "right": tuple(f"{j}_north{j}" for j in NAMES)},
    }
    for j in NAMES:
        entries[f"{j}:N"], entries[f"{j}:S"] = f"north{j}_{j}", f"south{j}_{j}"
        turns[f"{j}:N"] = {"through": (f"{j}_south{j}",), "left": ("C_east",), "right": ("A_west",)}
        turns[f"{j}:S"] = {"through": (f"{j}_north{j}",), "left": ("A_west",), "right": ("C_east",)}
    width = 2 * ARM + 2 * SPACING
    return Site(
        id="corridor", title="Three-junction corridor (synthetic)", net=NET, junctions=tuple(junctions),
        entries=entries, turns=turns, view=(60.0, ARM - 100.0, width - 60.0, ARM + 100.0),
    )
