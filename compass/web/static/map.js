// Compass's network map: every train line and tram route, drawn from the timetable
// (GET /api/network). It zooms and pans (buttons, scroll, drag, pinch) and shows
// Explore's travel times, a Day out's places and a planned trip. Built from DOM
// nodes only (no innerHTML), like the rest of the page.
"use strict";

window.CompassMap = (function () {
  const NS = "http://www.w3.org/2000/svg";
  const K = Math.cos(37.9 * Math.PI / 180);
  const X = (lon) => lon * K * 1000;              // 1 unit ≈ 111 m north–south
  const Y = (lat) => -lat * 1000;
  const UNIT_METRES = 111.32;
  const MELBOURNE = { n: -37.62, s: -38.12, w: 144.62, e: 145.32 };
  // Explore's bands: minutes -> colour, with a word for each so colour isn't the only clue.
  const BANDS = [[15, "#1B7F79"], [30, "#3E8E4F"], [45, "#A37F00"], [60, "#D2701F"], [90, "#A8431D"]];
  const GROUP_COLOURS = { "By the water": "#1F6FA8", "Things to see": "#8A5A2B",
    "Museums and galleries": "#7A3E9D", "Things to do": "#B0306A", "Parks and gardens": "#2E7D4F",
    "Shopping and markets": "#A8560A", "Food and drink": "#5B6470" };

  let svg, base, over, stage, titleEl, subEl, legendEl, popEl, aside, credit;
  let net = null, adj = null, byName = null, trains = [];
  let view = null;                      // {x, y, w, h}: the viewBox, in map units
  let scene = { mode: "network" };
  let onPick = null, frame = 0;

  function make(tag, attrs, parent) {
    const node = document.createElementNS(NS, tag);
    Object.entries(attrs || {}).forEach(([k, v]) => node.setAttribute(k, v));
    if (parent) parent.appendChild(node);
    return node;
  }
  function html(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  // -- the view
  function size() {
    const r = svg.getBoundingClientRect();
    return { w: Math.max(r.width, 50), h: Math.max(r.height, 50) };
  }
  function ppu() { return size().w / view.w; }        // screen pixels per map unit
  function setView(v) {
    const s = size();
    const w = Math.min(Math.max(v.w, 1.2), 2400);
    const h = w * s.h / s.w;
    const cx = v.x + v.w / 2, cy = v.y + v.h / 2;
    view = { x: cx - w / 2, y: cy - h / 2, w, h };
    svg.setAttribute("viewBox", `${view.x} ${view.y} ${view.w} ${view.h}`);
    schedule();
  }
  // label: extra room on the right, in pixels, for the names drawn beside the stops.
  function fit(b, padPx, label) {
    const s = size(), pad = padPx === undefined ? 40 : padPx, room = label || 0;
    const x0 = X(b.w), x1 = X(b.e), y0 = Y(b.n), y1 = Y(b.s);
    const w = Math.max(x1 - x0, 4), h = Math.max(y1 - y0, 4);
    const scale = Math.max(w / Math.max(s.w - 2 * pad - room, 50), h / Math.max(s.h - 2 * pad, 50));
    const vw = s.w * scale;
    const cx = (x0 + x1) / 2 + room * scale / 2;
    setView({ x: cx - vw / 2, y: (y0 + y1) / 2 - (vw * s.h / s.w) / 2, w: vw, h: vw * s.h / s.w });
  }
  function zoomAt(factor, px, py) {
    const s = size();
    const fx = px === undefined ? 0.5 : px / s.w, fy = py === undefined ? 0.5 : py / s.h;
    const wx = view.x + fx * view.w, wy = view.y + fy * view.h;
    const w = Math.min(Math.max(view.w / factor, 1.2), 2400), h = w * s.h / s.w;
    view = { x: wx - fx * w, y: wy - fy * h, w, h };
    svg.setAttribute("viewBox", `${view.x} ${view.y} ${view.w} ${view.h}`);
    schedule();
  }
  function schedule() {
    if (frame) return;
    frame = requestAnimationFrame(() => { frame = 0; draw(); });
  }

  // -- the network: lines once, then dots, labels and markers redrawn to stay one size
  function load(data) {
    net = data;
    adj = {}; byName = {};
    net.stations.forEach((s, i) => {
      const k = s.name.toLowerCase();
      (byName[k] = byName[k] || []).push(i);
      if (s.mode === "train") trains.push(i);
    });
    const tramsFirst = net.segments.slice().sort((a, b) =>
      (net.lines[a[0]].network === "Tram" ? 0 : 1) - (net.lines[b[0]].network === "Tram" ? 0 : 1));
    tramsFirst.forEach(([l, a, b]) => {
      const line = net.lines[l], sa = net.stations[a], sb = net.stations[b];
      make("line", { x1: X(sa.lon), y1: Y(sa.lat), x2: X(sb.lon), y2: Y(sb.lat),
        stroke: line.network === "Tram" ? "#B3B8B1" : line.colour,
        class: line.network === "Tram" ? "tram" : line.network === "V/Line" ? "rail vline" : "rail",
        "stroke-dasharray": line.network === "V/Line" ? "7 4" : "" }, base);
      [[a, b], [b, a]].forEach(([p, q]) => {
        ((adj[line.line] = adj[line.line] || {})[p] = adj[line.line][p] || []).push(q);
        ((adj["*" + line.network] = adj["*" + line.network] || {})[p] = adj["*" + line.network][p] || []).push(q);
      });
    });
    fit(MELBOURNE, 10);
  }

  function inView(s, margin) {
    const x = X(s.lon), y = Y(s.lat), m = margin || 0;
    return x >= view.x - m && x <= view.x + view.w + m && y >= view.y - m && y <= view.y + view.h + m;
  }
  function label(text, x, y, px, opts) {
    const o = opts || {};
    const t = make("text", { x, y, "font-size": px(o.size || 13), class: `label${o.cls ? " " + o.cls : ""}`,
      "text-anchor": o.anchor || "start", "stroke-width": px(4) }, over);
    t.textContent = text;
    return t;
  }

  function draw() {
    if (!net || !view) return;
    over.replaceChildren();
    const unit = 1 / ppu(), px = (n) => n * unit;
    const zoomed = ppu() > 5, close = ppu() > 22;
    svg.classList.toggle("faded", scene.mode !== "network");
    const rail = scene.mode === "network" ? 3.5 : 2.5;
    base.querySelectorAll("line").forEach((l) => l.setAttribute("stroke-width",
      l.classList.contains("tram") ? (close ? 3 : 1.4) : l.classList.contains("vline") ? rail - 1.2 : rail));
    const margin = px(40);
    let labels = 0;
    // Tram stops when close enough to tell them apart.
    if (close) {
      net.stations.forEach((s) => {
        if (s.mode !== "tram" || !inView(s, margin)) return;
        make("circle", { cx: X(s.lon), cy: Y(s.lat), r: px(2.2), class: "tramstop" }, over);
      });
    }
    if (scene.mode === "explore") drawExplore(px, zoomed);
    else {
      const ring = scene.mode === "network" || scene.mode === "trip" ? "station" : "station dim";
      trains.forEach((i) => {
        const s = net.stations[i];
        if (!inView(s, margin)) return;
        make("circle", { cx: X(s.lon), cy: Y(s.lat), r: px(zoomed ? 3.4 : 2.4), class: ring }, over);
        if (zoomed && scene.mode !== "dayout" && labels < 90) {
          label(s.name, X(s.lon) + px(6), Y(s.lat) + px(4), px, { size: 12, cls: "small" });
          labels += 1;
        }
      });
    }
    if (scene.mode === "trip") drawTrip(px);
    if (scene.mode === "dayout") drawDayout(px, close);
  }

  function band(m) {
    if (m === undefined || m === null || m > scene.limit) return null;
    return (BANDS.find(([lim]) => m <= lim) || [0, null])[1];
  }
  function drawExplore(px, zoomed) {
    const mins = scene.minutes || {};
    const margin = px(40);
    let labels = 0;
    trains.forEach((i) => {
      const s = net.stations[i];
      if (!inView(s, margin) || s.id === scene.origin) return;
      const colour = band(mins[s.id]);
      make("circle", { cx: X(s.lon), cy: Y(s.lat), r: px(colour ? (zoomed ? 6 : 4.6) : 2.4),
        fill: colour || "#C3C7C1", class: colour ? "reached" : "unreached" }, over);
      if (colour && zoomed && labels < 70) {
        label(`${s.name} ${mins[s.id]}`, X(s.lon) + px(8), Y(s.lat) + px(4), px, { size: 12, cls: "small" });
        labels += 1;
      }
    });
    const o = net.stations.find((s) => s.id === scene.origin);
    if (o) {
      make("circle", { cx: X(o.lon), cy: Y(o.lat), r: px(9), class: "you" }, over);
      label(`You · ${o.name}`, X(o.lon), Y(o.lat) + px(26), px, { anchor: "middle", size: 14, cls: "strong" });
    }
    if (scene.picked) {
      const s = net.stations.find((x) => x.id === scene.picked);
      if (s) {
        make("circle", { cx: X(s.lon), cy: Y(s.lat), r: px(11), class: "picked" }, over);
        if (!zoomed) label(s.name, X(s.lon) + px(14), Y(s.lat) + px(5), px, { size: 14, cls: "strong" });
      }
    }
  }

  // The stops a leg passes, by the shortest run along its line's track.
  function route(line, from, to, network) {
    const starts = byName[(from || "").toLowerCase()] || [], ends = new Set(byName[(to || "").toLowerCase()] || []);
    if (!starts.length || !ends.size) return null;
    for (const graph of [adj[line], adj["*" + network], adj["*Metro"], adj["*V/Line"]]) {
      if (!graph) continue;
      const prev = new Map(starts.map((s) => [s, -1]));
      const queue = starts.slice();
      while (queue.length) {
        const at = queue.shift();
        if (ends.has(at)) {
          const path = [];
          for (let p = at; p !== -1; p = prev.get(p)) path.push(net.stations[p]);
          return path.reverse();
        }
        (graph[at] || []).forEach((n) => { if (!prev.has(n)) { prev.set(n, at); queue.push(n); } });
      }
    }
    return null;
  }
  function points(stops) { return stops.map((s) => `${X(s.lon)},${Y(s.lat)}`).join(" "); }

  function drawTrip(px) {
    const ends = [];
    scene.legs.forEach((leg) => {
      const stops = leg.stops;
      if (!stops) return;
      make("polyline", { points: points(stops), class: "casing", "stroke-width": px(11) }, over);
      make("polyline", { points: points(stops), stroke: leg.colour || "#23292F", class: "leg",
        "stroke-width": px(6.5) }, over);
      ends.push(stops[0], stops[stops.length - 1]);
    });
    ends.forEach((s, i) => {
      const last = i === ends.length - 1, first = i === 0;
      if (!first && !last && i % 2 === 0) return;      // a change: drawn once
      make("circle", { cx: X(s.lon), cy: Y(s.lat), r: px(first || last ? 8 : 6),
        class: last ? "end" : "stop" }, over);
      // Changes are named on the left, so they never run into the destination's name.
      if (first || last) {
        label(s.name, X(s.lon) + px(12), Y(s.lat) + px(5), px, { size: 14, cls: "strong" });
      } else {
        label(`Change · ${s.name}`, X(s.lon) - px(12), Y(s.lat) - px(8), px, { size: 14, cls: "strong", anchor: "end" });
      }
    });
  }

  function drawDayout(px, close) {
    const d = scene.dayout;
    const sx = X(d.stop.lon), sy = Y(d.stop.lat);
    make("circle", { cx: sx, cy: sy, r: 498 / UNIT_METRES, class: "walkzone",
      "stroke-width": px(1.5), "stroke-dasharray": `${px(5)} ${px(4)}` }, over);
    (d.nearby || []).concat([d.stop]).forEach((s, i, all) => {
      const main = i === all.length - 1;
      make("rect", { x: X(s.lon) - px(6), y: Y(s.lat) - px(6), width: px(12), height: px(12),
        rx: px(2), class: main ? "arrive" : "arrive other" }, over);
      label(`${s.name}${s.mode === "tram" ? " stop" : " station"}`, X(s.lon), Y(s.lat) + px(main ? 22 : -12),
        px, { anchor: "middle", size: 13, cls: "strong" });
    });
    d.far.forEach((p) => {
      const x = X(p.lon), y = Y(p.lat);
      make("circle", { cx: x, cy: y, r: px(11), class: "farring", stroke: "#23292F" }, over);
      const n = make("text", { x, y: y + px(4.5), "font-size": px(12), class: "farnum", "text-anchor": "middle",
        fill: "#23292F" }, over);
      n.textContent = String(p.n);
      if (close || ppu() > 3) label(p.short, x + px(14), y + px(4.5), px, { size: 12, cls: "small" });
    });
    d.items.forEach((p) => {
      const x = X(p.lon), y = Y(p.lat);
      make("circle", { cx: x, cy: y, r: px(11), fill: p.colour, class: "poi" }, over);
      const n = make("text", { x, y: y + px(4.5), "font-size": px(12), class: "pinnum", "text-anchor": "middle" }, over);
      n.textContent = String(p.n);
      if (close || ppu() > 12) label(p.short, x + px(14), y + px(4.5), px, { size: 12, cls: "small" });
    });
  }

  // -- what's shown
  function legend(items) {
    legendEl.replaceChildren();
    items.forEach(([colour, text, cls]) => {
      const s = html("span");
      const i = html("i", cls || "");
      if (colour) i.style.background = colour;
      s.append(i, document.createTextNode(text));
      legendEl.appendChild(s);
    });
  }
  function head(title, sub) { titleEl.textContent = title; subEl.textContent = sub || ""; }

  function showNetwork() {
    scene = { mode: "network" };
    hidePop();
    head("Melbourne's trains and trams", "Scroll or pinch to zoom; drag to move");
    legend([["#152C6B", "Metro trains, in their line colours"], ["#8F1A95", "V/Line (dashed)", "dash"],
      ["#B3B8B1", "Trams"]]);
    if (net) fit(MELBOURNE, 10);
  }

  function showExplore(result, limit) {
    scene = { mode: "explore", minutes: result.minutes, origin: result.from_id, limit };
    hidePop();
    head(`Where can you go from ${result.from}?`, subFor(result));
    legend(BANDS.map(([m, c], i) => [c, `${i ? BANDS[i - 1][0] + 1 : 0}–${m} min`])
      .concat([["#C3C7C1", "longer"]]));
    const o = net && net.stations.find((s) => s.id === result.from_id);
    if (o) fitAround(o, result);
  }
  function subFor(result) {
    const n = Object.values(result.minutes).filter((m) => m <= scene.limit).length;
    return `Within ${scene.limit} minutes · ${n} station${n === 1 ? "" : "s"} · leaving ${result.leaves}`;
  }
  function fitAround(o, result) {
    const reached = trains.map((i) => net.stations[i]).filter((s) => (result.minutes[s.id] || 999) <= scene.limit);
    const all = reached.concat([o]);
    fit({ n: Math.max(...all.map((s) => s.lat)) + 0.01, s: Math.min(...all.map((s) => s.lat)) - 0.01,
      w: Math.min(...all.map((s) => s.lon)) - 0.01, e: Math.max(...all.map((s) => s.lon)) + 0.01 }, 30);
  }
  function setLimit(limit, result) {
    if (scene.mode !== "explore") return;
    scene.limit = limit;
    subEl.textContent = subFor(result);
    schedule();
  }

  function showDayout(result) {
    let n = 0;
    const items = [];
    result.groups.forEach((g) => g.items.forEach((p) => {
      n += 1;
      items.push(Object.assign({ n, colour: GROUP_COLOURS[g.title] || "#23292F",
        short: p.name.length > 26 ? p.name.slice(0, 24) + "…" : p.name }, p));
    }));
    const far = (result.further || []).map((p) => Object.assign({ n: (n += 1),
      short: p.name.length > 26 ? p.name.slice(0, 24) + "…" : p.name }, p));
    scene = { mode: "dayout", dayout: { stop: result.stop, nearby: result.nearby, items, far } };
    credit.hidden = false;
    hidePop();
    head(`Day out: ${result.place || result.to}`, `${items.length} place${items.length === 1 ? "" : "s"} a short walk away · ${result.date}`);
    legend(result.groups.map((g) => [GROUP_COLOURS[g.title], g.title])
      .concat(far.length ? [["#FAFAF7", "Further afield", "ring"]] : [])
      .concat([["", "10 min walk from where you arrive", "zone"]]));
    // Fit what's a short walk away; the places further afield are a zoom out away
    // (or fitted too, when only a few places are close).
    const all = (items.length >= 4 ? items : items.concat(far)).concat([result.stop]).concat(result.nearby || []);
    fit({ n: Math.max(...all.map((s) => s.lat)) + 0.002, s: Math.min(...all.map((s) => s.lat)) - 0.002,
      w: Math.min(...all.map((s) => s.lon)) - 0.003, e: Math.max(...all.map((s) => s.lon)) + 0.003 }, 34);
    return items;
  }

  function showTrip(card, option) {
    if (!net) return;
    const legs = (option.legs || []).map((leg) => {
      const line = (leg.line || "").replace(/ \(V\/Line\)$/, "");
      const network = leg.mode === "tram" || /^Route /.test(line) ? "Tram" : leg.vline ? "V/Line" : "Metro";
      const tidy = (s) => (s || "").replace(/ #[A-Za-z]?\d+[A-Za-z]?\b/g, "");
      return { colour: leg.colour, stops: route(line, tidy(leg.from), tidy(leg.to), network) };
    }).filter((l) => l.stops);
    if (!legs.length) return;
    scene = { mode: "trip", legs };
    hidePop();
    const tidy = (s) => (s || "").replace(/ #[A-Za-z]?\d+[A-Za-z]?\b/g, "");
    head(`${tidy(card.from)} to ${tidy(card.to)}`, `${option.departs} – ${option.arrives}`);
    legend([["#FAFAF7", "Start and change", "ring"], ["#A63A16", "Where you're going"]]);
    const all = legs.flatMap((l) => l.stops);
    fit({ n: Math.max(...all.map((s) => s.lat)) + 0.004, s: Math.min(...all.map((s) => s.lat)) - 0.004,
      w: Math.min(...all.map((s) => s.lon)) - 0.006, e: Math.max(...all.map((s) => s.lon)) + 0.006 }, 50, 150);
  }

  // -- Explore: tap a station to see its time and plan the trip
  function hidePop() {
    if (popEl) popEl.hidden = true;
    if (credit) credit.hidden = scene.mode !== "dayout";
  }
  function nearestReached(px, py) {
    const r = svg.getBoundingClientRect();
    const wx = view.x + (px - r.left) / r.width * view.w, wy = view.y + (py - r.top) / r.height * view.h;
    let best = null, bestD = (16 / ppu()) ** 2;
    trains.forEach((i) => {
      const s = net.stations[i], m = scene.minutes[s.id];
      if (m === undefined || m > scene.limit) return;
      const d = (X(s.lon) - wx) ** 2 + (Y(s.lat) - wy) ** 2;
      if (d < bestD) { bestD = d; best = s; }
    });
    return best;
  }
  function tap(e) {
    if (scene.mode !== "explore") return;
    const s = nearestReached(e.clientX, e.clientY);
    if (!s) { scene.picked = null; hidePop(); schedule(); return; }
    pick(s);
  }
  function pick(s) {
    scene.picked = s.id;
    popEl.replaceChildren();
    popEl.appendChild(html("b", null, `${s.name} · ${scene.minutes[s.id]} min`));
    const go = html("button", null, "Plan this trip");
    go.type = "button";
    go.addEventListener("click", () => { hidePop(); if (onPick) onPick(s); });
    popEl.appendChild(go);
    popEl.hidden = false;
    const r = svg.getBoundingClientRect(), st = stage.getBoundingClientRect();
    const x = (X(s.lon) - view.x) / view.w * r.width + (r.left - st.left);
    const y = (Y(s.lat) - view.y) / view.h * r.height + (r.top - st.top);
    popEl.style.left = `${Math.min(Math.max(x + 16, 8), st.width - 220)}px`;
    popEl.style.top = `${Math.max(y - 70, 8)}px`;
    schedule();
  }

  // -- pan and zoom by hand
  function controls() {
    const pointers = new Map();
    let start = null, moved = false, pinch = null;
    svg.addEventListener("pointerdown", (e) => {
      svg.setPointerCapture(e.pointerId);
      pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
      if (pointers.size === 1) { start = { x: e.clientX, y: e.clientY, view: Object.assign({}, view) }; moved = false; }
      if (pointers.size === 2) {
        const [a, b] = [...pointers.values()];
        pinch = { d: Math.hypot(a.x - b.x, a.y - b.y), w: view.w };
      }
    });
    svg.addEventListener("pointermove", (e) => {
      if (!pointers.has(e.pointerId)) return;
      pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
      if (pointers.size === 2 && pinch) {
        const [a, b] = [...pointers.values()];
        const r = svg.getBoundingClientRect();
        const factor = (view.w / pinch.w) * (Math.hypot(a.x - b.x, a.y - b.y) / pinch.d);
        zoomAt(factor, (a.x + b.x) / 2 - r.left, (a.y + b.y) / 2 - r.top);
        moved = true;
        return;
      }
      if (!start) return;
      const dx = e.clientX - start.x, dy = e.clientY - start.y;
      if (Math.abs(dx) + Math.abs(dy) > 5) moved = true;
      if (!moved) return;
      const s = size();
      view = Object.assign({}, start.view, { x: start.view.x - dx * start.view.w / s.w,
        y: start.view.y - dy * start.view.h / s.h });
      svg.setAttribute("viewBox", `${view.x} ${view.y} ${view.w} ${view.h}`);
      hidePop();
    });
    const end = (e) => {
      const wasTap = pointers.size === 1 && !moved;
      pointers.delete(e.pointerId);
      if (pointers.size < 2) pinch = null;
      if (!pointers.size) { start = null; schedule(); if (wasTap && e.type === "pointerup") tap(e); }
    };
    svg.addEventListener("pointerup", end);
    svg.addEventListener("pointercancel", end);
    svg.addEventListener("wheel", (e) => {
      e.preventDefault();
      const r = svg.getBoundingClientRect();
      zoomAt(e.deltaY < 0 ? 1.25 : 0.8, e.clientX - r.left, e.clientY - r.top);
      hidePop();
    }, { passive: false });
  }

  function init(root, pickCallback) {
    aside = root; onPick = pickCallback;
    stage = root.querySelector(".map-stage");
    svg = root.querySelector("svg.net");
    titleEl = root.querySelector("#map-title"); subEl = root.querySelector("#map-sub");
    legendEl = root.querySelector(".legend"); popEl = root.querySelector(".map-pop");
    credit = root.querySelector(".map-credit");
    base = make("g", { class: "base" }, svg);
    over = make("g", { class: "over" }, svg);
    view = { x: X(MELBOURNE.w), y: Y(MELBOURNE.n), w: X(MELBOURNE.e) - X(MELBOURNE.w), h: Y(MELBOURNE.s) - Y(MELBOURNE.n) };
    controls();
    root.querySelector("[data-zoom=in]").addEventListener("click", () => { zoomAt(1.6); hidePop(); });
    root.querySelector("[data-zoom=out]").addEventListener("click", () => { zoomAt(1 / 1.6); hidePop(); });
    root.querySelector("[data-zoom=fit]").addEventListener("click", () => refit());
    window.addEventListener("resize", () => { if (view) setView(view); });
    showNetwork();
    fetch("/api/network").then((r) => (r.ok ? r.json() : null)).then((data) => {
      if (!data) { head("The map isn't available right now", ""); return; }
      load(data); draw();
      if (pending) { const p = pending; pending = null; p(); }
    }).catch(() => head("The map isn't available right now", ""));
  }
  let pending = null, last = null;
  function when(fn) { last = fn; if (net) fn(); else pending = fn; }
  function refit() { if (last) last(); else fit(MELBOURNE, 10); }

  return {
    init,
    network: () => when(showNetwork),
    explore: (result, limit) => when(() => showExplore(result, limit)),
    limit: setLimit,
    dayout: (result) => { let items = null; when(() => { items = showDayout(result); }); return items; },
    trip: (card, option) => when(() => showTrip(card, option)),
    redraw: () => { if (view) setView(view); },
    fit: () => { if (view) setView(view); refit(); },
    bands: BANDS,
    groupColour: (title) => GROUP_COLOURS[title] || "#23292F",
  };
})();
