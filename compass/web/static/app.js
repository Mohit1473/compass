// Compass chat page. Everything shown is built with DOM nodes and textContent:
// no innerHTML, so nothing in an answer can run as code on the page.
"use strict";

(function () {
  const conversation = document.getElementById("conversation");
  const box = document.getElementById("question");
  let session = null;      // kept in memory only: a new tab is a new conversation
  let here = null;         // the visitor's location, if they share it: memory only

  // "Use my location": the browser asks the visitor first. Rounded to about 100 m and
  // sent only with this tab's questions; nothing is stored.
  const hereButton = document.getElementById("here");
  const hereLabel = document.getElementById("here-label");
  const hereNote = document.getElementById("here-note");
  // The privacy note shows when location is turned on, then makes room after a few
  // seconds (the button still says "Using your location").
  let noteTimer = null;
  const PRIVACY = "Only for this conversation, never stored. Tap again to stop.";
  function showHere(note) {
    hereButton.setAttribute("aria-pressed", String(Boolean(here)));
    hereLabel.textContent = here ? "Using your location" : "Use my location";
    askHint();
    hereNote.textContent = note !== undefined ? note : here ? PRIVACY : "";
    clearTimeout(noteTimer);
    if (hereNote.textContent === PRIVACY) {
      noteTimer = setTimeout(() => { if (hereNote.textContent === PRIVACY) hereNote.textContent = ""; }, 6000);
    }
  }
  hereButton.addEventListener("click", () => {
    if (here) {
      here = null; showHere("");
      if (fromBox.dataset.here) { setFrom(""); expand(); }
      return;
    }
    if (!navigator.geolocation) { showHere("This browser can't share its location."); return; }
    showHere("Finding you…");
    navigator.geolocation.getCurrentPosition((pos) => {
      here = { lat: Math.round(pos.coords.latitude * 1000) / 1000,
               lon: Math.round(pos.coords.longitude * 1000) / 1000 };
      showHere();
      if (!fromBox.value || fromBox.dataset.here) { setFrom(YOUR_LOCATION); expand(); toBox.focus(); }
      else { box.focus(); }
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
  const details = document.getElementById("details");
  const summary = document.getElementById("summary");
  const summaryTrip = document.getElementById("summary-trip");

  // -- Get there, Explore or Day out. Explore needs only From (every station you can
  // reach, on the map); Day out needs From and To (the trip, places a short walk
  // away, trains home). Both look up to a week ahead.
  const modeButtons = [...document.querySelectorAll("[data-mode]")];
  const dateBox = document.getElementById("date");
  const stayBox = document.getElementById("stay");
  const within = document.getElementById("within");
  const limitBox = document.getElementById("limit");
  const limitValue = document.getElementById("limit-value");
  const swapButton = document.getElementById("swap");
  const toEnd = toBox.closest(".end");
  const mapEl = document.getElementById("map");
  let mode = "go";
  let lastExplore = null;
  (function fillDates() {
    const fmt = new Intl.DateTimeFormat("en-AU", { weekday: "short", day: "numeric", month: "short" });
    for (let i = 0; i < 7; i += 1) {
      const d = new Date(); d.setDate(d.getDate() + i);
      const iso = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
      dateBox.appendChild(new Option(i === 0 ? "Today" : i === 1 ? "Tomorrow" : fmt.format(d), iso));
    }
  })();
  function setMode(next) {
    mode = next;
    modeButtons.forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.mode === next)));
    if (collapsed()) expand();
    const explore = next === "explore", plain = next === "go";
    toEnd.hidden = explore; swapButton.hidden = explore;
    trip.classList.toggle("single", explore);
    toBox.placeholder = next === "dayout" ? "To: where you'd like to spend the day" : "To: station, stop or suburb";
    within.hidden = !explore;
    stayBox.hidden = next !== "dayout";
    // "Arrive by" is for Get there; Explore and Day out leave at a time.
    const by = whenBox.querySelector('option[value="by"]');
    by.hidden = by.disabled = !plain;
    if (!plain && whenBox.value === "by") whenBox.value = "at";
    if (plain) dayBox.value = dateBox.selectedIndex === 1 ? "tomorrow" : "today";
    else dateBox.selectedIndex = dayBox.value === "tomorrow" ? 1 : dateBox.selectedIndex > 1 ? dateBox.selectedIndex : 0;
    box.hidden = !plain;
    const composer = box.closest(".composer");
    if (plain) composer.appendChild(go); else details.querySelector(".when").appendChild(go);
    composer.classList.toggle("empty", !plain);
    syncWhen();
    tripNote.textContent = "";
    askHint();
  }
  modeButtons.forEach((b) => b.addEventListener("click", () => setMode(b.dataset.mode)));
  limitBox.addEventListener("input", () => {
    limitValue.textContent = `${limitBox.value} min`;
    if (lastExplore) lastExplore.update(Number(limitBox.value));
  });

  // -- the handle between the chat and the map (wide screens): drag it, or focus it and
  // use the arrow keys; a double-click goes back to the usual width. The width is
  // remembered in this browser only.
  const divider = document.getElementById("divider");
  const PANE_KEY = "compass-pane";
  function paneLimits() {
    const rem = parseFloat(getComputedStyle(document.documentElement).fontSize) || 16;
    return [Math.min(Math.max(24 * rem, innerWidth * 0.25), innerWidth * 0.5), innerWidth * 0.6];
  }
  function paneNow() { return document.querySelector(".platform").getBoundingClientRect().width; }
  function describePane() {
    const share = Math.round(paneNow() / innerWidth * 100);
    divider.setAttribute("aria-valuenow", String(share));
    divider.setAttribute("aria-valuetext", `The chat has ${share}% of the width`);
  }
  function setPane(px, save) {
    const [lo, hi] = paneLimits();
    const v = Math.round(Math.min(Math.max(px, lo), hi));
    document.documentElement.style.setProperty("--pane", `${v}px`);
    if (save) { try { localStorage.setItem(PANE_KEY, String(v / innerWidth)); } catch (e) { /* private mode */ } }
    describePane();
    if (window.CompassMap) CompassMap.redraw();
  }
  function resetPane() {
    document.documentElement.style.removeProperty("--pane");
    try { localStorage.removeItem(PANE_KEY); } catch (e) { /* private mode */ }
    describePane();
    if (window.CompassMap) CompassMap.redraw();
  }
  divider.setAttribute("aria-valuemin", "25");
  divider.setAttribute("aria-valuemax", "60");
  try {
    const saved = parseFloat(localStorage.getItem(PANE_KEY));
    if (saved > 0 && saved < 1) setPane(saved * innerWidth, false);
  } catch (e) { /* private mode */ }
  describePane();
  divider.addEventListener("pointerdown", (e) => {
    divider.setPointerCapture(e.pointerId);
    divider.classList.add("active"); document.body.classList.add("resizing");
    e.preventDefault();
  });
  divider.addEventListener("pointermove", (e) => {
    if (divider.hasPointerCapture(e.pointerId)) setPane(e.clientX, false);
  });
  const dropped = (e) => {
    if (!divider.classList.contains("active")) return;
    divider.classList.remove("active"); document.body.classList.remove("resizing");
    setPane(paneNow(), true);
  };
  divider.addEventListener("pointerup", dropped);
  divider.addEventListener("pointercancel", dropped);
  divider.addEventListener("dblclick", resetPane);
  divider.addEventListener("keydown", (e) => {
    const step = e.shiftKey ? 96 : 24, [lo, hi] = paneLimits();
    const to = { ArrowLeft: paneNow() - step, ArrowRight: paneNow() + step, Home: lo, End: hi }[e.key];
    if (to === undefined) return;
    e.preventDefault(); setPane(to, true);
  });
  window.addEventListener("resize", () => {
    if (document.documentElement.style.getPropertyValue("--pane")) setPane(paneNow(), false);
    else describePane();
  });

  // After an answer the trip folds into one line, so the answers get the screen;
  // "Edit trip" (or tapping the line) opens the boxes again.
  function mark(cls, path) {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 24 24"); svg.setAttribute("class", cls);
    svg.setAttribute("aria-hidden", "true");
    path.forEach(([tag, attrs]) => {
      const shape = document.createElementNS("http://www.w3.org/2000/svg", tag);
      Object.entries(attrs).forEach(([k, v]) => shape.setAttribute(k, v));
      svg.appendChild(shape);
    });
    return svg;
  }
  // force: fold even with the boxes empty (the grab handle), as "Plan a trip".
  function collapse(force) {
    const map = mode !== "go";
    const from = fromBox.dataset.here ? YOUR_LOCATION : fromBox.value.trim();
    const to = toBox.value.trim();
    if (!from || (mode !== "explore" && !to)) {
      if (!force) return;
      closeList();
      summaryTrip.replaceChildren(el("span", "sum-ends", "Plan a trip, explore or a day out"),
        el("span", "sum-when", "Tap to open"));
      folded();
      return;
    }
    const ends = el("span", "sum-ends");
    ends.appendChild(mark("from-mark", [["circle", { cx: 12, cy: 12, r: 6.5 }]]));
    // Short names on one line: "RMIT University", not "RMIT University/Swanston St".
    const short = (name) => name.split("/")[0];
    ends.appendChild(el("span", "name", short(from)));
    if (mode !== "explore") {
      ends.appendChild(el("span", "arrow", "→"));
      ends.appendChild(mark("to-mark", [["path", { d: "M12 21s-6.5-6.1-6.5-11.2A6.5 6.5 0 0 1 18.5 9.8C18.5 14.9 12 21 12 21z" }],
                                        ["circle", { cx: 12, cy: 9.8, r: 2.4 }]]));
      ends.appendChild(el("span", "name", short(to)));
    }
    const stayWords = mode === "dayout" ? ` · ${stayBox.options[stayBox.selectedIndex].text}` : "";
    const when = map ? `${mode === "explore" ? "Explore" : "Day out"}${stayWords} · ${capital(mapWhenText())}` : whenText();
    summaryTrip.replaceChildren(ends, el("span", "sum-when", when));
    closeList();
    folded();
  }
  function folded() {
    details.hidden = true; summary.hidden = false;
    document.getElementById("here-row").hidden = true;
    go.textContent = mode !== "go" ? "Go" : "Ask";
    grab.setAttribute("aria-expanded", "false");
    grab.setAttribute("aria-label", "Open the trip boxes (or drag up)");
    askHint();
  }
  function expand() {
    details.hidden = false; summary.hidden = true;
    document.getElementById("here-row").hidden = false;
    go.textContent = "Go";
    grab.setAttribute("aria-expanded", "true");
    grab.setAttribute("aria-label", "Fold the trip boxes (or drag down)");
    askHint();
  }

  // The handle on the panel's yellow edge: tap it, drag it (up opens, down folds) or
  // use the arrow keys.
  const grab = document.getElementById("grab");
  const platform = document.querySelector(".platform");
  function toggle() { if (collapsed()) expand(); else collapse(true); }
  let drag = null;
  grab.addEventListener("pointerdown", (e) => {
    grab.setPointerCapture(e.pointerId);
    drag = { y: e.clientY, moved: 0 };
    grab.classList.add("active"); platform.classList.add("dragging");
  });
  grab.addEventListener("pointermove", (e) => {
    if (!drag) return;
    drag.moved = e.clientY - drag.y;
    // A little give, so the panel follows the finger, then settles.
    const give = Math.max(-40, Math.min(60, drag.moved * 0.5));
    platform.style.transform = `translateY(${give}px)`;
  });
  const letGo = () => {
    if (!drag) return;
    const moved = drag.moved;
    drag = null;
    grab.classList.remove("active"); platform.classList.remove("dragging");
    platform.classList.add("settle"); platform.style.transform = "";
    setTimeout(() => platform.classList.remove("settle"), 200);
    if (Math.abs(moved) < 6) toggle();
    else if (moved > 0 && !collapsed()) collapse(true);
    else if (moved < 0 && collapsed()) expand();
    placeLatest();
  };
  grab.addEventListener("pointerup", letGo);
  grab.addEventListener("pointercancel", letGo);
  grab.addEventListener("click", (e) => { if (e.detail === 0) toggle(); });   // keyboard Enter/Space
  grab.addEventListener("keydown", (e) => {
    if (e.key === "ArrowUp" && collapsed()) { e.preventDefault(); expand(); }
    else if (e.key === "ArrowDown" && !collapsed()) { e.preventDefault(); collapse(true); }
  });

  // "Latest answer": shown only when the newest question is out of sight below.
  const latest = document.getElementById("latest");
  function lastTurn() { return [...conversation.querySelectorAll(".turn.you")].pop(); }
  function placeLatest() {
    const last = lastTurn();
    const top = platform.getBoundingClientRect().top;
    latest.hidden = !last || last.getBoundingClientRect().top < top - 40;
    latest.style.bottom = `${Math.max(0, innerHeight - top) + 14}px`;
  }
  latest.addEventListener("click", () => { const last = lastTurn(); if (last) scrollDown(last); });
  addEventListener("scroll", placeLatest, { passive: true });
  addEventListener("resize", placeLatest);
  if (window.ResizeObserver) new ResizeObserver(placeLatest).observe(platform);
  function collapsed() { return details.hidden; }
  // Editing puts the cursor back in To without popping up suggestions for what's
  // already there (typing brings them back).
  let quietFocus = false;
  [summaryTrip, document.getElementById("edit")].forEach((b) => b.addEventListener("click", () => {
    expand();
    const target = mode === "explore" ? fromBox : toBox;
    quietFocus = true; target.focus(); quietFocus = false;
  }));

  // What the boxes say goes with every question, so "what's my ETA?" typed in the
  // chat means this trip.
  // Compass gets the 24-hour time (no doubt about 12:30); the visitor sees AM or PM.
  function whenWords() {
    if (whenBox.value === "now") return "";
    return `${whenBox.value === "by" ? "by" : "at"} ${clock24()} ${dayBox.value}`;
  }
  function whenText() {
    if (whenBox.value === "now") return "Leave now";
    const time = `${hourBox.value}:${minuteBox.value} ${ampmBox.value}`;
    return `${whenBox.value === "by" ? "Arrive by" : "Leave at"} ${time} · ${capital(dayBox.value)}`;
  }
  function tripBoxes() {
    const from = fromBox.dataset.here ? "my location" : fromBox.value.trim();
    const to = toBox.value.trim();
    if (!from || !to) return null;
    const when = whenWords();
    return when ? { from, to, when } : { from, to };
  }
  function askHint() {
    box.placeholder = collapsed() ? "Ask a follow-up"
      : tripBoxes() ? "Optional: ask, e.g. will I make it?"
        : "Or ask in your own words, e.g. next trams from RMIT";
    if (!box.value) resize();
  }

  function setFrom(value) {
    fromBox.value = value;
    if (value === YOUR_LOCATION) fromBox.dataset.here = "1"; else delete fromBox.dataset.here;
  }

  let field = null, options = [], active = -1, lookup = null, timer = null;
  function closeList() {
    list.hidden = true; list.replaceChildren(); options = []; active = -1;
    grab.hidden = false;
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
    grab.hidden = true;                     // never under a suggestion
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
      tripNote.textContent = "";
      askHint();
      clearTimeout(timer); timer = setTimeout(() => suggest(b), 150);
    });
    b.addEventListener("focus", () => { if (!quietFocus) suggest(b); });
    b.addEventListener("blur", () => setTimeout(() => { if (field === b) closeList(); }, 100));
    b.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {               // also stops suggestions still on their way
        clearTimeout(timer);
        if (lookup) lookup.abort();
      }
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
    // Past midnight (11:52 pm gives 12:30 am): that's tomorrow.
    dayBox.value = t.toDateString() === new Date().toDateString() ? "today" : "tomorrow";
    if (dateBox.selectedIndex <= 1) dateBox.selectedIndex = dayBox.value === "today" ? 0 : 1;
  }
  function clock24() {
    const h = Number(hourBox.value) % 12 + (ampmBox.value === "pm" ? 12 : 0);
    return `${String(h).padStart(2, "0")}:${minuteBox.value}`;
  }
  let clockSet = false;
  function syncWhen() {
    const timed = whenBox.value !== "now";
    timeBox.hidden = !timed;
    dayBox.hidden = !timed || mode !== "go";
    dateBox.hidden = !timed || mode === "go";
    if (timed && !clockSet) { setClock(); clockSet = true; }
  }
  whenBox.addEventListener("change", () => { syncWhen(); askHint(); });
  // Go: the boxes, the question, or both. The boxes alone plan the trip; a question
  // goes with whatever the boxes say, so "will I make it?" means this trip.
  trip.addEventListener("submit", (e) => {
    e.preventDefault();
    closeList();
    if (mode !== "go") { runMap(); return; }
    const text = box.value.trim();
    const from = fromBox.value.trim(), to = toBox.value.trim();
    if (!text && !(from && to)) {
      tripNote.textContent = from ? "Add where you're going, or ask a question."
        : to ? "Add where you're starting from, or ask a question."
          : "Type where you're going, or ask a question.";
      (from ? toBox : fromBox).focus();
      return;
    }
    if (fromBox.dataset.here && !here && !text) {
      tripNote.textContent = "Allow your location first, or type where you're starting from.";
      return;
    }
    tripNote.textContent = "";
    const fromName = fromBox.dataset.here ? YOUR_LOCATION : from;
    const when = whenBox.value === "now" ? "" : ` ${whenText().replace(/^Arrive by/, "by").replace(/^Leave at/, "at").replace(" · ", " ").toLowerCase()}`;
    const plain = `${fromName} to ${to}${when}`;
    box.value = ""; resize();
    if (!text) {
      ask(`${fromBox.dataset.here ? "my location" : from} to ${to}${whenWords() ? ` ${whenWords()}` : ""}`, plain);
    } else if (from && to && !collapsed()) {
      ask(text, text, `Trip: ${plain}`);
    } else {
      ask(text);
    }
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

  async function ask(question, shown, about) {
    if (busy || !question.trim()) return;
    busy = true; go.disabled = true;
    const welcome = document.getElementById("welcome");
    if (welcome) welcome.remove();
    const mine = turn("you");
    const said = el("p", null, shown || question);
    if (about) said.appendChild(el("span", "about", about));
    mine.appendChild(said);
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
        body: JSON.stringify({ question, session, location: here, trip: tripBoxes() }),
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
      const tripShown = (data.cards || []).filter((c) => c.kind === "trip").pop();
      if (tripShown && window.CompassMap) {
        let lead = tripShown.options.findIndex((o) => tripShown.latest && o.departs === tripShown.latest);
        if (lead < 0) lead = Math.max(0, tripShown.options.findIndex((o) => !o.warning));
        CompassMap.trip(tripShown, tripShown.options[lead]);
        reply.appendChild(showMapButton());
      }
      if (tripBoxes()) { collapse(); scrollDown(mine); }
    } catch (e) {
      timers.forEach(clearTimeout);
      waiting.remove();
      reply.appendChild(el("p", "problem", "Couldn't reach Compass. Check your connection and try again."));
    } finally {
      busy = false; go.disabled = false;
    }
  }

  // -- Explore and Day out
  function clock12(hhmm) {
    const m = /^(\d{1,2}):(\d{2})$/.exec(hhmm || "");
    if (!m) return hhmm || "";
    const h = Number(m[1]);
    return `${h % 12 || 12}:${m[2]} ${h < 12 ? "am" : "pm"}`;
  }
  function mapWhen() {
    return whenBox.value === "now" ? { time: "", date: "" } : { time: clock24(), date: dateBox.value };
  }
  function mapWhenText() {
    if (whenBox.value === "now") return "leaving now";
    return `leaving ${hourBox.value}:${minuteBox.value} ${ampmBox.value} · ${dateBox.options[dateBox.selectedIndex].text}`;
  }
  function showMapButton() {
    const b = el("button", "show-map", "Show on map");
    b.type = "button";
    b.addEventListener("click", () => { mapEl.classList.add("open"); CompassMap.fit();
      document.getElementById("map-close").focus(); });
    return b;
  }
  document.getElementById("map-close").addEventListener("click", () => mapEl.classList.remove("open"));
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && mapEl.classList.contains("open")) mapEl.classList.remove("open");
  });

  // One request for Explore or Day out: the question shown on the right, a line while
  // it works, then the answer (or what went wrong).
  async function request(url, payload, shown, about, working) {
    if (busy) return null;
    busy = true; go.disabled = true;
    const welcome = document.getElementById("welcome");
    if (welcome) welcome.remove();
    const mine = turn("you");
    const said = el("p", null, shown);
    said.appendChild(el("span", "about", about));
    mine.appendChild(said);
    const reply = turn("compass");
    const waiting = el("p", "thinking", working);
    waiting.setAttribute("role", "status");
    reply.appendChild(waiting);
    scrollDown(mine);
    try {
      const res = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload) });
      let data = {};
      try { data = await res.json(); } catch (e) { data = {}; }
      waiting.remove();
      if (!res.ok) {
        reply.appendChild(el("p", "problem", data.error || "Compass didn't reply in time. Please try again."));
        return null;
      }
      return { data, node: reply };
    } catch (e) {
      waiting.remove();
      reply.appendChild(el("p", "problem", "Couldn't reach Compass. Check your connection and try again."));
      return null;
    } finally {
      busy = false; go.disabled = false;
    }
  }

  async function runMap() {
    const from = fromBox.value.trim(), to = toBox.value.trim();
    const explore = mode === "explore";
    if (!from) { tripNote.textContent = "Add where you're starting from."; fromBox.focus(); return; }
    if (!explore && !to) { tripNote.textContent = "Add where you'd like to spend the day."; toBox.focus(); return; }
    if (fromBox.dataset.here && !here) {
      tripNote.textContent = "Allow your location first, or type where you're starting from.";
      return;
    }
    tripNote.textContent = "";
    const fromName = fromBox.dataset.here ? YOUR_LOCATION : from;
    const payload = Object.assign({ from: fromName, location: fromBox.dataset.here ? here : null }, mapWhen());
    if (!explore) payload.to = to;
    if (!explore) payload.stay = stayBox.value;
    const about = `From: ${fromName} · ${mapWhenText()}${explore ? ` · within ${limitBox.value} min`
      : ` · ${stayBox.options[stayBox.selectedIndex].text.toLowerCase()}`}`;
    const reply = await request(explore ? "/api/explore" : "/api/dayout", payload,
      explore ? "Where can I go?" : `Day out in ${to}`, about,
      explore ? "Finding stations you can reach" : `Finding places near ${to}`);
    if (!reply) return;
    reply.node.appendChild(explore ? exploreCard(reply.data) : dayoutCard(reply.data));
    reply.node.appendChild(showMapButton());
    collapse();                         // the answer gets the screen
    scrollDown(reply.node.previousElementSibling);
  }

  function notesList(notes) {
    const ul = el("ul", "notes");
    (notes || []).forEach((n) => ul.appendChild(el("li", null, n)));
    return ul;
  }

  // Choosing a station from Explore plans the trip there in Get there.
  function planTo(name) {
    const day = dateBox.selectedIndex;
    setMode("go");
    toBox.value = name;
    if (whenBox.value !== "now" && day > 1) {
      tripNote.textContent = "Trips are planned for today or tomorrow: choose one, then tap Go.";
      toBox.focus();
      return;
    }
    trip.requestSubmit();
  }

  function exploreCard(data) {
    const card = el("section", "reach");
    const lead = el("p", "lead");
    const listHead = el("h3");
    const ol = el("ol");
    // The slider stays with the answer, so it works with the panel folded.
    const slide = el("label", "slide");
    const range = el("input");
    range.type = "range"; range.min = "10"; range.max = "90"; range.step = "5"; range.value = limitBox.value;
    const shown = el("output", null, `${limitBox.value} min`);
    slide.append(document.createTextNode("Within"), range, shown);
    range.addEventListener("input", () => {
      limitBox.value = range.value; limitValue.textContent = `${range.value} min`;
      update(Number(range.value));
    });
    if (lastExplore) lastExplore.retire();
    card.append(lead, slide, notesList(data.notes), listHead, ol);
    function update(limit) {
      range.value = String(limit); shown.textContent = `${limit} min`;
      const inside = data.stations.filter((s) => s.minutes <= limit);
      if (!inside.length) {
        // Nothing in time: say why (when the first train leaves), not "0 stations".
        const first = data.first_train;
        lead.replaceChildren(el("strong", null, `No station within ${limit} minutes. `),
          document.createTextNode(first
            ? `The next train from ${data.from} leaves at ${first.departs}, ${first.minutes} minutes after ${data.leaves}. Slide to a longer time, or choose a later start.`
            : `No train leaves ${data.from} in the 3 hours after ${data.leaves}, ${data.date}. Choose a later start or another day.`));
      } else {
        lead.replaceChildren(document.createTextNode(`From ${data.from} at ${data.leaves}, ${data.date}, you can reach `),
          el("strong", null, `${inside.length} station${inside.length === 1 ? "" : "s"}`),
          document.createTextNode(` within ${limit} minutes, counting the wait for the train. The map shows how far each one is.`));
      }
      listHead.textContent = inside.length ? `Closest within ${limit} minutes` : "";
      ol.replaceChildren();
      inside.slice(0, 10).forEach((s) => {
        const li = el("li");
        const b = el("button", null, s.name);
        b.type = "button";
        b.setAttribute("aria-label", `${s.name}, ${s.minutes} minutes: plan this trip`);
        b.addEventListener("click", () => planTo(s.name));
        li.append(b, el("b", null, `${s.minutes} min`));
        ol.appendChild(li);
      });
      CompassMap.limit(limit, data);
    }
    lastExplore = { data, update, retire: () => { range.disabled = true; slide.title = "A newer search is on the map"; } };
    CompassMap.explore(data, Number(limitBox.value));
    update(Number(limitBox.value));
    return card;
  }

  function tripWords(t) {
    const changes = t.changes ? `change at ${t.change_at.map(tidy).join(", ")}` : "direct";
    return `${t.duration} · ${changes}${t.fare ? ` · ${t.fare}` : ""}`;
  }
  function dayoutCard(d) {
    const card = el("section", "dayout");
    if (d.go) {
      const row = el("div", "go");
      row.appendChild(el("span", "tm", clock12(d.go.departs)));
      const what = el("span");
      what.append(el("b", null, `Getting there: arrive ${clock12(d.go.arrives)}`), el("small", null, tripWords(d.go)));
      row.appendChild(what);
      card.appendChild(row);
    } else {
      card.appendChild(el("p", "empty", `No train or tram found to ${d.to} in the two hours after you leave.`));
    }
    (d.notes || []).forEach((note) => card.appendChild(el("p", "dnote", note)));
    if (d.stay) card.appendChild(el("p", "stayline", `Staying ${d.stay}: places within about a ${d.walk_minutes}-minute walk.`));
    if (d.few) {
      // Little to see here: say so, and suggest somewhere with more in about the same time.
      const box = el("div", "elsewhere");
      box.appendChild(el("b", null, `There isn't much to see near ${d.to}.`));
      if (d.elsewhere && d.elsewhere.length) {
        box.appendChild(el("p", null, `More to see in about the same time from ${d.from}:`));
        const ul = el("ul");
        d.elsewhere.forEach((o) => {
          const li = el("li");
          const b = el("button", null, o.name);
          b.type = "button";
          b.setAttribute("aria-label", `Day out in ${o.name}: ${o.places} places, ${o.minutes} minutes away`);
          b.addEventListener("click", () => { toBox.value = o.name; if (collapsed()) expand(); trip.requestSubmit(); });
          li.append(b, el("span", null, `${o.places} places · ${o.minutes} min`));
          ul.appendChild(li);
        });
        box.appendChild(ul);
      }
      card.appendChild(box);
    }
    let n = 0;
    if (!d.groups.length) {
      card.appendChild(el("p", "empty", `OpenStreetMap doesn't list museums, parks or other places to visit within a short walk of ${d.to}.`));
    }
    d.groups.forEach((g) => {
      card.appendChild(el("h3", null, g.title));
      const ul = el("ul");
      g.items.forEach((p) => {
        n += 1;
        const li = el("li");
        const num = el("span", "num", String(n));
        num.style.background = CompassMap.groupColour(g.title);
        num.setAttribute("aria-hidden", "true");
        li.appendChild(num);
        li.appendChild(el("span", "nm", p.name));
        const wk = el("span", "wk", `${p.closer_to ? p.closer_walk : p.walk} min`);
        wk.appendChild(el("small", null, p.closer_to ? `from ${p.closer_to}` : "walk"));
        li.appendChild(wk);
        li.appendChild(el("span", "ty", [p.kind, p.fee].filter(Boolean).join(" · ")));
        if (p.hours) li.appendChild(el("span", "note", capital(p.hours)));
        ul.appendChild(li);
      });
      card.appendChild(ul);
    });
    if (d.further && d.further.length) {
      const sec = el("div", "further");
      sec.appendChild(el("h3", null, "Further afield"));
      sec.appendChild(el("p", null, "A longer walk, or a local bus (Compass doesn't plan buses)."));
      const ul = el("ul");
      d.further.forEach((p) => {
        n += 1;
        const li = el("li");
        const num = el("span", "num far", String(n));
        num.setAttribute("aria-hidden", "true");
        li.appendChild(num);
        li.appendChild(el("span", "nm", p.name));
        const wk = el("span", "wk", `${p.km} km`);
        wk.appendChild(el("small", null, "straight line"));
        li.appendChild(wk);
        li.appendChild(el("span", "ty", [p.kind, p.fee].filter(Boolean).join(" · ")));
        if (p.hours) li.appendChild(el("span", "note", capital(p.hours)));
        ul.appendChild(li);
      });
      sec.appendChild(ul);
      card.appendChild(sec);
    }
    if (d.one_stop_on && d.one_stop_on.length) {
      // A full day has time for a second stop: a short train ride on, with its best places.
      const sec = el("div", "further hops");
      sec.appendChild(el("h3", null, "One stop on"));
      sec.appendChild(el("p", null, "A short train ride, for the afternoon."));
      const ul = el("ul");
      d.one_stop_on.forEach((h) => {
        const li = el("li");
        const b = el("button", "nm hop", h.name);
        b.type = "button";
        b.setAttribute("aria-label", `Day out in ${h.name}: ${h.minutes} minutes on by train`);
        b.addEventListener("click", () => { toBox.value = h.name; if (collapsed()) expand(); trip.requestSubmit(); });
        li.appendChild(el("span", "num far", "→"));
        li.appendChild(b);
        const wk = el("span", "wk", `${h.minutes} min`);
        wk.appendChild(el("small", null, "by train"));
        li.appendChild(wk);
        li.appendChild(el("span", "ty", `${h.top.join(", ")}${h.places > h.top.length ? ` and ${h.places - h.top.length} more` : ""}`));
        ul.appendChild(li);
      });
      sec.appendChild(ul);
      card.appendChild(sec);
    }
    if (d.home && d.home.trips.length) {
      const home = el("div", "home");
      home.appendChild(el("b", null, `Getting home, after ${d.home.after}${d.stay ? ` (${d.stay} there)` : ""}`));
      home.appendChild(document.createTextNode(d.home.trips.map((t) =>
        `${clock12(t.departs)} → ${clock12(t.arrives)}`).join(", ") + ` (${tripWords(d.home.trips[0])})`));
      card.appendChild(home);
    }
    // OpenStreetMap's licence asks for a credit wherever its places are shown: in the
    // map's corner on wide screens, here on phones (where the map is closed).
    card.appendChild(el("p", "osm-credit", d.credit || "© OpenStreetMap contributors"));
    CompassMap.dayout(d);
    return card;
  }

  if (window.CompassMap) CompassMap.init(mapEl, (station) => planTo(station.name));

  // Grow with the text up to six lines; only then show a scrollbar.
  function resize() {
    box.style.height = "auto";
    box.style.height = `${Math.min(box.scrollHeight, 144)}px`;
    box.style.overflowY = box.scrollHeight > 144 ? "auto" : "hidden";
  }

  box.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); trip.requestSubmit(); }
  });
  box.addEventListener("input", () => { tripNote.textContent = ""; resize(); });
  document.querySelectorAll("[data-ask]").forEach((b) =>
    b.addEventListener("click", () => ask(b.getAttribute("data-ask"))));
})();
