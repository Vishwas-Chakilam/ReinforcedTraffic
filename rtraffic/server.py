"""The Lab: a local web page for running and replaying comparisons. Standard library only."""

from __future__ import annotations

import gzip
import json
import os
import threading
import time
import uuid
import webbrowser
from collections import OrderedDict
from concurrent.futures import ProcessPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from multiprocessing import get_context
from pathlib import Path

from . import __version__, backend
from .compare import TITLES, default_checkpoint, explain, make
from .geometry import drawing
from .parallel import _be_polite
from .scenario import PRESETS, Scenario
from .signals import Timing
from .sim import run
from .site import DATA, get_site

WEB = Path(__file__).parent / "web"
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8"}
MAX_BODY = 64_000


def run_side(job: dict):
    scenario = Scenario.from_dict(job["scenario"])
    return run(make(job["controller"], scenario.site), scenario, job["seed"], Timing(**job["timing"]), record=True)


def parse_request(body: dict) -> tuple[dict, dict]:
    """Check a request from the page and return the two sides as plain jobs."""
    if not isinstance(body, dict):
        raise ValueError("Expected a JSON object")
    scenario = Scenario.from_dict(body.get("scenario") or {})
    if scenario.demand_minutes > 60:
        raise ValueError("Keep runs in the Lab to 60 minutes of traffic or less")
    seed = body.get("seed", 1)
    if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed <= 1_000_000:
        raise ValueError("seed must be a whole number from 0 to 1,000,000")
    sides = []
    for key in ("a", "b"):
        side = body.get(key) or {}
        name = side.get("controller")
        if name not in TITLES:
            raise ValueError(f"Unknown controller {name!r}")
        if name == "dqn" and not default_checkpoint(scenario.site).exists():
            raise ValueError(f"There is no trained policy for {scenario.site} yet")
        timing = side.get("timing") or {}
        Timing(**timing)
        sides.append({"scenario": scenario.to_dict(), "seed": seed, "controller": name, "timing": timing})
    return sides[0], sides[1]


class Lab:
    def __init__(self):
        self.pool = ProcessPoolExecutor(2, mp_context=get_context("spawn"), initializer=_be_polite)
        self.jobs: OrderedDict[str, dict] = OrderedDict()
        self.lock = threading.Lock()

    def submit(self, body: dict) -> str:
        a, b = parse_request(body)
        with self.lock:
            if any(j["status"] == "running" for j in self.jobs.values()):
                raise RuntimeError("A comparison is already running. Wait for it to finish.")
            job_id = uuid.uuid4().hex[:12]
            self.jobs[job_id] = {"status": "running", "started": time.time()}
            while len(self.jobs) > 4:  # each replay is a few megabytes
                self.jobs.popitem(last=False)
        threading.Thread(target=self._work, args=(job_id, a, b), daemon=True).start()
        return job_id

    def _work(self, job_id: str, a: dict, b: dict) -> None:
        job = self.jobs[job_id]
        try:
            left, right = (f.result() for f in [self.pool.submit(run_side, s) for s in (a, b)])
            job["result"] = {
                "a": left.to_dict(vehicles=False), "b": right.to_dict(vehicles=False), "explanation": explain(left, right),
            }
            job["replay"] = {"a": left.replay, "b": right.replay}
            job["status"] = "done"
        except Exception as exc:
            job["error"] = f"{type(exc).__name__}: {exc}"
            job["status"] = "failed"

    def meta(self) -> dict:
        sites = {}
        for site_id in dict.fromkeys(s.site for s, _ in PRESETS.values()):
            site = get_site(site_id)
            sites[site_id] = {
                "title": site.title, "drawing": drawing(site_id), "entries": list(site.entries),
                "junctions": [{"id": j.id, "approaches": list(j.approaches), "stages": [s.name for s in j.stages]} for j in site.junctions],
                "trained": default_checkpoint(site_id).exists(),
            }
        benchmark = DATA / "benchmark.json"
        return {
            "version": __version__, "sumo": backend.sumo_version(), "backend": backend.backend_name(),
            "sites": sites, "controllers": TITLES, "timing": Timing().to_dict(),
            "presets": {k: {"scenario": s.to_dict(), "about": about} for k, (s, about) in PRESETS.items()},
            "benchmark": json.loads(benchmark.read_text(encoding="utf-8")) if benchmark.exists() else None,
        }


def handler(lab: Lab, port: int):
    allowed = {f"127.0.0.1:{port}", f"localhost:{port}"}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send(self, code: int, body: bytes, kind: str = "application/json") -> None:
            zipped = len(body) > 2000 and "gzip" in self.headers.get("Accept-Encoding", "")
            if zipped:
                body = gzip.compress(body, 5)
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            if zipped:
                self.send_header("Content-Encoding", "gzip")
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
                pass

        def _json(self, code: int, data) -> None:
            self._send(code, json.dumps(data).encode())

        def _trusted(self) -> bool:
            """Refuse other websites that try to reach this server through the user's browser."""
            origin = self.headers.get("Origin")
            ok = self.headers.get("Host") in allowed and (origin is None or origin.removeprefix("http://") in allowed)
            if not ok:
                self._json(403, {"error": "This server only answers its own page"})
            return ok

        def do_GET(self):
            if not self._trusted():
                return
            path = self.path.split("?")[0]
            if path == "/api/meta":
                return self._json(200, lab.meta())
            if path.startswith("/api/job/"):
                parts = path.split("/")[3:]
                job = lab.jobs.get(parts[0])
                if not job:
                    return self._json(404, {"error": "That run is no longer in memory. Run it again."})
                if len(parts) == 2 and parts[1] in ("a", "b") and "replay" in job:
                    return self._json(200, job["replay"][parts[1]])
                return self._json(200, {
                    "status": job["status"], "error": job.get("error"), "result": job.get("result"),
                    "elapsed": round(time.time() - job["started"], 1),
                })
            name = "index.html" if path == "/" else path.lstrip("/")
            files = {f.name: f for f in WEB.iterdir()}
            if name in files:
                return self._send(200, files[name].read_bytes(), TYPES.get(files[name].suffix, "application/octet-stream"))
            self._json(404, {"error": "Not found"})

        def do_POST(self):
            if not self._trusted():
                return
            if self.path != "/api/run":
                return self._json(404, {"error": "Not found"})
            try:
                length = int(self.headers.get("Content-Length") or 0)
                if not 0 < length <= MAX_BODY:
                    raise ValueError("Request body is empty or too large")
                self._json(202, {"job": lab.submit(json.loads(self.rfile.read(length)))})
            except RuntimeError as exc:
                self._json(409, {"error": str(exc)})
            except (ValueError, TypeError) as exc:
                self._json(400, {"error": str(exc)})

    return Handler


class Server(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows, address reuse would let a second Lab silently share the port.
    allow_reuse_address = os.name != "nt"


def serve(port: int = 8765, open_browser: bool = True) -> None:
    lab = Lab()
    try:
        server = Server(("127.0.0.1", port), handler(lab, port))
    except OSError:
        raise SystemExit(f"Port {port} is in use. Try: rtraffic lab --port {port + 1}")
    url = f"http://127.0.0.1:{port}/"
    print(f"ReinforcedTraffic Lab is running at {url}\nPress Ctrl+C to stop.", flush=True)
    if open_browser:
        threading.Timer(0.5, webbrowser.open, (url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        lab.pool.shutdown(wait=False, cancel_futures=True)
