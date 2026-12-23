"use strict";
const $ = (id) => document.getElementById(id);
const el = (tag, attrs = {}, ...kids) => {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) k in node && k !== "list" ? (node[k] = v) : node.setAttribute(k, v);
  node.append(...kids);
  return node;
};
const svg = (tag, attrs = {}, ...kids) => {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  node.append(...kids);
  return node;
};
const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const mmss = (t) => `${Math.floor(t / 60)}:${String(Math.floor(t % 60)).padStart(2, "0")}`;
const secs = (x) => `${x.toFixed(x < 10 ? 1 : 0)} s`;

let meta, base, shown = null;
const history = [];

async function api(path, body) {
  const response = await fetch(path, body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {});
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || `The server answered ${response.status}`);
  return data;
}

// ---------------------------------------------------------------- tabs
const TABS = ["lab", "bench", "about"];
function openTab(name) {
  for (const t of TABS) {
    $(t).hidden = t !== name;
    $("tab-" + t).setAttribute("aria-selected", t === name);
    $("tab-" + t).tabIndex = t === name ? 0 : -1;
  }
}
TABS.forEach((t, i) => {
  $("tab-" + t).onclick = () => openTab(t);
  $("tab-" + t).onkeydown = (e) => {
    const step = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
    if (!step) return;
    const next = TABS[(i + step + TABS.length) % TABS.length];
    openTab(next);
    $("tab-" + next).focus();
  };
});

// ---------------------------------------------------------------- controls
function fillControls(scenario) {
  base = scenario;
  const site = meta.sites[scenario.site], generated = scenario.demand === "generated";
  $("demand").hidden = !generated;
  $("volume").value = scenario.volume;
  $("right").value = Math.round(scenario.right_turns * 100);
  $("two").value = Math.round(scenario.two_wheelers * 100);
  $("minutes").value = scenario.minutes;
  $("surge").replaceChildren(el("option", { value: "" }, "None"), ...site.entries.map((a) => el("option", { value: a }, a)));
  $("surge").value = scenario.surge_approach || "";
  $("surge-factor").value = scenario.surge_approach ? scenario.surge_factor : 2;
  $("shares").replaceChildren(...site.entries.map((a) =>
    el("label", { className: "share" }, a,
      el("input", { type: "range", min: 0, max: 5, step: 0.5, value: scenario.shares[a] ?? 1, name: a, oninput: labels }),
      el("output"))));
  for (const side of ["a", "b"]) {
    const keep = $("ctl-" + side).value;
    const options = Object.entries(meta.controllers).filter(([k]) => k !== "dqn" || site.trained);
    $("ctl-" + side).replaceChildren(...options.map(([k, title]) => el("option", { value: k }, title)));
    $("ctl-" + side).value = options.some(([k]) => k === keep) ? keep : side === "a" ? "native" : options.at(-1)[0];
    lockGreen(side);
  }
  labels();
}
function lockGreen(side) {
  $("mg-" + side).disabled = $("ctl-" + side).value === "native";
}
function shares() {
  return Object.fromEntries([...$("shares").querySelectorAll("input")].map((i) => [i.name, Number(i.value)]));
}
function labels() {
  $("volume-out").value = Number($("volume").value).toLocaleString("en");
  $("right-out").value = $("right").value + "%";
  $("two-out").value = $("two").value + "%";
  const s = shares(), total = Object.values(s).reduce((x, y) => x + y, 0);
  for (const row of $("shares").children) row.querySelector("output").value = total ? Math.round((100 * s[row.querySelector("input").name]) / total) + "%" : "0%";
}
function readControls() {
  let scenario = { ...base };
  if (base.demand === "generated") {
    const surge = $("surge").value || null, now = shares();
    // Leave untouched shares out, so an unedited preset stays identical to the command line's.
    const weights = Object.fromEntries(Object.entries(now).filter(([a, v]) => v !== 1 || a in base.shares));
    scenario = {
      ...base, volume: Number($("volume").value), shares: weights,
      right_turns: Number($("right").value) / 100, two_wheelers: Number($("two").value) / 100,
      surge_approach: surge, surge_factor: surge ? Number($("surge-factor").value) : 1, minutes: Number($("minutes").value),
    };
    if (scenario.right_turns + scenario.left_turns > 1) scenario.left_turns = 1 - scenario.right_turns;
  }
  const side = (s) => ({
    controller: $("ctl-" + s).value,
    timing: $("ctl-" + s).value === "native" ? {} : { min_green: Number($("mg-" + s).value) },
  });
  return { scenario, seed: Number($("seed").value), a: side("a"), b: side("b") };
}

