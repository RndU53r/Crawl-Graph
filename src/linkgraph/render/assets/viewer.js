"use strict";
// All text from the graph is untrusted. It reaches the page only through textContent and
// createElement, and reaches vis-network only as plain strings.
(function () {
  const data = JSON.parse(document.getElementById("graph-data").textContent);
  const MAX_DRAWN = 400;
  const LOOK = {
    read: { color: "#2da44e", shape: "dot", label: "Read" },
    suggested: { color: "#bf8700", shape: "star", label: "Suggested" },
    unread: { color: "#8b949e", shape: "diamond", label: "Not read" },
    failed: { color: "#cf222e", shape: "triangle", label: "Failed or blocked" },
    login: { color: "#8250df", shape: "square", label: "Needs login" }
  };
  const byId = new Map(data.nodes.map(n => [n.id, n]));
  const state = { text: "", site: "", status: "", all: false, removed: false, view: "graph",
    open: new Set(), sort: "title", descending: false, ticked: new Set(), network: null };

  function lookOf(n) {
    if (n.status === "fetched") return "read";
    if (n.status === "needs_login") return "login";
    if (n.status === "failed" || n.status === "blocked") return "failed";
    return n.suggestion ? "suggested" : "unread";
  }

  function el(tag, text, attributes) {
    const node = document.createElement(tag);
    if (text !== undefined && text !== null) node.textContent = String(text);
    for (const key of Object.keys(attributes || {})) node.setAttribute(key, attributes[key]);
    return node;
  }

  function matches(n) {
    if (state.site && n.group !== state.site) return false;
    if (state.status && lookOf(n) !== state.status) return false;
    const wanted = state.text.toLowerCase();
    return !wanted || (n.title + " " + (n.url || "")).toLowerCase().includes(wanted);
  }

  function visibleNodes() {
    const narrowed = state.text || state.site || state.status || state.all;
    return data.nodes.filter(n => matches(n) && (narrowed || n.status === "fetched" || n.suggestion));
  }

  const app = document.getElementById("app");
  const header = el("header");
  const main = el("main");
  const graphBox = el("div", null, { id: "graph", role: "img",
    "aria-label": "Link graph. The List view holds the same information." });
  const listBox = el("div", null, { id: "list" });
  const panel = el("aside", null, { id: "panel", "aria-live": "polite" });
  const message = el("span", null, { id: "message", class: "muted" });

  function control(label, node) {
    node.setAttribute("aria-label", label);
    header.appendChild(node);
    return node;
  }

  function toggle(label, key) {
    const button = control(label, el("button", label, { type: "button", "aria-pressed": "false" }));
    button.addEventListener("click", () => {
      state[key] = !state[key];
      button.setAttribute("aria-pressed", String(state[key]));
      draw();
    });
  }

  function choice(label, key, options) {
    const select = control(label, el("select"));
    select.appendChild(el("option", label, { value: "" }));
    for (const [value, text] of options) select.appendChild(el("option", text, { value }));
    select.addEventListener("change", () => { state[key] = select.value; draw(); });
  }

  header.appendChild(el("h1", data.goal ? "Goal: " + data.goal : "Link graph"));
  const search = control("Search title or address", el("input", null,
    { type: "search", placeholder: "Search" }));
  search.addEventListener("input", () => { state.text = search.value; draw(); });
  choice("All sites", "site", [...new Set(data.nodes.map(n => n.group))].sort().map(g => [g, g]));
  choice("All statuses", "status", Object.entries(LOOK).map(([k, v]) => [k, v.label]));
  toggle("Show all found links", "all");
  toggle("Show removed links", "removed");
  const viewButton = control("List view", el("button", "List view",
    { type: "button", "aria-pressed": "false" }));
  viewButton.addEventListener("click", () => {
    state.view = state.view === "graph" ? "list" : "graph";
    viewButton.setAttribute("aria-pressed", String(state.view === "list"));
    draw();
  });
  const copy = control("Copy request", el("button", "Copy request", { type: "button" }));
  copy.hidden = !data.nodes.some(n => n.suggestion);
  copy.addEventListener("click", () => {
    const ids = [...state.ticked].sort((a, b) => a - b).map(i => "S" + i).join(", ");
    const request = "Approve crawl-and-graph suggestions " + ids;
    if (!ids) { message.textContent = "Tick suggestions first."; return; }
    const shown = () => { message.textContent = request; };
    if (navigator.clipboard) navigator.clipboard.writeText(request).then(shown, shown);
    else shown();
  });
  if (data.hidden_private) header.appendChild(el("span",
    data.hidden_private + " private item(s) hidden", { class: "muted" }));
  header.appendChild(message);
  main.append(graphBox, listBox, panel);
  app.append(header, main);

  function showPanel(id) {
    panel.replaceChildren();
    const n = byId.get(id);
    if (!n) {
      panel.appendChild(el("p", "Select a page to see its details.", { class: "muted" }));
      return;
    }
    panel.appendChild(el("h2", n.title));
    const rows = [["Site", n.group], ["Status", LOOK[lookOf(n)].label], ["Reason", n.reason],
      ["Links in", n["in"]], ["Links out", n.out], ["Words", n.words || null],
      ["Read", n.fetched_at], ["Note", n.note]];
    for (const [name, value] of rows)
      if (value !== null && value !== undefined && value !== "")
        panel.appendChild(el("div", name + ": " + value));
    if (n.url && /^https?:\/\//i.test(n.url)) {
      const link = el("a", "Open page", { target: "_blank", rel: "noopener noreferrer" });
      link.href = n.url;
      panel.appendChild(link);
    }
    if (n.suggestion) {
      const label = el("label");
      const box = el("input", null, { type: "checkbox" });
      box.checked = state.ticked.has(n.suggestion.id);
      box.addEventListener("change", () => {
        if (box.checked) state.ticked.add(n.suggestion.id);
        else state.ticked.delete(n.suggestion.id);
      });
      label.append(box, el("span", " Suggestion S" + n.suggestion.id));
      panel.appendChild(label);
      for (const reason of n.suggestion.reasons || []) panel.appendChild(el("div", reason));
    }
    for (const [heading, mine, other] of [["Links to", "from", "to"], ["Linked from", "to", "from"]]) {
      const found = data.edges.filter(e => e[mine] === id && (state.removed || !e.closed));
      if (!found.length) continue;
      panel.appendChild(el("h3", heading));
      const list = el("ul");
      for (const edge of found.slice(0, 100)) {
        const target = byId.get(edge[other]);
        const button = el("button", target.title, { type: "button" });
        button.addEventListener("click", () => showPanel(target.id));
        const item = el("li");
        item.appendChild(button);
        list.appendChild(item);
      }
      panel.appendChild(list);
    }
  }

  function drawList(nodes) {
    const table = el("table");
    const head = el("tr");
    const columns = [["title", "Title"], ["group", "Site"], ["status", "Status"], ["in", "Links in"],
      ["out", "Links out"]];
    for (const [key, label] of columns) {
      const cell = el("th", null, { scope: "col" });
      if (state.sort === key)
        cell.setAttribute("aria-sort", state.descending ? "descending" : "ascending");
      const button = el("button", label, { type: "button" });
      button.addEventListener("click", () => {
        state.descending = state.sort === key && !state.descending;
        state.sort = key;
        draw();
      });
      cell.appendChild(button);
      head.appendChild(cell);
    }
    table.appendChild(head);
    const value = n => state.sort === "status" ? LOOK[lookOf(n)].label : n[state.sort];
    const sorted = [...nodes].sort((a, b) => {
      const x = value(a), y = value(b);
      const order = typeof x === "number" ? x - y : String(x).localeCompare(String(y));
      return (state.descending ? -order : order) || a.id.localeCompare(b.id);
    });
    for (const n of sorted) {
      const row = el("tr");
      const cell = el("td");
      const button = el("button", n.title, { type: "button" });
      button.addEventListener("click", () => showPanel(n.id));
      cell.appendChild(button);
      row.appendChild(cell);
      for (const text of [n.group, LOOK[lookOf(n)].label, n["in"], n.out])
        row.appendChild(el("td", text));
      table.appendChild(row);
    }
    listBox.replaceChildren(el("p", sorted.length + " item(s)", { class: "muted" }), table);
  }

  // Above MAX_DRAWN visible nodes, sites are drawn as one circle each until opened.
  function drawnItems(nodes) {
    if (nodes.length <= MAX_DRAWN) return { shown: nodes, groups: new Map() };
    const sites = new Map();
    for (const n of nodes) {
      if (!sites.has(n.group)) sites.set(n.group, []);
      sites.get(n.group).push(n);
    }
    let room = MAX_DRAWN - sites.size;
    const shown = [], groups = new Map();
    for (const [site, members] of sites) {
      if (state.open.has(site) && room > 0) {
        const part = members.slice(0, room + 1);
        shown.push(...part);
        room -= part.length - 1;
        if (part.length < members.length) groups.set(site, members.slice(part.length));
      } else groups.set(site, members);
    }
    return { shown, groups };
  }

  function drawGraph(nodes) {
    const { shown, groups } = drawnItems(nodes);
    const place = new Map();
    const items = [];
    const dark = window.matchMedia("(prefers-color-scheme: dark)").matches;
    for (const n of shown) {
      const look = LOOK[lookOf(n)];
      place.set(n.id, n.id);
      items.push({ id: n.id, label: n.title.slice(0, 40), title: n.title + " (" + look.label + ")",
        shape: look.shape, color: look.color, size: 8 + 4 * Math.sqrt(n["in"]) });
    }
    const siteIds = new Map();
    for (const [site, members] of [...groups].slice(0, MAX_DRAWN - shown.length)) {
      const id = "site:" + siteIds.size;
      siteIds.set(id, site);
      for (const n of members) place.set(n.id, id);
      items.push({ id, label: site + " (" + members.length + ")", shape: "dot",
        color: "#6e7781", size: 14 + 2 * Math.sqrt(members.length) });
    }
    const seen = new Set();
    const edges = [];
    for (const e of data.edges) {
      const from = place.get(e.from), to = place.get(e.to);
      if (!from || !to || from === to || (e.closed && !state.removed)) continue;
      const key = from + ">" + to + ">" + e.kind;
      if (seen.has(key)) continue;
      seen.add(key);
      edges.push({ from, to, arrows: "to", dashes: e.kind === "contains" || e.closed });
    }
    if (state.network) state.network.destroy();
    const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const big = items.length > 150;
    state.network = new vis.Network(graphBox, { nodes: items, edges }, {
      nodes: { font: { color: dark ? "#e6e8eb" : "#1c1e21" } },
      edges: { color: { color: dark ? "#4b525b" : "#b9c0c8" }, smooth: false },
      layout: { improvedLayout: !big, randomSeed: 7 },
      physics: { solver: "forceAtlas2Based",
        stabilization: { iterations: big ? 120 : 300, updateInterval: 25 } },
      interaction: { tooltipDelay: 150, keyboard: false }
    });
    state.network.once("stabilizationIterationsDone", () => {
      state.network.setOptions({ physics: false });
      graphBox.dataset.ready = "true";
    });
    if (still) state.network.stabilize();
    state.network.on("click", event => {
      const id = event.nodes[0];
      if (id === undefined) return;
      if (siteIds.has(id)) { state.open.add(siteIds.get(id)); draw(); }
      else showPanel(id);
    });
    graphBox.dataset.drawn = String(items.length);
  }

  function draw() {
    const nodes = visibleNodes();
    graphBox.hidden = state.view !== "graph";
    listBox.hidden = state.view !== "list";
    graphBox.dataset.ready = "false";
    if (state.view === "list") drawList(nodes);
    else drawGraph(nodes);
    message.textContent = nodes.length ? "" : "Nothing matches.";
  }

  showPanel(null);
  draw();
})();
