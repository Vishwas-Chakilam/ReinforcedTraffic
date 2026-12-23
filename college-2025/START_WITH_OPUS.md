# Rebuild ReinforcedTraffic

I built this project in college to explore whether adaptive signals could reduce waiting at Hitech City Junction in Hyderabad. Give it a second life as a product someone else would choose to use. You own product direction, architecture, implementation, and verification. Work directly in this folder. You can replace the training stack, redesign the scenario, build an interface, and add features when they improve the experience. Preserve the authors’ credit, original inputs, and historical artifacts so the work remains traceable.

## The experience to deliver

Start with this user story. A transport student or engineer opens the project on an ordinary laptop, runs a short experiment, sees which approaches received green, compares two controllers under the same traffic demand, and can explain both the result and its limits. They can change one thing and repeat the comparison. Choose a stronger audience or workflow if the project evidence points there. Explain that decision briefly and build it.

Read [the project review](PROJECT_REVIEW.md), then inspect the source and assets behind the decisions you are making. Give me a short initial direction and move into implementation. Make routine, reversible decisions yourself. Give me an update when a significant finding changes the design or a long experiment starts. Work through recoverable failures and keep delivering while a slow job runs. Ask me when an external commitment, paid resource, or irreversible loss genuinely requires my decision.

## Establish that control works

Before a long training run, trace a decision from the policy through TraCI to the movement a driver experiences. The shipped policies each have one available action. The supplied network has eight signal programs, and some have only a green, yellow, and red sequence for the links they control. Inspect the controlled links and movements. Simply exposing every raw phase index could train a policy to hold red or skip clearance. Choose a meaningful control unit and decision interval. Show two legal decisions producing distinct signal traces on the same demand. Verify minimum green and clearance behavior, and show what governs the other signals. If the original topology cannot support the desired experiment, ship a small, understandable reference intersection and explain the role the Hyderabad map can credibly play.

## Make comparisons trustworthy

Build a common runner for the native SUMO program, a sensible demand-responsive heuristic, and at least one trainable policy. Give each controller the same demand, control scope, horizon, and measurement rules. Define waiting time in seconds, completion rate, queue and travel-time metrics, and account for teleports and vehicles still waiting to enter or finish. Check measurements against a hand-verifiable trace or SUMO trip output. A low average among a few completed trips can conceal gridlock.

Provide a fast headless demonstration and a separately reproducible training/evaluation path. Record scenario, seed, controller, versions, and stopping reason with each run. Evaluate on held-out demand and matched seeds before drawing comparative conclusions. Report variation and compute budget. An honest result where a simple controller wins is valuable. Give me enough evidence to reproduce it.

## Take the product further

Once the comparison works, use your judgment to pursue the most valuable next improvement and ship it. For instance, if an average hides a starved approach, let the user inspect that approach over time. If controllers trade places as demand changes, let the user explore where that happens. A replay, scenario editor, multi-junction strategy, or a different idea can earn its place by answering a real user question. Take promising ideas through implementation and use them yourself. You have latitude to go beyond these examples.

## Finish through the user's entry point

Run the documented setup and demo from a clean environment where feasible. Exercise a real SUMO run, a short train/save/load/evaluate cycle, and the comparison a first-time user sees. Include focused regression tests for action selection, phase transitions, measurement, and reproducibility. Preserve an example run with its inputs and commands. For multi-session work, leave a compact record of what runs, the last verified result, and the next command, then continue while the environment permits.

At handoff, tell me what I can do with the product, the exact quickest way to try it, one result you measured, and the most consequential remaining limitation. Identify which checks actually ran. I want working software and evidence I can inspect.