function status(text, bad = false) {
  $("status").textContent = text;
  $("status").className = bad ? "error" : "";
}

$("controls").onsubmit = async (event) => {
  event.preventDefault();
  const request = readControls();
  $("run").disabled = true;
  try {
    const { job } = await api("/api/run", request);
    let state;
    do {
      await new Promise((r) => setTimeout(r, 500));
      state = await api("/api/job/" + job);
      status(`Simulating both controllers, ${Math.round(state.elapsed)} s`);
    } while (state.status === "running");
    if (state.status === "failed") throw new Error(state.error);
    const [a, b] = await Promise.all(["a", "b"].map((s) => api(`/api/job/${job}/${s}`)));
    const run = { request, result: state.result, replay: { a, b } };
    history.unshift(run);
    history.slice(3).forEach((h) => delete h.replay); // replays are large, so keep the latest three
    show(run);
    status(`Finished in ${Math.round(state.elapsed)} s`);
  } catch (error) {
    status(error instanceof TypeError ? "The Lab server is not answering. Start it again with: rtraffic lab" : error.message, true);
  } finally {
    $("run").disabled = false;
  }
};

// ---------------------------------------------------------------- results
const title = (run, side) => {
  const { controller, timing } = run.request[side];
  const custom = timing.min_green && timing.min_green !== meta.timing.min_green ? `, min green ${timing.min_green} s` : "";
  return meta.controllers[controller] + custom;
};

function show(run) {
  shown = run;
  $("empty").hidden = true;
  $("filled").hidden = false;
  const { a, b, explanation } = run.result;
  verdict(run, a, b, explanation);
  $("name-a").textContent = title(run, "a");
  $("name-b").textContent = title(run, "b");
  player.load(run);
  charts(run);
  logs(run);
  drawHistory();
}

function verdict(run, a, b, why) {
  const rows = [
    ["Average delay", "mean_delay_s", secs, 1], ["Average time standing still", "mean_wait_s", secs, 1],
    ["Worst 5% stood still at least", "p95_wait_s", secs, 1], ["Average queue", "mean_queue_veh", (x) => `${x.toFixed(1)} vehicles`, 1],
    ["Longest queue, all approaches", "max_queue_veh", (x) => `${x} vehicles`, 1],
    ["Trips completed", "completed", (x, s) => `${x} of ${s.demand}`, -1],
    ["Unfinished on the map", "unfinished_inside", String, 1], ["Never got onto the map", "never_entered", String, 1],
    ["Teleports (SUMO removed a stuck vehicle)", "teleports", String, 1], ["Stage changes", "stage_changes", (x) => String(x), 0],
  ];
  const cell = (s, other, [, key, format, sign]) =>
    el("td", { className: "num" + (sign && (s[key] - other[key]) * sign < 0 ? " best" : "") }, format(s[key], s));
  const approaches = Object.entries(why.effect).map(([name, e]) =>
    el("tr", {}, el("th", { scope: "row" }, `Delay from ${name}`),
      el("td", { className: "num" + (e.delay[0] < e.delay[1] ? " best" : "") }, secs(e.delay[0])),
      el("td", { className: "num" + (e.delay[1] < e.delay[0] ? " best" : "") }, secs(e.delay[1]))));
  const [lead, ...rest] = why.text;
  const s = run.request.scenario;
  const traffic = s.demand === "generated" ? `${s.name}, ${s.volume.toLocaleString("en")} vehicles per hour for ${s.minutes} minutes` : "The college project's original trips";
  $("verdict").replaceChildren(
    el("p", { className: "note" }, `${traffic}, seed ${run.request.seed}`),
    el("p", { className: "lead" }, lead),
    el("ul", {}, ...rest.map((t) => el("li", {}, t))),
    el("div", { className: "scroll" }, el("table", {},
      el("thead", {}, el("tr", {}, el("th", {}, ""), ...["a", "b"].map((s) => el("th", { className: "num" }, el("i", { className: "key " + s }), title(run, s))))),
      el("tbody", {}, ...rows.map((r) => el("tr", {}, el("th", { scope: "row" }, r[0]), cell(a.summary, b.summary, r), cell(b.summary, a.summary, r))), ...approaches))),
    el("p", { className: "note" }, `One seed is one day of traffic. Try other seeds before trusting a small gap. Demand ${a.manifest.demand_fingerprint}, SUMO ${a.manifest.sumo_version}.`),
  );
}

