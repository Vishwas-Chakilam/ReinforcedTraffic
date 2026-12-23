"""Find SUMO and give the rest of the package one simulator handle.

Two backends expose the same API:

* ``libsumo`` runs the simulator inside this process. It is several times faster.
* ``traci`` talks to a separate ``sumo`` program over a socket. It is slower, works
  wherever the ``sumo`` binary runs, and is the only one that can open ``sumo-gui``.

``RTRAFFIC_BACKEND=traci`` forces the slow path. Otherwise libsumo is tried first.
"""

from __future__ import annotations

import os
import sys
import warnings
from functools import lru_cache
from pathlib import Path


@lru_cache(None)
def sumo_home() -> Path:
    try:
        import sumo

        return Path(sumo.SUMO_HOME)
    except ImportError:
        home = os.environ.get("SUMO_HOME")
        if home and Path(home).exists():
            return Path(home)
        raise RuntimeError(
            "SUMO was not found. Run `pip install eclipse-sumo`, or set SUMO_HOME to an existing install."
        )


def binary(name: str = "sumo") -> str:
    exe = sumo_home() / "bin" / (name + (".exe" if os.name == "nt" else ""))
    if not exe.exists():
        raise RuntimeError(f"{name} is missing from {exe.parent}")
    return str(exe)


def tool_env() -> dict:
    """Environment for SUMO's helper programs, which need the same DLLs as libsumo on Windows."""
    folders = [str(sumo_home() / "bin"), sys.prefix, str(Path(sys.prefix) / "Scripts")]
    current = os.environ.get("PATH", "").split(os.pathsep)
    path = [f for f in folders if f not in current] + current
    return {**os.environ, "SUMO_HOME": str(sumo_home()), "PATH": os.pathsep.join(path)}


@lru_cache(None)
def _libsumo():
    """Return (module, None), or (None, why it could not be loaded)."""
    os.environ["SUMO_HOME"] = str(sumo_home())
    # libsumo imports traci. Load the real traci first, or the fallback would be left half-loaded.
    os.environ.pop("LIBSUMO_AS_TRACI", None)
    import traci  # noqa: F401

    os.environ["LIBSUMO_AS_TRACI"] = "quiet"
    if hasattr(os, "add_dll_directory"):
        for folder in (sumo_home() / "bin", Path(sys.prefix), Path(sys.prefix) / "Scripts"):
            if folder.exists():
                os.add_dll_directory(str(folder))
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            import libsumo
        return libsumo, None
    except Exception as exc:  # a missing DLL raises ImportError, a bad build can raise others
        return None, f"{type(exc).__name__}: {exc}"
    finally:
        os.environ.pop("LIBSUMO_AS_TRACI", None)


def backend_name(gui: bool = False) -> str:
    if gui or os.environ.get("RTRAFFIC_BACKEND") == "traci":
        return "traci"
    return "libsumo" if _libsumo()[0] else "traci"


def libsumo_problem() -> str | None:
    return _libsumo()[1]


def start(args: list[str], gui: bool = False):
    """Start SUMO and return ``(api, backend name)``. Close it with ``api.close()``."""
    name = backend_name(gui)
    if name == "libsumo":
        api = _libsumo()[0]
        api.start(["sumo", *args])
        return api, name
    import traci

    os.environ.update(tool_env())
    if gui:
        args = [*args, "--start", "--quit-on-end"]
    traci.start([binary("sumo-gui" if gui else "sumo"), *args], stdout=None)
    return traci, name


@lru_cache(None)
def sumo_version() -> str:
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version("eclipse-sumo")
    except PackageNotFoundError:
        import subprocess

        out = subprocess.run([binary(), "--version"], capture_output=True, text=True).stdout
        return out.splitlines()[0].split()[-1] if out else "unknown"
