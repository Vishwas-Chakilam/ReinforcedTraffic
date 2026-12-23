"""The slower TraCI link has to work even after libsumo was tried, because that is when it is needed."""

import os
import subprocess
import sys

import pytest

RUN = """
from rtraffic import backend
from rtraffic.controllers import Native
from rtraffic.scenario import Scenario
from rtraffic.sim import run
{before}
name = backend.backend_name()
result = run(Native(), Scenario(volume=600, minutes=1, clearance_minutes=5), 1)
print("used", name)
"""


@pytest.mark.parametrize("before, env", [
    ("backend._libsumo()", {"RTRAFFIC_BACKEND": "traci"}),
    ("import sys; sys.modules['libsumo'] = None", {}),  # what a libsumo that cannot load looks like
])
def test_traci_works_after_libsumo_was_tried(before, env):
    done = subprocess.run([sys.executable, "-c", RUN.format(before=before)], env={**os.environ, **env},
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    assert "used traci" in done.stdout