function changed(run, previous) {
  if (!previous) return "First run";
  const now = run.request, old = previous.request, out = [], s = now.scenario, o = old.scenario;
  if (s.name !== o.name) out.push(`traffic ${s.name}`);
  for (const [key, label] of [["volume", "volume"], ["right_turns", "right turns"], ["two_wheelers", "two-wheelers"], ["minutes", "minutes"], ["surge_approach", "surge"], ["surge_factor", "surge size"]])
    if (s[key] !== o[key]) out.push(`${label} ${o[key] ?? "none"} to ${s[key] ?? "none"}`);
  for (const k of new Set([...Object.keys(s.shares), ...Object.keys(o.shares)]))
    if ((s.shares[k] ?? 1) !== (o.shares[k] ?? 1)) out.push(`${k} weight ${o.shares[k] ?? 1} to ${s.shares[k] ?? 1}`);
  if (now.seed !== old.seed) out.push(`seed ${old.seed} to ${now.seed}`);
  for (const side of ["a", "b"]) if (title(run, side) !== title(previous, side)) out.push(`${side.toUpperCase()} is now ${title(run, side)}`);
  return out.join(", ") || "Nothing";
}

function drawHistory() {
  $("history").hidden = false;
  $("history").querySelector("tbody").replaceChildren(...history.map((run, i) => {
    const { a, b } = run.result;
    const action = run === shown ? "Showing" : run.replay ? el("button", { type: "button", onclick: () => show(run) }, "Show") : "";
    return el("tr", {}, el("td", {}, String(history.length - i)), el("td", {}, changed(run, history[i + 1])),
      el("td", {}, title(run, "a")), el("td", { className: "num" }, secs(a.summary.mean_delay_s)),
      el("td", {}, title(run, "b")), el("td", { className: "num" }, secs(b.summary.mean_delay_s)), el("td", {}, action));
  }));
}

// ---------------------------------------------------------------- replay
const player = {
  t: 0, end: 0, playing: false, last: 0,
  load(run) {
    this.run = run;
    this.end = Math.max(run.replay.a.frames.length, run.replay.b.frames.length) - 1;
    this.t = Math.min(run.result.explanation.diverged_at ?? 0, this.end);
    $("scrub").max = this.end;
    // A corridor is long and thin, so its two replays sit one above the other.
    const site = meta.sites[run.request.scenario.site], long = site.junctions.length > 1;
    $("maps").classList.toggle("stack", long);
    $("maps").style.setProperty("--shape", long ? site.drawing.width / site.drawing.height : 1.12);
    $("zoom").hidden = long;
    this.maps = { a: new Map2D("a", run), b: new Map2D("b", run) };
    this.draw();
  },
  seek(t) { this.t = Math.max(0, Math.min(this.end, t)); this.draw(); },
  toggle(on = !this.playing) {
    if (on && this.t >= this.end) this.t = 0;
    this.playing = on;
    $("play").textContent = on ? "Pause" : "Play";
    this.last = performance.now();
    if (on) requestAnimationFrame((n) => this.tick(n));
  },
  tick(now) {
    if (!this.playing) return;
    this.t += (Math.min(100, now - this.last) / 1000) * Number($("speed").value);
    this.last = now;
    if (this.t >= this.end) { this.t = this.end; this.toggle(false); }
    this.draw();
    if (this.playing) requestAnimationFrame((n) => this.tick(n));
  },
  draw() {
    if (!this.run) return;
    $("scrub").value = Math.floor(this.t);
    $("clock").textContent = `${mmss(this.t)} / ${mmss(this.end)}`;
    for (const s of ["a", "b"]) {
      this.maps[s].draw(this.t);
      const series = this.run.result[s].series, k = Math.floor(this.t);
      const queue = Object.values(series.queue).reduce((x, q) => x + (q[k] ?? 0), 0);
      $("live-" + s).textContent = `${queue} queued, ${series.arrived[Math.min(k, series.arrived.length - 1)]} done`;
    }
    moveHeads(this.t);
    markLogs(this.t);
  },
};
$("play").onclick = () => player.toggle();
$("scrub").oninput = (e) => player.seek(Number(e.target.value));
$("zoom").onchange = () => player.draw();
addEventListener("resize", () => player.draw());
matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => player.draw());

