# Status

A short record for whoever picks this up next. Last updated 23 December 2026.

## What runs

Checked on Windows 11 with Python 3.12 and SUMO 1.29.0:

| Check | Command | Result |
| --- | --- | --- |
| Install in an empty folder | `python -m venv .venv`, `pip install .` | Works, 100 s |
| Demo | `rtraffic` | Four controllers, one seed, 5 s |
| Lab | `rtraffic lab` | Run, replay and Benchmark tab work in Edge from the clean install |
| Tests | `pytest` | 79 passed. Also 79 on Ubuntu with Python 3.10. GitHub repeats them on Windows and Ubuntu after every push |
| Train, resume, compare | `rtraffic train`, `train --resume`, `compare --checkpoint` | 16 episodes, then 16 more: the weights keep changing and the checkpoint reloads |
| Control changes traffic | `rtraffic prove` | Works from the clean install. Saved in `evidence/control-proof.json` |
| Reproduce part of the benchmark | `rtraffic compare --scenario surge --seeds 5` | From the clean install, all 20 runs match the published rows exactly |
| Benchmark | `rtraffic benchmark` | 256 runs, saved in `evidence/benchmark-runs.csv` |

An earlier build also installed and ran on Python 3.13, and passed `rtraffic doctor` on 3.10.

## Not checked

- macOS, and the Lab in a browser on Linux.
- Whether a second training seed gives a policy as good as this one.
- Real traffic. There are no observed counts for this junction.

## How the published files were made

```
rtraffic tune
rtraffic train --episodes 420 --workers 4
python scripts/publish.py settings policy
rtraffic benchmark
python scripts/publish.py benchmark
```

Training took about 6 minutes on a laptop. Repeating it exactly needs the same number of workers.

The corridor uses Hitech City's settings and has not been tuned. The packaged policy was trained only at Hitech City. On three corridor seeds it averaged 27.5 s of delay, against 25.6 s for `pressure` and 54.0 s for the native program.

## Next

1. Count traffic at the real junction, even for one hour, and replace the assumed volumes and turning shares.
2. Import the map again with left-hand driving, so the south-east approach gets its proper lanes. Then tune, train and benchmark again.
3. Train with several seeds and report the spread.
4. Penalise long individual waits in training, since the policy's worst waits are longer than the simple rule's in heavy traffic.
