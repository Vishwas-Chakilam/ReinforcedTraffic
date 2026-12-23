# ReinforcedTraffic

**Can a small neural network run a busy junction better than a clock?** Try it on your laptop, on a simulation of Hitech City Junction in Hyderabad.

[![tests](https://github.com/Vishwas-Chakilam/ReinforcedTraffic/actions/workflows/tests.yml/badge.svg)](https://github.com/Vishwas-Chakilam/ReinforcedTraffic/actions/workflows/tests.yml)
![Python 3.10 to 3.13](https://img.shields.io/badge/python-3.10%20to%203.13-3776ab)
![SUMO 1.29](https://img.shields.io/badge/SUMO-1.29-2f7d32)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

![The same vehicles under two controllers. The south-east queue grows under the native program and stays shorter under the trained policy.](docs/replay.gif)

*The same vehicles, two controllers. Left: the signal program that came with the map. Right: a policy trained by reinforcement learning. Busy traffic, 2,600 vehicles per hour, seed 1. Red vehicles are queued.*

ReinforcedTraffic sends identical traffic through four signal controllers, measures how long drivers are delayed, and shows you why one did better. It needs no GPU, no deep-learning framework and no separate SUMO install.

## Quick start

You need Python 3.10 to 3.13.

```
git clone https://github.com/Vishwas-Chakilam/ReinforcedTraffic.git
cd ReinforcedTraffic
python -m venv .venv
.venv\Scripts\activate          # macOS and Linux: source .venv/bin/activate
pip install .
rtraffic lab
```

The Lab opens in your browser. Prefer the terminal? Run `rtraffic` for a comparison that takes a few seconds. If anything looks wrong, `rtraffic doctor` checks the install.

## The Lab

![The Lab comparing the native program with the trained policy](docs/lab.png)

1. Pick a traffic pattern and two controllers, then press **Run comparison**.
2. Watch both replays side by side, with the queue on every approach and the reason for each switch.
3. Change one thing, such as the volume, one approach's share or the minimum green, and run it again.

**Your runs** keeps a list of what you changed and what happened.

## What it found

![Average delay against traffic volume for four controllers](docs/benchmark.png)

Average delay per vehicle in seconds, over eight matched seeds of traffic never used for training or tuning. **Bold** marks a controller clearly ahead of all the others, meaning the 95% interval of its lead over each one excludes zero.

| Traffic | Native program | Fixed two-stage | Queue-responsive | Trained policy (DQN) |
| --- | ---: | ---: | ---: | ---: |
| 800 vehicles per hour | **14.5** | 24.4 | 19.2 | 22.6 |
| 1,400 | 24.1 | 27.3 | 23.2 | 24.4 |
| 2,000 | 83.2 | 37.1 | 36.3 | 37.1 |
| 2,600 | 162.3 | 84.0 | 85.8 | **74.4** |
| 3,200 | 230.3 | 147.2 | 132.1 | 123.4 |
| One-sided (half from one approach) | 60.9 | 109.4 | 45.0 | 45.6 |
| Surge (one approach triples) | 98.1 | 56.8 | 56.6 | **48.1** |
| Right-turners | 145.2 | 101.7 | 93.6 | 89.1 |

- **The trained policy is not a clean win over a simple rule.** Against the queue-responsive controller, its delay is clearly lower in two settings (2,600 and surge), clearly higher in two (800 and 1,400), and too close to call in four.
- **Light traffic does not need stages.** At 800 vehicles per hour the native program wins on every seed, because stopping traffic costs more than the conflicts it prevents. From 2,000 up it falls far behind.
- **A lower average can hide longer waits.** At 3,200 vehicles per hour, one driver in twenty stands still for 356 seconds or more under the trained policy, against 245 under the queue-responsive rule.
- **A fixed clock suffers when traffic is lopsided.** It is the worst of the four on one-sided traffic.

This describes one policy from one training seed, and another training run could land differently. Every run is in [`benchmark-runs.csv`](docs/evidence/benchmark-runs.csv), and `rtraffic benchmark` repeats all 256 simulations.

## How it works

```mermaid
flowchart LR
    A[Traffic scenario<br/>and seed] --> B[SUMO<br/>simulation]
    B -->|queues and waits<br/>on each approach| C[Controller]
    C -->|which approaches<br/>should go| D[Safety engine]
    D -->|green, yellow,<br/>all-red| B
    B --> E[Delay, queues,<br/>unfinished trips]
    E --> F[Lab and<br/>comparison]
```

Every five seconds a controller looks at the queues and may choose a **stage**, meaning which approaches go together: an opposing pair or a single approach.

| Controller | Name in commands | How it decides |
| --- | --- | --- |
| Native program | `native` | Runs the signal programs that came with the map, untouched |
| Fixed two-stage | `fixed` | Alternates the two opposing pairs on a tuned clock |
| Queue-responsive | `pressure` | Serves the stage with the most vehicles queued and arriving |
| Trained policy | `dqn` | Estimates the delay each stage would lead to and picks the lowest |

**The native program** leaves all four main approaches green together for 79 of every 90 seconds, and drivers sort out the crossing by giving way. The other three controllers treat the four main signals as one junction. The slip roads keep their native program in every run.

**The safety engine** is the only code that sets the lights for those three. It holds each green for at least 10 seconds, shows 4 seconds of yellow and 2 of all-red before a conflicting approach starts, and forces a switch to any approach with a queue that has been red for 120 seconds. A separate check reads the lights back from SUMO every second.

**The trained policy** is a Double DQN, a method that learns by trial and error which choices lead to less delay later. It sees 31 numbers, including the queue, the longest wait and the light on each approach. It has two hidden layers of 96 units. The network, its gradients and the learning rule fit in about 200 lines of NumPy, in [`dqn.py`](rtraffic/dqn.py).

### See one decision change the traffic

```
rtraffic prove
```

This runs identical traffic twice, holds the green in one run and switches it in the other, then lists the vehicles that got through because of it.

## Commands

| Command | Use |
| --- | --- |
| `rtraffic` | Compare all four controllers in the terminal |
| `rtraffic lab` | Open the visual version |
| `rtraffic scenarios` | List the traffic patterns |
| `rtraffic compare --scenario surge --seeds 5` | Compare over five matched seeds |
| `rtraffic compare --volume 3200 --share SE=2` | Change the traffic from the command line |
| `rtraffic watch --controller dqn` | Watch in SUMO's own window |
| `rtraffic benchmark` | Repeat the full benchmark |

Each saved comparison records its inputs, versions, seeds and per-run numbers under `runs/`.

## Train your own

```
rtraffic train --episodes 100
rtraffic compare --checkpoint runs/hitech_dqn.npz
```

Add `--resume runs/hitech_dqn.npz` to continue a run. Learning starts after about 12 episodes. The packaged policy took 420 episodes, about 6 minutes on a laptop with `--workers 4`.

To try a different algorithm, install with `pip install .[gym]` and use the Gymnasium environment in [`env.py`](rtraffic/env.py).

## How results are measured

- **Delay** is the time a trip loses against driving freely, plus any time spent waiting to enter the map. It counts every vehicle, including those that never finish.
- **Wait** is time standing still, plus time waiting to enter the map. **Queued** means slower than 5 km/h.
- Unfinished trips, vehicles that never entered and teleports (stuck vehicles that SUMO moved on) are always reported.
- The same seed gives every controller the same vehicles.
- Training, checkpoint selection and testing use separate seeds. The one-sided, surge and right-turners patterns are also more extreme than anything in training.

## What this cannot tell you

- **It does not predict Hyderabad.** Nobody has counted traffic at the real junction for this project. The volumes and turning shares are assumptions, so results compare controllers on this model only.
- **The map has a flaw.** It was imported without its left-hand-driving setting. On the south-east approach, everyone going straight or right shares one lane, which is why it struggles under most controllers.
- **Drivers are too orderly.** They are SUMO's standard cars and motorcycles, keeping to lanes.

## Working on the code

```
pip install -e .[dev]
pytest
```

| Path | What is there |
| --- | --- |
| [`rtraffic/sim.py`](rtraffic/sim.py) | The shared runner and all measurements |
| [`rtraffic/scenario.py`](rtraffic/scenario.py) | Traffic patterns and vehicle generation |
| [`rtraffic/signals.py`](rtraffic/signals.py) | The safety engine and the independent check |
| [`rtraffic/controllers.py`](rtraffic/controllers.py) | The simple controllers |
| [`rtraffic/dqn.py`](rtraffic/dqn.py), [`train.py`](rtraffic/train.py) | The learned controller, training and tuning |
| [`rtraffic/compare.py`](rtraffic/compare.py), [`benchmark.py`](rtraffic/benchmark.py) | Matched comparisons and the benchmark |
| [`rtraffic/server.py`](rtraffic/server.py), [`web/`](rtraffic/web/) | The Lab |
| [`docs/STATUS.md`](docs/STATUS.md) | What has been checked, what has not, and what to do next |
| [`college-2025/`](college-2025/ABOUT.md) | The original project, unchanged |

New to the code? Read `controllers.py` first, then `scenario.py`, `signals.py`, `sim.py` and `dqn.py`.

## Where it came from

ReinforcedTraffic began in April 2025 as a team project at the Institute of Aeronautical Engineering, Hyderabad. The original map, trips, code, models and slides are in [`college-2025/`](college-2025/ABOUT.md), along with what we learned by reproducing the results. The current version was rebuilt with AI assistance from Claude Code.

## License

The code is under the [MIT License](LICENSE). The junction map is not: it is map data © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors, available under the Open Database License. Simulation by [Eclipse SUMO](https://eclipse.dev/sumo/).