class Map2D {
  constructor(side, run) {
    this.canvas = $("map-" + side);
    this.replay = run.replay[side];
    this.signals = run.result[side].series.signals;
    this.site = meta.sites[run.request.scenario.site];
    this.drawing = this.site.drawing;
    const pts = this.drawing.stops.flatMap((s) => s.line);
    this.middle = [0, 1].map((i) => (Math.min(...pts.map((p) => p[i])) + Math.max(...pts.map((p) => p[i]))) / 2);
  }
  draw(t) {
    const ratio = devicePixelRatio || 1, box = this.canvas.getBoundingClientRect();
    if (!box.width) return;
    const w = (this.canvas.width = Math.round(box.width * ratio)), h = (this.canvas.height = Math.round(box.height * ratio));
    const g = this.canvas.getContext("2d"), wide = $("zoom").value === "wide" || this.site.junctions.length > 1;
    const scale = wide ? Math.min(w / this.drawing.width, h / this.drawing.height) : w / 190;
    const centre = wide ? [this.drawing.width / 2, this.drawing.height / 2] : this.middle;
    const X = (x) => w / 2 + (x - centre[0]) * scale, Y = (y) => h / 2 - (y - centre[1]) * scale;
    g.lineCap = "round"; g.lineJoin = "round";
    for (const inside of [1, 0]) {
      g.strokeStyle = css(inside ? "--road-in" : "--road");
      for (const lane of this.drawing.lanes) {
        if (lane.i !== inside) continue;
        g.lineWidth = lane.w * scale * 1.04;
        g.beginPath();
        lane.p.forEach(([x, y], i) => (i ? g.lineTo(X(x), Y(y)) : g.moveTo(X(x), Y(y))));
        g.stroke();
      }
    }
    // Vehicles, eased between one-second frames.
    const frames = this.replay.frames, k = Math.min(Math.floor(t), frames.length - 1), part = t < frames.length - 1 ? t - Math.floor(t) : 0;
    const now = frames[k] || [], next = new Map();
    const after = frames[k + 1] || [];
    for (let i = 0; i < after.length; i += 4) next.set(after[i], i);
    const moving = css("--car"), queued = css("--queued");
    if (t <= frames.length)
      for (let i = 0; i < now.length; i += 4) {
        let x = now[i + 1] / 10, y = now[i + 2] / 10, angle = now[i + 3], step = 9;
        const j = next.get(now[i]);
        if (j !== undefined) {
          const dx = after[j + 1] / 10 - x, dy = after[j + 2] / 10 - y;
          step = Math.hypot(dx, dy);
          if (step < 40) { x += dx * part; y += dy * part; angle += ((after[j + 3] - angle + 540) % 360 - 180) * part; }
        }
        const small = this.replay.vehicles[now[i]][2], length = (small ? 2.2 : 4.6) * scale, width = Math.max((small ? 0.9 : 1.9) * scale, 2);
        g.save();
        g.translate(X(x), Y(y));
        g.rotate((angle * Math.PI) / 180);
        g.fillStyle = step < 1.39 ? queued : moving;
        g.beginPath();
        g.roundRect(-width / 2, 0, width, Math.max(length, 3), width / 4);
        g.fill();
        g.restore();
      }
    // Signals. Shape carries the state as well as colour.
    g.font = `600 ${12 * ratio}px system-ui, sans-serif`;
    g.textAlign = "center"; g.textBaseline = "middle";
    for (const stop of this.drawing.stops) {
      const track = this.signals[stop.approach], state = track[Math.min(k, track.length - 1)];
      const [[ax, ay], [bx, by]] = stop.line, cx = (ax + bx) / 2, cy = (ay + by) / 2;
      const ux = Math.cos(stop.heading), uy = Math.sin(stop.heading), half = (stop.lanes * 3.2) / 2;
      const corner = (along, across) => [X(cx + ux * along - uy * across), Y(cy + uy * along + ux * across)];
      const spread = state === "y" ? half * 0.5 : half, d = wide ? 3 : 1.6;
      g.beginPath();
      [corner(0, -spread), corner(0, spread), corner(d, spread), corner(d, -spread)].forEach((p, i) => (i ? g.lineTo(...p) : g.moveTo(...p)));
      g.closePath();
      if (state === "r") { g.lineWidth = 2 * ratio; g.strokeStyle = css("--stop"); g.stroke(); }
      else { g.fillStyle = css(state === "g" ? "--go" : "--wait"); g.fill(); }
      const [lx, ly] = corner(-2, half + (wide ? 14 : 7));
      g.fillStyle = css("--ink");
      g.fillText(stop.approach, lx, ly);
    }
  }
}

