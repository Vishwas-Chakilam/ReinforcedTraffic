"""Command line. Run ``rtraffic`` with no arguments for a quick demo."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from . import __version__


def _progress(done: int, total: int) -> None:
    if sys.stderr.isatty():
        print(f"\r  {done} of {total} runs", end="\n" if done == total else "", file=sys.stderr, flush=True)
    elif done == total or done % max(1, total // 10) == 0:
        print(f"  {done} of {total} runs", file=sys.stderr, flush=True)


def _seeds(text: str) -> list[int]:
    """'5' means seeds 1 to 5. '3,8' and '4-9' name them."""
    try:
        if "," in text:
            seeds = [int(x) for x in text.split(",") if x]
        elif "-" in text:
            low, high = map(int, text.split("-"))
            seeds = list(range(low, high + 1))
        else:
            seeds = list(range(1, int(text) + 1))
    except ValueError:
        raise argparse.ArgumentTypeError("use a count such as 5, a range such as 4-9, or a list such as 3,8")
    if not seeds or min(seeds) < 0:
        raise argparse.ArgumentTypeError("name at least one seed, none below zero")
    return seeds


def _controllers(text: str) -> list[str]:
    from .compare import TITLES

    names = list(TITLES) if text == "all" else [t.strip() for t in text.split(",")]
    for name in names:
        if name not in TITLES:
            raise argparse.ArgumentTypeError(f"unknown controller {name!r}, choose from {', '.join(TITLES)}")
    return list(dict.fromkeys(names))


def _scenario(args):
    from .scenario import load

    scenario = load(args.scenario)
    changes = {}
    if getattr(args, "volume", None) is not None:
        changes["volume"] = args.volume
    if getattr(args, "minutes", None) is not None:
        changes["minutes"] = args.minutes
    if getattr(args, "right_turns", None) is not None:
        changes["right_turns"] = args.right_turns
    for item in getattr(args, "share", None) or []:
        approach, _, weight = item.partition("=")
        changes.setdefault("shares", dict(scenario.shares))[approach] = float(weight)
    if changes:
        if scenario.demand != "generated":
            raise ValueError("The college-2025 traffic is a fixed file, so it cannot be changed")
        scenario = scenario.with_(**changes)
    return scenario


def cmd_demo(args) -> int:
    from .compare import TITLES, brief, explain, full_run, summarise, table
    from .parallel import run_all
    from .scenario import PRESETS

    scenario = PRESETS["busy"][0].with_(name="demo", minutes=8)
    trained = [n for n in TITLES if n != "dqn" or _has_policy("hitech")]
    print(f"{scenario.minutes:g} minutes of busy traffic at Hitech City Junction, the same vehicles for every controller.\n")
    jobs = [{"scenario": scenario.to_dict(), "seed": args.seed, "controller": c} for c in trained]
    results = dict(zip(trained, run_all(full_run, jobs, progress=_progress)))
    block = summarise(scenario, [brief(r) for r in results.values()], trained)
    print("\n" + table(block))
    best, worst = block["best"], max(block["table"], key=lambda c: block["table"][c]["mean_delay_s"])
    if best != worst:
        print(f"\nWhy {TITLES[best]} beat {TITLES[worst]} here:")
        for sentence in explain(results[worst], results[best])["text"]:
            print("  " + sentence)
    print("\nThis is one seed, so treat it as an example. Open the visual version with: rtraffic lab")
    return 0


def _has_policy(site: str) -> bool:
    from .compare import default_checkpoint

    return default_checkpoint(site).exists()


def cmd_lab(args) -> int:
    from .server import serve

    serve(args.port, not args.no_browser)
    return 0


def cmd_compare(args) -> int:
    from .benchmark import write_runs
    from .compare import compare, table

    scenario = _scenario(args)
    if "dqn" in args.controllers and not args.checkpoint and not _has_policy(scenario.site):
        if args.controllers == ["dqn"]:
            raise ValueError(f"There is no trained policy for {scenario.site}. Create one with: rtraffic train --site {scenario.site}")
        print(f"Leaving out dqn, because there is no trained policy for {scenario.site}.")
        args.controllers = [c for c in args.controllers if c != "dqn"]
    timing = {"min_green": args.min_green} if args.min_green else {}
    result = compare([scenario], args.controllers, args.seeds, checkpoint=args.checkpoint, timing=timing,
                     workers=args.workers, progress=_progress)
    print("\n" + table(result["scenarios"][0]))
    out = args.out or Path("runs") / f"{datetime.now():%Y%m%d-%H%M%S}-{scenario.name}"
    out.mkdir(parents=True, exist_ok=True)
    (out / "comparison.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
    write_runs(out / "runs.csv", result["runs"])
    print(f"\nSaved to {out}")
    return 0


def cmd_prove(args) -> int:
    from .prove import describe, prove

    proof = prove(_scenario(args), args.seed, args.at, args.watch)
    print(describe(proof))
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(proof, indent=1), encoding="utf-8")
    return 0


def cmd_train(args) -> int:
    from .train import train

    out = args.out or Path("runs") / f"{args.site}_dqn.npz"
    record = train(out, episodes=args.episodes, site=args.site, seed=args.seed, workers=args.workers, resume=args.resume,
                   validate_every=args.validate_every, validation_runs=args.validation_runs, minutes=args.minutes,
                   max_minutes=args.max_minutes, say=lambda *a: print(*a, flush=True))
    print(f"\nBest validation delay {record['best_validation_delay_s']} s after {record['episodes']} episodes. Saved to {out}")
    print(f"Compare it with: rtraffic compare --controllers fixed,pressure,dqn --checkpoint {out}")
    return 0


def cmd_tune(args) -> int:
    from .train import tune

    record = tune(args.site, args.scenarios, args.workers)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(record, indent=1), encoding="utf-8")
    print(f"Saved to {args.out}")
    return 0


def cmd_benchmark(args) -> int:
    from .benchmark import benchmark

    benchmark(args.out, args.seeds, args.workers, _progress)
    print(f"\nSaved to {args.out}")
    return 0


def cmd_watch(args) -> int:
    from .compare import make
    from .sim import run

    scenario = _scenario(args)
    result = run(make(args.controller, scenario.site, args.checkpoint), scenario, args.seed, gui=True)
    print(json.dumps(result.summary, indent=2))
    return 0


def cmd_scenarios(args) -> int:
    from .scenario import PRESETS

    for name, (_, about) in PRESETS.items():
        print(f"  {name:<15}{about}")
    return 0


def cmd_doctor(args) -> int:
    from . import backend
    from .controllers import Native
    from .parallel import default_workers
    from .scenario import Scenario
    from .sim import run

    print(f"ReinforcedTraffic {__version__}, Python {sys.version.split()[0]}")
    print(f"SUMO {backend.sumo_version()} in {backend.sumo_home()}")
    name = backend.backend_name()
    print(f"Simulator link: {name}" + ("" if name == "libsumo" else f" (the slower fallback; libsumo said: {backend.libsumo_problem()})"))
    print(f"Parallel runs: {default_workers()}")
    result = run(Native(), Scenario(volume=600, minutes=1, clearance_minutes=5), 1)
    s = result.summary
    print(f"Test run: {s['completed']} of {s['demand']} trips completed in {result.manifest['wall_seconds']} s")
    return 0 if s["completed"] else 1


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="rtraffic", description="Compare traffic-signal controllers on the same traffic.")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="command")

    def add(name, fn, text):
        q = sub.add_parser(name, help=text, description=text)
        q.set_defaults(fn=fn)
        return q

    def traffic(q):
        q.add_argument("--scenario", default="busy", help="a preset name or a scenario .json file")
        q.add_argument("--volume", type=int, help="vehicles per hour")
        q.add_argument("--minutes", type=float, help="minutes of arriving traffic")
        q.add_argument("--right-turns", type=float, help="share of drivers turning right, 0 to 0.8")
        q.add_argument("--share", action="append", metavar="NE=3", help="relative traffic on one approach, repeatable")

    q = add("demo", cmd_demo, "a quick comparison in the terminal")
    q.add_argument("--seed", type=int, default=1)
    q = add("lab", cmd_lab, "open the visual Lab in a browser")
    q.add_argument("--port", type=int, default=8765)
    q.add_argument("--no-browser", action="store_true")
    q = add("compare", cmd_compare, "compare controllers over matched seeds")
    traffic(q)
    q.add_argument("--controllers", type=_controllers, default="all", help="comma-separated, or all")
    q.add_argument("--seeds", type=_seeds, default="5", help="5 for seeds 1 to 5, or 4-9, or 3,8")
    q.add_argument("--min-green", type=int)
    q.add_argument("--checkpoint", help="a trained policy to use for dqn")
    q.add_argument("--workers", type=int)
    q.add_argument("--out", type=Path)
    q = add("prove", cmd_prove, "show that one decision changes the traffic")
    traffic(q)
    q.add_argument("--seed", type=int, default=7)
    q.add_argument("--at", type=int, default=180, help="second at which one run switches")
    q.add_argument("--watch", type=int, default=45, help="seconds to follow afterwards")
    q.add_argument("--out", type=Path)
    q = add("train", cmd_train, "train a policy")
    q.add_argument("--episodes", type=int, default=600)
    q.add_argument("--site", default="hitech")
    q.add_argument("--minutes", type=float, default=10, help="minutes of traffic in each episode")
    q.add_argument("--max-minutes", type=float, help="stop after this much real time")
    q.add_argument("--validate-every", type=int, default=60)
    q.add_argument("--validation-runs", type=int, default=12)
    q.add_argument("--seed", type=int, default=0)
    q.add_argument("--resume", type=Path, help="continue from a checkpoint")
    q.add_argument("--workers", type=int)
    q.add_argument("--out", type=Path)
    q = add("tune", cmd_tune, "search settings for the simple controllers on training traffic")
    q.add_argument("--site", default="hitech")
    q.add_argument("--scenarios", type=int, default=8)
    q.add_argument("--workers", type=int)
    q.add_argument("--out", type=Path, default=Path("runs/tuning.json"))
    q = add("benchmark", cmd_benchmark, "rerun the published benchmark")
    q.add_argument("--seeds", type=int, default=8)
    q.add_argument("--workers", type=int)
    q.add_argument("--out", type=Path, default=Path("runs/benchmark"))
    q = add("watch", cmd_watch, "watch one controller in SUMO's own window")
    traffic(q)
    q.add_argument("--controller", default="pressure")
    q.add_argument("--seed", type=int, default=1)
    q.add_argument("--checkpoint")
    add("scenarios", cmd_scenarios, "list the traffic presets")
    add("doctor", cmd_doctor, "check that SUMO works on this machine")
    return p


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    p = parser()
    args = p.parse_args(argv)
    if not args.command:
        args = p.parse_args(["demo"])
    try:
        return args.fn(args)
    except (ValueError, RuntimeError, FileNotFoundError) as exc:
        print(f"rtraffic: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\nStopped.", file=sys.stderr)
        return 130
