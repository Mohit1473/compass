// Compass chat page. Everything shown is built with DOM nodes and textContent:
// no innerHTML, so nothing in an answer can run as code on the page.
"use strict";

(function () {
  const conversation = document.getElementById("conversation");
  const form = document.getElementById("ask");
  const box = document.getElementById("question");
  const send = document.getElementById("send");
  let session = null;      // kept in memory only: a new tab is a new conversation
  let here = null;         // the visitor's location, if they share it: memory only

  // "Use my location": the browser asks the visitor first. Rounded to about 100 m and
  // sent only with this tab's questions; nothing is stored.
  const hereButton = document.getElementById("here");
  const hereLabel = document.getElementById("here-label");
  const hereNote = document.getElementById("here-note");
  function showHere(note) {
    hereButton.setAttribute("aria-pressed", String(Boolean(here)));
    hereLabel.textContent = here ? "Using your location" : "Use my location";
    box.placeholder = here ? "Where are you going from here?" : "Where are you going?";
    hereNote.textContent = note !== undefined ? note
      : here ? "Only for this conversation, never stored. Tap again to stop." : "";
  }
  hereButton.addEventListener("click", () => {
    if (here) {
      here = null; showHere("");
      if (fromBox.dataset.here) setFrom("");
      return;
    }
    if (!navigator.geolocation) { showHere("This browser can't share its location."); return; }
    showHere("Finding you…");
    navigator.geolocation.getCurrentPosition((pos) => {
      here = { lat: Math.round(pos.coords.latitude * 1000) / 1000,
               lon: Math.round(pos.coords.longitude * 1000) / 1000 };
      showHere();
      if (tripMode()) { setFrom(YOUR_LOCATION); toBox.focus(); } else { box.focus(); }
    }, (err) => {
      here = null;
      showHere(err.code === 1 ? "Location is blocked: allow it for this site in your browser to use it."
        : "Couldn't find your location. Try again, or type a station or suburb.");
    }, { enableHighAccuracy: true, timeout: 10000, maximumAge: 120000 });
  });
  let busy = false;

  // -- Plan a trip: From and To boxes with suggestions, like a maps app. What they
  // send is an ordinary question ("Deer Park to Richmond by 09:00 tomorrow"), so the
  // same checks apply as to anything typed.
  const YOUR_LOCATION = "Your location";
  const trip = document.getElementById("trip");
  const fromBox = document.getElementById("from");
  const toBox = document.getElementById("to");
  const list = document.getElementById("suggestions");
  const whenBox = document.getElementById("when");
  const timeBox = document.getElementById("time");
  const hourBox = document.getElementById("hour");
  const minuteBox = document.getElementById("minute");
  const ampmBox = document.getElementById("ampm");
  // A 12-hour clock with AM and PM on every device (the browser's own time box
  // follows the computer's settings, often 24-hour).
  for (let h = 1; h <= 12; h += 1) hourBox.appendChild(new Option(String(h), String(h)));
  for (let m = 0; m < 60; m += 5) {
    const mm = String(m).padStart(2, "0");
    minuteBox.appendChild(new Option(mm, mm));
  }
  const dayBox = document.getElementById("day");
  const tripNote = document.getElementById("trip-note");
  const go = document.getElementById("go");
  const modes = document.querySelectorAll(".mode");
  function tripMode() { return !trip.hidden; }
  function setMode(mode) {
    modes.forEach((m) => m.setAttribute("aria-pressed", String(m.dataset.mode === mode)));
    trip.hidden = mode !== "trip";
    form.hidden = mode === "trip";
    closeList();
    if (mode === "trip") {
      if (here && !fromBox.value) setFrom(YOUR_LOCATION);
      (fromBox.value ? toBox : fromBox).focus();
    } else { box.focus(); }
  }
  modes.forEach((m) => m.addEventListener("click", () => setMode(m.dataset.mode)));

  function setFrom(value) {
    fromBox.value = value;
    if (value === YOUR_LOCATION) fromBox.dataset.here = "1"; else delete fromBox.dataset.here;
  }

  let field = null, options = [], active = -1, lookup = null, timer = null;
  function closeList() {
    list.hidden = true; list.replaceChildren(); options = []; active = -1;
    [fromBox, toBox].forEach((b) => { b.setAttribute("aria-expanded", "false");
      b.removeAttribute("aria-activedescendant"); });
  }
  function icon(kind) {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 24 24"); svg.setAttribute("class", "icon");
    svg.setAttribute("aria-hidden", "true");
    const shape = document.createElementNS("http://www.w3.org/2000/svg", "path");
    shape.setAttribute("d", {
      "Your location": "M12 3v3M12 18v3M3 12h3M18 12h3M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8z",
      "Station": "M7 4h10a2 2 0 0 1 2 2v8a3 3 0 0 1-3 3H8a3 3 0 0 1-3-3V6a2 2 0 0 1 2-2zM5 11h14M8 21l2-4M16 21l-2-4",
      "Tram stop": "M8 3h8M12 3v3M7 6h10a2 2 0 0 1 2 2v7a3 3 0 0 1-3 3H8a3 3 0 0 1-3-3V8a2 2 0 0 1 2-2zM5 12h14M9 21l1-3M15 21l-1-3",
      "Suburb": "M4 20V10l8-6 8 6v10h-5v-6H9v6z",
    }[kind] || "M12 21s-6.5-6.1-6.5-11.2A6.5 6.5 0 0 1 18.5 9.8C18.5 14.9 12 21 12 21z");
    svg.appendChild(shape);
    return svg;
  }
  function showList(box, places) {
    closeList();
    if (!places.length || document.activeElement !== box) return;
    field = box; options = places;
    places.forEach((p, i) => {
      const li = el("li");
      li.id = `place-${i}`; li.setAttribute("role", "option"); li.setAttribute("aria-selected", "false");
      li.appendChild(icon(p.kind));
      li.appendChild(el("span", "name", p.name));
      if (p.kind !== YOUR_LOCATION) li.appendChild(el("span", "kind", p.kind));
      li.addEventListener("mousedown", (e) => { e.preventDefault(); pick(i); });
      list.appendChild(li);
    });
    list.hidden = false;
    box.setAttribute("aria-expanded", "true");
  }
  function highlight(i) {
    active = i;
    [...list.children].forEach((li, n) => li.setAttribute("aria-selected", String(n === i)));
    if (i >= 0) { field.setAttribute("aria-activedescendant", `place-${i}`);
      list.children[i].scrollIntoView({ block: "nearest" }); }
  }
  function pick(i) {
    const place = options[i], box = field;
    closeList();
    if (!place) return;
    tripNote.textContent = "";
    if (place.kind === YOUR_LOCATION) {
      setFrom(YOUR_LOCATION);
      if (!here) { hereButton.click(); return; }
    } else if (box === fromBox) { setFrom(place.name); } else { box.value = place.name; }
    if (box === fromBox && !toBox.value) toBox.focus();
    else if (box === toBox && !fromBox.value) fromBox.focus();
    else go.focus();
  }
  async function suggest(box) {
    const text = box.value.trim();
    const mine = box === fromBox && (!text || YOUR_LOCATION.toLowerCase().startsWith(text.toLowerCase()))
      ? [{ name: YOUR_LOCATION, kind: YOUR_LOCATION }] : [];
    if (text.length < 2 || box.dataset.here) { showList(box, box.dataset.here ? [] : mine); return; }
    if (lookup) lookup.abort();
    lookup = new AbortController();
    try {
      const res = await fetch(`/api/places?q=${encodeURIComponent(text)}`, { signal: lookup.signal });
      const data = res.ok ? await res.json() : {};
      if (box.value.trim() === text) showList(box, mine.concat(data.places || []));
    } catch (e) { /* a newer lookup replaced this one, or the network is down */ }
  }
  [fromBox, toBox].forEach((b) => {
    b.addEventListener("input", () => {
      if (b === fromBox && b.dataset.here) delete b.dataset.here;
      clearTimeout(timer); timer = setTimeout(() => suggest(b), 150);
    });
    b.addEventListener("focus", () => suggest(b));
    b.addEventListener("blur", () => setTimeout(() => { if (field === b) closeList(); }, 100));
    b.addEventListener("keydown", (e) => {
      if (list.hidden || field !== b) return;
      if (e.key === "ArrowDown") { e.preventDefault(); highlight((active + 1) % options.length); }
      else if (e.key === "ArrowUp") { e.preventDefault(); highlight(active <= 0 ? options.length - 1 : active - 1); }
      else if (e.key === "Enter" && active >= 0) { e.preventDefault(); pick(active); }
      else if (e.key === "Escape") { e.preventDefault(); closeList(); }
    });
  });
  document.getElementById("swap").addEventListener("click", () => {
    const from = fromBox.dataset.here ? YOUR_LOCATION : fromBox.value;
    const to = toBox.value === YOUR_LOCATION ? "" : toBox.value;
    setFrom(to); toBox.value = from === YOUR_LOCATION ? "" : from;
    if (from === YOUR_LOCATION) tripNote.textContent = "Your location can only be where you start.";
  });

  // The next half hour from 30 minutes' time: 10:12 gives 11:00.
  function setClock() {
    const t = new Date(Date.now() + 30 * 60000);
    t.setMinutes(t.getMinutes() < 30 ? 30 : 60, 0, 0);
    const h = t.getHours();
    hourBox.value = String(h % 12 || 12);
    minuteBox.value = String(t.getMinutes()).padStart(2, "0");
    ampmBox.value = h < 12 ? "am" : "pm";
  }
  function clock24() {
    const h = Number(hourBox.value) % 12 + (ampmBox.value === "pm" ? 12 : 0);
    return `${String(h).padStart(2, "0")}:${minuteBox.value}`;
  }
  let clockSet = false;
  whenBox.addEventListener("change", () => {
    const timed = whenBox.value !== "now";
    timeBox.hidden = dayBox.hidden = !timed;
    if (timed && !clockSet) { setClock(); clockSet = true; }
  });
  trip.addEventListener("submit", (e) => {
    e.preventDefault();
    closeList();
    const from = fromBox.value.trim(), to = toBox.value.trim();
    if (!from || !to) {
      tripNote.textContent = !from ? "Add where you're starting from." : "Add where you're going.";
      (!from ? fromBox : toBox).focus();
      return;
    }
    if (fromBox.dataset.here && !here) {
      tripNote.textContent = "Allow your location first, or type where you're starting from.";
      return;
    }
    tripNote.textContent = "";
    // Compass gets the 24-hour time (no doubt about 12:30); the visitor sees AM or PM.
    let question = `${fromBox.dataset.here ? "my location" : from} to ${to}`;
    let shown = `${fromBox.dataset.here ? YOUR_LOCATION : from} to ${to}`;
    if (whenBox.value !== "now") {
      const word = whenBox.value === "by" ? "by" : "at";
      question += ` ${word} ${clock24()} ${dayBox.value}`;
      shown += ` ${word} ${hourBox.value}:${minuteBox.value} ${ampmBox.value} ${dayBox.value}`;
    }
    ask(question, shown);
  });

  function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }

  function capital(s) { return s ? s.charAt(0).toUpperCase() + s.slice(1) : s; }

  // Tram stop numbers ("Swanston St #8") help the timetable tell stops apart, but read
  // as clutter on the page: leave them out of everything shown.
  function tidy(s) { return typeof s === "string" ? s.replace(/ #[A-Za-z]?\d+[A-Za-z]?\b/g, "") : s; }

  // A little Markdown, safely: paragraphs, "- " lists and **bold**.
  function inline(parent, text) {
    text.split(/(\*\*[^*]+\*\*)/g).forEach((part) => {
      if (/^\*\*[^*]+\*\*$/.test(part)) parent.appendChild(el("strong", null, part.slice(2, -2)));
      else if (part) parent.appendChild(document.createTextNode(part));
    });
  }

  function words(text) {
    const wrap = el("div", "words");
    let list = null;
    text.split(/\n/).forEach((raw) => {
      const line = raw.trim();
      if (!line) { list = null; return; }
      const item = line.match(/^[-*•]\s+(.*)$/);
      if (item) {
        if (!list) { list = el("ul"); wrap.appendChild(list); }
        const li = el("li"); inline(li, tidy(item[1])); list.appendChild(li);
      } else {
        list = null;
        const p = el("p"); inline(p, tidy(line)); wrap.appendChild(p);
      }
    });
    return wrap;
  }

  function lineLabel(leg) {
    const name = (leg.line || "").replace(/ \(V\/Line\)$/, "");
    const tram = leg.mode === "tram" || /^Route /.test(name);
    let s = tram ? `${name} tram` : `${name} line${leg.vline ? " (V/Line)" : ""}`;
    if (leg.towards) s += ` towards ${tidy(leg.towards)}`;
    if (leg.platform) s += `, platform ${leg.platform}`;
    if (leg.replacement_bus) s += " (replacement bus)";
    return s;
  }

  // Text on a line colour: whichever of white or ink reads better on it.
  function inkOn(hex) {
    const m = /^#?([0-9a-f]{6})$/i.exec(hex || "");
    if (!m) return "";
    const lum = (h) => [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16) / 255)
      .map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4))
      .reduce((sum, c, i) => sum + c * [0.2126, 0.7152, 0.0722][i], 0);
    const l = lum(m[1]);
    return (1.05 / (l + 0.05)) >= ((l + 0.05) / (lum("23292F") + 0.05)) ? "#FAFAF7" : "#23292F";
  }

  const SVG = "http://www.w3.org/2000/svg";
  function walker() {
    const svg = document.createElementNS(SVG, "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("class", "walker");
    [["circle", { cx: "13", cy: "4", r: "2" }],
     ["path", { d: "M10 22l2-7 3 3v6M8 12l3-4 4 1 2 3M11 8l-1 7" }]].forEach(([tag, attrs]) => {
      const node = document.createElementNS(SVG, tag);
      Object.entries(attrs).forEach(([k, v]) => node.setAttribute(k, v));
      svg.appendChild(node);
    });
    return svg;
  }

  function walkMinutes(text) {
    const m = /walk about (\d+) min/i.exec(text || "");
    return m ? m[1] : null;
  }

  // One option at a glance: walk 3 › Geelong › walk 5 › Tram 109. Every chip names
  // its line in words, so the colour is never the only clue.
  function chain(option) {
    const row = el("span", "chain");
    const parts = [];
    const walk = (mins) => {
      if (!mins) return;
      const w = el("span", "walkchip");
      w.appendChild(walker());
      w.appendChild(el("span", null, mins));
      w.appendChild(el("span", "visually-hidden", " min walk"));
      parts.push(w);
    };
    walk(walkMinutes(option.walk_first));
    (option.legs || []).forEach((leg, i) => {
      if (i > 0) walk(walkMinutes(leg.change_here));
      const name = (leg.line || "").replace(/ \(V\/Line\)$/, "");
      const tram = leg.mode === "tram" || /^Route /.test(name);
      const label = leg.replacement_bus ? `Bus (${name})` : tram ? name.replace(/^Route /, "Tram ") : name;
      const chip = el("span", "chip", label);
      if (leg.colour) {
        chip.style.setProperty("--line", leg.colour);
        chip.style.color = inkOn(leg.colour);
      }
      chip.title = lineLabel(leg);
      parts.push(chip);
    });
    walk(walkMinutes(option.walk_last));
    parts.forEach((p, i) => {
      if (i > 0) { const sep = el("span", "sep", "›"); sep.setAttribute("aria-hidden", "true"); row.appendChild(sep); }
      row.appendChild(p);
    });
    return row;
  }

  // The "i" key: what each line colour means, in words. Fetched once, when first opened.
  let keyData = null;
  async function lineKey() {
    if (!keyData) {
      const res = await fetch("/api/lines", { headers: { "Accept": "application/json" } });
      keyData = res.ok ? (await res.json()).groups || [] : [];
    }
    return keyData;
  }

  function infoButton(box, used, fareNote) {
    const button = el("button", "info", "i");
    button.type = "button";
    button.setAttribute("aria-label", "What the line colours mean");
    button.setAttribute("aria-expanded", "false");
    let panel = null;
    button.addEventListener("click", async () => {
      if (panel) {
        panel.hidden = !panel.hidden;
        button.setAttribute("aria-expanded", String(!panel.hidden));
        return;
      }
      panel = el("div", "key");
      panel.appendChild(el("h3", null, "Line colours"));
      const list = el("ul");
      panel.appendChild(list);
      box.querySelector(".card-head").after(panel);
      button.setAttribute("aria-expanded", "true");
      let groups = [];
      try { groups = await lineKey(); } catch (e) { groups = []; }
      if (!groups.length) { list.appendChild(el("li", null, "The colour key isn't available right now.")); return; }
      groups.forEach((g) => {
        const li = el("li", used.has((g.colour || "").toUpperCase()) ? "here" : null);
        const swatch = el("span", "swatch");
        swatch.style.setProperty("--line", g.colour);
        li.appendChild(swatch);
        li.appendChild(el("span", "name", capital(g.name)));
        const net = g.network === "Metro" ? "" : g.network === "Tram" ? "Trams: " : `${g.network}: `;
        li.appendChild(el("span", "lines", net + g.lines.join(", ")));
        if (li.className === "here") li.appendChild(el("span", "visually-hidden", " (in this answer)"));
        list.appendChild(li);
      });
      if (fareNote) {
        panel.appendChild(el("h3", null, "Fares"));
        panel.appendChild(el("p", "fare-note", `Prices are estimates: ${fareNote}.`));
      }
    });
    return button;
  }

  function stop(kind, colour, time, place, detail) {
    const li = el("li", `stop ${kind}`);
    if (colour) li.style.setProperty("--line", colour);
    li.appendChild(el("span", "t", time || ""));
    li.appendChild(el("span", "rail"));
    const what = el("span", "what");
    if (place) what.appendChild(el("span", "place", tidy(place)));
    (detail || []).forEach(([cls, text]) => { if (text) what.appendChild(el("span", cls, tidy(text))); });
    li.appendChild(what);
    return li;
  }

  function strip(option) {
    const ol = el("ol", "strip");
    const legs = option.legs || [];
    if (option.walk_first) ol.appendChild(stop("walk", null, "", null, [["change", capital(option.walk_first)]]));
    legs.forEach((leg, i) => {
      if (i > 0) ol.appendChild(stop("walk", null, "", null, [["change", capital(leg.change_here)]]));
      ol.appendChild(stop("first", leg.colour, leg.departs, leg.from, [["detail", lineLabel(leg)]]));
      ol.appendChild(stop("ride", leg.colour, "", null, [
        ["detail", leg.stay_on ? capital(leg.stay_on) : ""],
        ["live", leg.live && leg.live !== "no live update yet" ? `Live: ${leg.live}` : ""]]));
      const last = i === legs.length - 1;
      ol.appendChild(stop("last", leg.colour, leg.arrives, leg.to, [
        ["live", last && leg.expected_arrival ? `Expected ${leg.expected_arrival}` : ""]]));
    });
    if (option.walk_last) ol.appendChild(stop("walk", null, "", null, [["change", capital(option.walk_last)]]));
    return ol;
  }

  function tripCard(card) {
    const box = el("section", "card");
    const head = el("div", "card-head");
    head.appendChild(el("h2", null, `${tidy(card.from)} to ${tidy(card.to)}`));
    head.appendChild(el("p", "when", [card.date, card.arrive_by ? `arriving by ${card.arrive_by}` : ""]
      .filter(Boolean).join(", ")));
    const used = new Set(card.options.flatMap((o) => (o.legs || []).map((l) => (l.colour || "").toUpperCase())));
    const fareNote = (card.options.find((o) => o.fare_note) || {}).fare_note;
    head.appendChild(infoButton(box, used, fareNote));
    box.appendChild(head);
    if (card.notes && card.notes.length) {
      const notes = el("ul", "notes");
      card.notes.forEach((n) => {
        // "Looking for Rockbank?": a spelling fix, asked so a wrong guess is easy to correct.
        const ask = /^looking for (.+?)\?\s*(.*)$/i.exec(tidy(n));
        if (!ask) { notes.appendChild(el("li", null, capital(tidy(n)))); return; }
        const li = el("li", "didyoumean");
        li.appendChild(el("strong", null, `Looking for ${ask[1]}?`));
        notes.appendChild(li);
      });
      box.appendChild(notes);
    }
    // Open the train the answer is about: the latest that makes a deadline, else the first.
    let lead = card.options.findIndex((o) => card.latest && o.departs === card.latest);
    if (lead < 0) lead = card.options.findIndex((o) => !o.warning);
    card.options.forEach((o, i) => {
      const d = el("details", "option");
      if (i === (lead >= 0 ? lead : 0)) d.open = true;
      const s = el("summary");
      s.appendChild(el("span", "dur", o.duration || ""));
      const main = el("span", "sum");
      const top = el("span", "top");
      top.appendChild(el("span", "times", `${o.departs} – ${o.arrives}`));
      const facts = [o.changes ? `${o.changes} change${o.changes > 1 ? "s" : ""}` : "direct"];
      if (o.spare_before_deadline) facts.push(`${o.spare_before_deadline} spare`);
      if (o.chance_of_arriving_by_deadline) facts.push(`${o.chance_of_arriving_by_deadline} chance of making it`);
      top.appendChild(el("span", "facts", facts.filter(Boolean).join(", ")));
      if (card.latest && card.latest === o.departs) top.appendChild(el("span", "flag makes", "Latest that makes it"));
      else if (o.meets_deadline) top.appendChild(el("span", "flag misses", "Arrives too late"));
      main.appendChild(top);
      main.appendChild(chain(o));
      const first = (o.legs || [])[0];
      if (first) main.appendChild(el("span", "from", `${first.departs} from ${tidy(first.from)}`));
      s.appendChild(main);
      const fare = el("span", "fare", o.fare || "");
      if (o.fare_note) fare.title = capital(o.fare_note);
      s.appendChild(fare);
      d.appendChild(s);
      d.appendChild(strip(o));
      box.appendChild(d);
    });
    return box;
  }

  function departuresCard(card) {
    const box = el("section", "card");
    const head = el("div", "card-head");
    const trams = card.departures.filter((d) => d.mode === "tram").length;
    const kind = trams === card.departures.length ? "trams" : trams ? "services" : "trains";
    head.appendChild(el("h2", null, `Next ${kind} from ${tidy(card.station)}`));
    head.appendChild(infoButton(box, new Set(card.departures.map((d) => (d.colour || "").toUpperCase()))));
    box.appendChild(head);
    (card.notes || []).forEach((n) => {
      const ask = /^looking for (.+?)\?\s*(.*)$/i.exec(tidy(n));
      if (!ask) { box.appendChild(el("p", "notes", capital(tidy(n)))); return; }
      const p = el("p", "notes didyoumean");
      p.appendChild(el("strong", null, `Looking for ${ask[1]}?`));
      box.appendChild(p);
    });
    const ul = el("ul", "board");
    card.departures.forEach((d) => {
      const li = el("li");
      if (d.colour) li.style.setProperty("--line", d.colour);
      li.appendChild(el("span", "t", d.departs));
      li.appendChild(el("span", "bar"));
      const vline = / \(V\/Line\)$/.test(d.line || "");
      const what = el("span", null, lineLabel({ line: d.line, vline, mode: d.mode,
        towards: d.towards, platform: d.platform }) + (d.live ? ` (${d.live})` : ""));
      li.appendChild(what);
      ul.appendChild(li);
    });
    box.appendChild(ul);
    return box;
  }

  function turn(cls) {
    const t = el("article", `turn ${cls} new`);
    conversation.appendChild(t);
    return t;
  }

  function scrollDown(node) {
    const smooth = !window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    node.scrollIntoView({ behavior: smooth ? "smooth" : "auto", block: "start" });
  }

  async function ask(question, shown) {
    if (busy || !question.trim()) return;
    busy = true; send.disabled = true; go.disabled = true;
    const welcome = document.getElementById("welcome");
    if (welcome) welcome.remove();
    const mine = turn("you");
    mine.appendChild(el("p", null, shown || question));
    const reply = turn("compass");
    // Steps every answer goes through, shown while it's on its way.
    const waiting = el("p", "thinking", "Thinking");
    waiting.setAttribute("role", "status");
    reply.appendChild(waiting);
    const steps = [[1500, "Plotting your route"], [6000, "Double-checking the times"],
                   [15000, "Still on its way"]];
    const timers = steps.map(([ms, text]) => setTimeout(() => { waiting.textContent = text; }, ms));
    scrollDown(mine);
    try {
      const res = await fetch("/api/ask", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question, session, location: here }),
      });
      let data = {};
      try { data = await res.json(); } catch (e) { data = {}; }
      timers.forEach(clearTimeout);
      waiting.remove();
      if (!res.ok) {
        reply.appendChild(el("p", "problem", data.error ||
          "Compass didn't reply in time: it may have just restarted. Please ask again."));
        return;
      }
      session = data.session || session;
      if (data.location_note) { here = null; showHere(data.location_note); }
      if (data.text) reply.appendChild(words(data.text));
      (data.cards || []).forEach((c) => reply.appendChild(c.kind === "trip" ? tripCard(c) : departuresCard(c)));
    } catch (e) {
      timers.forEach(clearTimeout);
      waiting.remove();
      reply.appendChild(el("p", "problem", "Couldn't reach Compass. Check your connection and try again."));
    } finally {
      busy = false; send.disabled = false; go.disabled = false;
      if (!tripMode()) box.focus();
    }
  }

  // Grow with the text up to six lines; only then show a scrollbar.
  function resize() {
    box.style.height = "auto";
    box.style.height = `${Math.min(box.scrollHeight, 144)}px`;
    box.style.overflowY = box.scrollHeight > 144 ? "auto" : "hidden";
  }

  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const q = box.value;
    box.value = ""; resize();
    ask(q);
  });
  box.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); form.requestSubmit(); }
  });
  box.addEventListener("input", resize);
  document.querySelectorAll("[data-ask]").forEach((b) =>
    b.addEventListener("click", () => ask(b.getAttribute("data-ask"))));
})();