// ---------------------------------------------------------------- charts
const tip = $("tip");
function tooltip(event, text) {
  tip.hidden = !text;
  if (!text) return;
  tip.textContent = text;
  const x = Math.min(event.clientX + 14, innerWidth - tip.offsetWidth - 8);
  tip.style.left = x + "px";
  tip.style.top = Math.max(8, event.clientY - tip.offsetHeight - 10) + "px";
}
const niceMax = (v) => { const p = 10 ** Math.floor(Math.log10(Math.max(v, 1))); return [1, 2, 3, 4, 6, 8, 10].map((m) => m * p).find((m) => m >= v); };
const W = 440, L = 30, R = 8, PLOT = 110;
let heads = [];

function charts(run) {
  const n = player.end + 1, x = (t) => L + (t / n) * (W - L - R);
  const { a, b, explanation } = run.result;
  const names = Object.keys(a.series.queue);
  const top = niceMax(Math.max(4, ...names.flatMap((k) => [...a.series.queue[k], ...b.series.queue[k]])));
  const y = (v) => 8 + PLOT - (v / top) * PLOT;
  heads = [];
  $("charts").replaceChildren(...names.map((name) => {
    const box = svg("svg", { viewBox: `0 0 ${W} ${PLOT + 66}`, role: "img", "aria-label": `Queue on ${name} over time for both controllers` });
    for (const v of [0, top / 2, top]) box.append(svg("line", { class: v ? "grid" : "axis", x1: L, x2: W - R, y1: y(v), y2: y(v) }), svg("text", { x: L - 6, y: y(v) + 4, "text-anchor": "end" }, String(v)));
    for (const [side, data] of [["b", b], ["a", a]]) {
      const q = data.series.queue[name];
      box.append(svg("path", { d: q.map((v, t) => `${t ? "L" : "M"}${x(t).toFixed(1)},${y(v).toFixed(1)}`).join(""), fill: "none", stroke: `var(--${side})`, "stroke-width": 2, "stroke-linejoin": "round" }));
    }
    [["A", a], ["B", b]].forEach(([label, data], row) => {
      const top = PLOT + 18 + row * 13;
      box.append(svg("text", { x: L - 6, y: top + 8, "text-anchor": "end" }, label));
      const track = data.series.signals[name];
      for (let i = 0; i < track.length;) {
        let j = i;
        while (track[j] === track[i]) j++;
        // Height repeats what colour says: full bar for green, a thin line for red.
        const c = track[i], tall = c === "g" ? 9 : c === "y" ? 6 : 2;
        box.append(svg("rect", { x: x(i), y: top + 4.5 - tall / 2, width: Math.max(0.6, x(j) - x(i)), height: tall, fill: `var(--${c === "g" ? "go" : c === "y" ? "wait" : "stop"})` }));
        i = j;
      }
    });
    for (let m = 0; m * 60 < n; m += Math.ceil(n / 60 / 6)) box.append(svg("text", { x: x(m * 60), y: PLOT + 60, "text-anchor": "middle" }, `${m} min`));
    const head = svg("line", { class: "head", y1: 4, y2: PLOT + 44 });
    heads.push({ head, x });
    box.append(head);
    const at = (e) => { const r = box.getBoundingClientRect(); return Math.max(0, Math.min(n - 1, Math.round((((e.clientX - r.left) / r.width) * W - L) / (W - L - R) * n))); };
    const word = { g: "green", y: "yellow", r: "red", undefined: "finished" };
    box.onpointermove = (e) => { const t = at(e); tooltip(e, `${mmss(t)} on ${name}\nA: ${a.series.queue[name][t] ?? 0} queued, ${word[a.series.signals[name][t]]}\nB: ${b.series.queue[name][t] ?? 0} queued, ${word[b.series.signals[name][t]]}`); };
    box.onpointerleave = () => tooltip(null, "");
    box.onclick = (e) => player.seek(at(e));
    const e = explanation.effect[name];
    const sub = e ? `Average delay ${secs(e.delay[0])} under A, ${secs(e.delay[1])} under B` : "";
    return el("div", { className: "chart" }, el("h3", {}, name), el("p", { className: "sub" }, sub), box);
  }));
}
function moveHeads(t) {
  for (const { head, x } of heads) { head.setAttribute("x1", x(t)); head.setAttribute("x2", x(t)); }
}

