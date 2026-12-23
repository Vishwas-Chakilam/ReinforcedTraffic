"""Score the simple controllers on the validation scenarios used to pick DQN checkpoints.

    python scripts/score_validation.py

Gives the training curve something to be compared with. It does not touch the test seeds.
"""

import statistics

from rtraffic.compare import tuned
from rtraffic.parallel import run_all
from rtraffic.train import VALIDATION_SEEDS, score

if __name__ == "__main__":
    settings = tuned().get("hitech", {})
    seeds = VALIDATION_SEEDS[:12]
    for kind in ("fixed", "pressure"):
        delays = run_all(score, [(kind, settings.get(kind, {}), s, "hitech") for s in seeds])
        print(f"{kind:<10}{statistics.fmean(delays):6.1f} s  {settings.get(kind)}")
