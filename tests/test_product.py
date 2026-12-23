"""What a user touches: the archive, the command line and the Lab server."""

import json
import threading
import urllib.error
import urllib.request
from hashlib import sha256
from pathlib import Path

import pytest

from rtraffic import cli
from rtraffic.compare import compare, paired_interval
from rtraffic.scenario import Scenario
from rtraffic.server import Lab, Server, handler
from rtraffic.site import DATA

ROOT = Path(__file__).parent.parent
ARCHIVE = ROOT / "college-2025"


def test_college_files_are_untouched():
    for line in (ARCHIVE / "SHA256SUMS.txt").read_text(encoding="utf-8").splitlines():
        digest, name = line.split("  ", 1)
        assert sha256((ARCHIVE / name).read_bytes()).hexdigest() == digest, name


def test_the_product_uses_the_original_map_and_trips():
    for ours, theirs in (("hitech.net.xml", "Filtered.net.xml"), ("college_2025.rou.xml", "sim.rou.xml")):
        assert (DATA / ours).read_bytes() == (ARCHIVE / "simulation_files" / theirs).read_bytes()


def test_compare_is_matched_and_reproducible():
    s = Scenario(name="mini", volume=2000, minutes=2, clearance_minutes=6)
    a = compare([s], ["native", "pressure"], [1, 2], workers=2)
    b = compare([s], ["native", "pressure"], [1, 2], workers=1)
    assert a["scenarios"] == b["scenarios"]
    assert len(a["runs"]) == 4


def test_interval_covers_the_mean_and_needs_two_seeds():
    low, high = paired_interval([-3.0, -1.0, -2.0, -2.5])
    assert low <= -2.125 <= high < 0
    assert paired_interval([1.0])[0] != paired_interval([1.0])[0]  # NaN


@pytest.mark.parametrize("argv", [
    ["compare", "--scenario", "nowhere"], ["compare", "--volume", "0"], ["compare", "--share", "XX=2"],
    ["compare", "--scenario", "college-2025", "--volume", "900"],
])
def test_command_line_mistakes_get_one_clear_line(argv, capsys):
    assert cli.main(argv) == 2
    err = capsys.readouterr().err
    assert err.startswith("rtraffic: ") and "Traceback" not in err


@pytest.mark.parametrize("text,seeds", [("3", [1, 2, 3]), ("4-6", [4, 5, 6]), ("3,8", [3, 8])])
def test_seed_formats(text, seeds):
    assert cli._seeds(text) == seeds


@pytest.fixture(scope="module")
def lab():
    lab = Lab()
    server = Server(("127.0.0.1", 0), None)
    port = server.server_address[1]
    server.RequestHandlerClass = handler(lab, port)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{port}"
    server.shutdown()
    lab.pool.shutdown(cancel_futures=True)


def call(url, body=None, headers=None):
    data = None if body is None else body if isinstance(body, bytes) else json.dumps(body).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data, headers or {}), timeout=60) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def test_lab_serves_its_page_and_nothing_else(lab):
    assert b"ReinforcedTraffic Lab" in call(lab + "/")[1]
    for path in ("/../server.py", "/..%2fserver.py", "/data/tuned.json", "/nope"):
        assert call(lab + path)[0] == 404


def test_lab_refuses_other_websites(lab):
    assert call(lab + "/api/meta", headers={"Host": "evil.example"})[0] == 403
    assert call(lab + "/api/run", {"a": 1}, {"Origin": "https://evil.example"})[0] == 403


@pytest.mark.parametrize("body", [
    b"not json", [], {}, {"scenario": {"volume": -1}, "a": {"controller": "native"}, "b": {"controller": "fixed"}},
    {"a": {"controller": "rm"}, "b": {"controller": "fixed"}},
    {"a": {"controller": "fixed", "timing": {"min_green": 1}}, "b": {"controller": "fixed"}},
    {"a": {"controller": "fixed", "timing": {"nope": 1}}, "b": {"controller": "fixed"}},
    {"scenario": {"minutes": 90}, "a": {"controller": "native"}, "b": {"controller": "fixed"}},
])
def test_lab_rejects_bad_requests(lab, body):
    code, answer = call(lab + "/api/run", body)
    assert code == 400 and json.loads(answer)["error"]


def test_lab_runs_a_comparison(lab):
    import time

    body = {"scenario": {"volume": 1500, "minutes": 1, "clearance_minutes": 5}, "seed": 1,
            "a": {"controller": "native"}, "b": {"controller": "pressure", "timing": {"min_green": 12}}}
    code, answer = call(lab + "/api/run", body)
    assert code == 202
    job = json.loads(answer)["job"]
    assert call(lab + "/api/run", body)[0] == 409  # one at a time
    for _ in range(240):
        state = json.loads(call(f"{lab}/api/job/{job}")[1])
        if state["status"] != "running":
            break
        time.sleep(0.5)
    assert state["status"] == "done", state["error"]
    result = state["result"]
    assert result["a"]["manifest"]["demand_fingerprint"] == result["b"]["manifest"]["demand_fingerprint"]
    assert result["b"]["manifest"]["timing"]["min_green"] == 12
    replay = json.loads(call(f"{lab}/api/job/{job}/b")[1])
    assert len(replay["frames"]) == result["b"]["summary"]["simulated_s"]
    assert call(lab + "/api/job/unknown")[0] == 404