let rows = { a: [], b: [] };
function logs(run) {
  $("logs").replaceChildren(...["a", "b"].map((side) => {
    const data = run.result[side], many = Object.keys(data.manifest.safety).length > 1;
    rows[side] = data.decisions.map((d) => {
      const li = el("li", {}, el("button", { type: "button", onclick: () => player.seek(d.t) },
        el("time", {}, mmss(d.t)), el("span", {}, `${many ? d.junction + ": " : ""}${d.from} to ${d.to}`, el("small", {}, d.reason))));
      return { t: d.t, li };
    });
    const empty = data.summary.controller === "native" ? "It never decides anything. The network's own 90-second program runs regardless of traffic." : "It never switched stage.";
    return el("div", {}, el("p", {}, el("i", { className: "key " + side }), title(run, side)),
      rows[side].length ? el("ul", { className: "log" }, ...rows[side].map((r) => r.li)) : el("p", { className: "note" }, empty));
  }));
}
function markLogs(t) {
  for (const side of ["a", "b"]) {
    let current = null;
    for (const r of rows[side]) { r.li.className = ""; if (r.t <= t) current = r; }
    if (!current) continue;
    current.li.className = "now";
    const list = current.li.parentElement;
    list.scrollTop = current.li.offsetTop - list.offsetTop - 60;
  }
}

