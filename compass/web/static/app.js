// Compass chat page. Everything shown is built with DOM nodes and textContent:
// no innerHTML, so nothing in an answer can run as code on the page.
"use strict";

(function () {
  const conversation = document.getElementById("conversation");
  const form = document.getElementById("ask");
  const box = document.getElementById("question");
  const send = document.getElementById("send");
  let session = null;      // kept in memory only: a new tab is a new conversation
  let busy = false;

  function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }

  function capital(s) { return s ? s.charAt(0).toUpperCase() + s.slice(1) : s; }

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
        const li = el("li"); inline(li, item[1]); list.appendChild(li);
      } else {
        list = null;
        const p = el("p"); inline(p, line); wrap.appendChild(p);
      }
    });
    return wrap;
  }

  function lineLabel(leg) {
    const name = (leg.line || "").replace(/ \(V\/Line\)$/, "");
    const tram = leg.mode === "tram" || /^Route /.test(name);
    let s = tram ? `${name} tram` : `${name} line${leg.vline ? " (V/Line)" : ""}`;
    if (leg.towards) s += ` towards ${leg.towards}`;
    if (leg.platform) s += `, platform ${leg.platform}`;
    if (leg.replacement_bus) s += " (replacement bus)";
    return s;
  }

  function stop(kind, colour, time, place, detail) {
    const li = el("li", `stop ${kind}`);
    if (colour) li.style.setProperty("--line", colour);
    li.appendChild(el("span", "t", time || ""));
    li.appendChild(el("span", "rail"));
    const what = el("span", "what");
    if (place) what.appendChild(el("span", "place", place));
    (detail || []).forEach(([cls, text]) => { if (text) what.appendChild(el("span", cls, text)); });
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
    head.appendChild(el("h2", null, `${card.from} to ${card.to}`));
    head.appendChild(el("p", "when", [card.date, card.arrive_by ? `arriving by ${card.arrive_by}` : ""]
      .filter(Boolean).join(", ")));
    box.appendChild(head);
    if (card.notes && card.notes.length) {
      const notes = el("ul", "notes");
      card.notes.forEach((n) => notes.appendChild(el("li", null, capital(n))));
      box.appendChild(notes);
    }
    // Open the train the answer is about: the latest that makes a deadline, else the first.
    const lead = card.options.findIndex((o) => card.latest && o.departs === card.latest);
    card.options.forEach((o, i) => {
      const d = el("details", "option");
      if (i === (lead >= 0 ? lead : 0)) d.open = true;
      const s = el("summary");
      s.appendChild(el("span", "times", `${o.departs} to ${o.arrives}`));
      const facts = [o.duration, o.changes ? `${o.changes} change${o.changes > 1 ? "s" : ""}` : "direct"];
      if (o.spare_before_deadline) facts.push(`${o.spare_before_deadline} spare`);
      if (o.chance_of_arriving_by_deadline) facts.push(`${o.chance_of_arriving_by_deadline} chance of making it`);
      s.appendChild(el("span", "facts", facts.filter(Boolean).join(", ")));
      if (o.warning) s.appendChild(el("span", "flag warning", "Doesn't run as timetabled"));
      else if (card.latest && card.latest === o.departs) s.appendChild(el("span", "flag makes", "Latest that makes it"));
      else if (o.meets_deadline) s.appendChild(el("span", "flag misses", "Arrives too late"));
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
    head.appendChild(el("h2", null, `Next ${kind} from ${card.station}`));
    box.appendChild(head);
    (card.notes || []).forEach((n) => box.appendChild(el("p", "notes", capital(n))));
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

  async function ask(question) {
    if (busy || !question.trim()) return;
    busy = true; send.disabled = true;
    const welcome = document.getElementById("welcome");
    if (welcome) welcome.remove();
    const mine = turn("you");
    mine.appendChild(el("p", null, question));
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
        body: JSON.stringify({ question, session }),
      });
      let data = {};
      try { data = await res.json(); } catch (e) { data = {}; }
      timers.forEach(clearTimeout);
      waiting.remove();
      if (!res.ok) {
        reply.appendChild(el("p", "problem", data.error || "Something went wrong. Please try again."));
        return;
      }
      session = data.session || session;
      if (data.text) reply.appendChild(words(data.text));
      (data.cards || []).forEach((c) => reply.appendChild(c.kind === "trip" ? tripCard(c) : departuresCard(c)));
    } catch (e) {
      timers.forEach(clearTimeout);
      waiting.remove();
      reply.appendChild(el("p", "problem", "Couldn't reach Compass. Check your connection and try again."));
    } finally {
      busy = false; send.disabled = false; box.focus();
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
