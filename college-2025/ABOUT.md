# The 2025 college project

This folder is the original work of a student team at the Institute of Aeronautical Engineering, Hyderabad, April 2025. Every file listed in `SHA256SUMS.txt` is byte-for-byte unchanged. `PROJECT_REVIEW.md` and `START_WITH_OPUS.md` are later notes, written when the project was handed over for this rebuild. This note and the checksum list are new.

Run the old scripts from inside this folder, because they look for `simulation_files/` next to them.

The bundled map and the 1,184 trips still drive the current product. The tests check that its copies match these files.

## Where the saved scores came from

`scripts/reproduce_2025.py` replays the original experiment on SUMO 1.22. It matches the saved files to the last digit.

| Run | Travel time | Teleports | Matches |
| --- | --- | --- | --- |
| The network's own signals | 637.55 s | 341 | `results/baseline_summary.json` |
| Action 0 held on one signal, no model loaded | 534.79 s | 287 | `results/PPO_summary.json`, `A2C_summary.json`, `DQN_summary.json` |

The three saved models could only choose action 0. Their scores are exactly what holding that one light green produces with no model loaded, so they show no learning. Whether holding it even helps is untested. This traffic is very sensitive to the random seed, and each figure above is a single run. The 25%, 35%, 28% and 20% improvements in the abstract and slides do not match any saved result, so the current product does not repeat them.

The saved `avg_waiting_time` values are not seconds per vehicle. They add up a running counter every second, so a three-second wait counts as six. In the baseline run, vehicles stood still for 570 seconds on average. The saved figure is 80,536.