// ---------------------------------------------------------------- benchmark
const HUES = { native: "--a", fixed: "--b", pressure: "--s3", dqn: "--s4" };
function benchmark(data) {
  if (!data) return $("bench").replaceChildren(el("section", {}, el("h2", {}, "No benchmark saved"), el("p", {}, "Create one with: rtraffic benchmark")));
  const order = data.controllers, sweep = data.sweep;
  const intro = el("section", {}, el("h2", {}, "What the benchmark found"),
    ...data.findings.map((t) => el("p", {}, t)),
    el("p", { className: "note" }, `Each point averages ${data.seeds.length} seeds, the same for every controller. None of this traffic was used for training or tuning. ${data.runs} runs, SUMO ${data.sumo_version}, ${data.date}.`));
  const w = 900, h = 330, l = 46, r = 170, t = 12, bottom = 40;
  const vols = sweep.map((s) => s.scenario.volume), top = niceMax(Math.max(...sweep.flatMap((s) => order.map((c) => s.table[c].mean_delay_s))));
  const x = (v) => l + ((v - vols[0]) / (vols.at(-1) - vols[0])) * (w - l - r), y = (v) => t + (1 - v / top) * (h - t - bottom);
  const box = svg("svg", { viewBox: `0 0 ${w} ${h}`, role: "img", "aria-label": "Average delay by traffic volume for each controller. The table below has the same numbers." });
  for (let i = 0; i <= 4; i++) box.append(svg("line", { class: i ? "grid" : "axis", x1: l, x2: w - r, y1: y((top * i) / 4), y2: y((top * i) / 4) }), svg("text", { x: l - 8, y: y((top * i) / 4) + 4, "text-anchor": "end" }, `${(top * i) / 4} s`));
  vols.forEach((v) => box.append(svg("text", { x: x(v), y: h - 18, "text-anchor": "middle" }, v.toLocaleString("en"))));
  box.append(svg("text", { x: (l + w - r) / 2, y: h - 2, "text-anchor": "middle" }, "Vehicles per hour"));
  const labelY = order.map((c) => ({ c, y: y(sweep.at(-1).table[c].mean_delay_s) })).sort((p, q) => p.y - q.y);
  labelY.forEach((p, i) => { if (i) p.y = Math.max(p.y, labelY[i - 1].y + 16); });
  for (const c of order) {
    box.append(svg("path", { d: sweep.map((s, i) => `${i ? "L" : "M"}${x(vols[i])},${y(s.table[c].mean_delay_s)}`).join(""), fill: "none", stroke: `var(${HUES[c]})`, "stroke-width": 2 }));
    sweep.forEach((s, i) => box.append(svg("circle", { cx: x(vols[i]), cy: y(s.table[c].mean_delay_s), r: 4.5, fill: `var(${HUES[c]})`, stroke: "var(--surface)", "stroke-width": 2 })));
  }
  for (const p of labelY) box.append(svg("circle", { cx: w - r + 14, cy: p.y, r: 4.5, fill: `var(${HUES[p.c]})` }), svg("text", { class: "name", x: w - r + 24, y: p.y + 4 }, meta.controllers[p.c]));
  box.onpointermove = (e) => {
    const b = box.getBoundingClientRect(), px = ((e.clientX - b.left) / b.width) * w;
    const i = vols.reduce((best, v, j) => (Math.abs(x(v) - px) < Math.abs(x(vols[best]) - px) ? j : best), 0);
    tooltip(e, `${vols[i].toLocaleString("en")} vehicles per hour\n` + [...order].sort((p, q) => sweep[i].table[p].mean_delay_s - sweep[i].table[q].mean_delay_s).map((c) => `${meta.controllers[c]}: ${secs(sweep[i].table[c].mean_delay_s)}`).join("\n"));
  };
  box.onpointerleave = () => tooltip(null, "");
  const grid = (blocks, name) => el("div", { className: "scroll" }, el("table", {},
    el("thead", {}, el("tr", {}, el("th", {}, name), ...order.map((c) => el("th", { className: "num" }, meta.controllers[c])), el("th", {}, "Best against runner-up"))),
    el("tbody", {}, ...blocks.map((s) => {
      const ranked = [...order].sort((p, q) => s.table[p].mean_delay_s - s.table[q].mean_delay_s), pair = s.paired_delay[`${ranked[0]}-${ranked[1]}`], [low, high] = pair.interval_95;
      const label = name.startsWith("Vehicles") ? s.scenario.volume.toLocaleString("en") : s.scenario.name;
      return el("tr", {}, el("th", { scope: "row" }, label),
        ...order.map((c) => el("td", { className: "num" + (c === ranked[0] ? " best" : "") }, secs(s.table[c].mean_delay_s))),
        el("td", {}, high < 0 ? `Ahead by ${(-pair.mean_difference_s).toFixed(1)} s (95% interval ${(-high).toFixed(1)} to ${(-low).toFixed(1)})` : `Too close to call, better on ${pair.better_on} of ${pair.seeds} seeds`));
    }))));
  $("bench").replaceChildren(intro,
    el("section", {}, el("h2", {}, "Average delay as traffic grows"), box, grid(sweep, "Vehicles per hour")),
    el("section", {}, el("h2", {}, "Average delay by traffic pattern"), grid(data.presets, "Traffic"),
      el("p", { className: "note" }, "These patterns are more extreme than any traffic used in training or tuning.")));
}

// ---------------------------------------------------------------- start
(async () => {
  try {
    meta = await api("/api/meta");
  } catch (error) {
    return status("Could not reach the Lab server: " + error.message, true);
  }
  $("preset").replaceChildren(...Object.keys(meta.presets).map((k) => el("option", { value: k }, k)));
  const pick = () => { const p = meta.presets[$("preset").value]; $("preset-about").textContent = p.about; fillControls(p.scenario); };
  $("preset").onchange = pick;
  $("preset").value = "busy";
  for (const id of ["volume", "right", "two"]) $(id).oninput = labels;
  for (const s of ["a", "b"]) { $("mg-" + s).value = meta.timing.min_green; $("ctl-" + s).onchange = () => lockGreen(s); }
  pick();
  benchmark(meta.benchmark);
  openTab({ "#benchmark": "bench", "#junction": "about" }[location.hash] || "lab");
  if (location.hash === "#run") $("controls").requestSubmit();
})();
