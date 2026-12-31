"use strict";
let state = null,
  connected = false,
  sending = false,
  challenge = null,
  signature = "";
const $ = (id) => document.getElementById(id);
const names = { island: "The Island", theisland: "The Island", ragnarok: "Ragnarok", fjordur: "Fjordur" };
const title = (x) => names[x] || x;
function node(tag, text, cls) {
  const n = document.createElement(tag);
  n.textContent = text;
  if (cls) n.className = cls;
  return n;
}
function time(value) {
  return value ? new Date(value).toLocaleTimeString() : "—";
}
function moment(value) {
  return new Date(value).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}
const sources = {
  console: "console",
  web: "dashboard",
  scheduler: "schedule",
  autostart: "autostart",
  recovery: "crash recovery",
};
function eventText(e) {
  const targets = e.targets.length ? e.targets.map(title).join(", ") + " · " : "";
  return node("span", targets + e.message + (sources[e.source] ? " · by " + sources[e.source] : ""), e.level);
}
function date(value) {
  return value ? new Date(value).toLocaleString() : "Not verified yet";
}
const confirmed = ["stop", "restart"]; // these take maps offline
const doing = { start: "Starting", stop: "Stopping", restart: "Restarting", save: "Saving", backup: "Backing up" };
const healths = {
  "running-unverified": "Running",
  starting: "Starting",
  stopping: "Stopping",
  unreachable: "Running, but the game does not respond",
  degraded: "Running, but not as expected",
};
const gib = (mib) => (mib / 1024).toFixed(1);
function duration(minutes) {
  if (minutes < 60) return minutes + " min";
  const hours = Math.floor(minutes / 60);
  return hours < 48 ? hours + " h " + (minutes % 60) + " min" : Math.floor(hours / 24) + " days";
}
function button(action, target, label, cls) {
  const b = node("button", label, cls);
  b.dataset.action = action;
  b.dataset.target = target;
  return b;
}
function render() {
  const ready = connected && state && !state.busy && state.live && !sending;
  $("connection").textContent = !connected
    ? "Disconnected · Controls disabled"
    : state.active
      ? doing[state.active.action] +
        " " +
        state.active.maps.map(title).join(", ") +
        " · since " +
        time(state.active.started)
      : state.busy
        ? "Operation in progress · Please wait"
        : !state.live
          ? "Actions unavailable"
          : sending
            ? "Sending request…"
            : "Connected · Controller ready";
  $("next").textContent =
    connected && state && state.next
      ? "Next: " +
        state.next.action +
        " " +
        (state.next.target === "all" ? "all maps" : title(state.next.target)) +
        (state.next.at ? " · " + moment(state.next.at) : " · waiting")
      : "";
  const notices = [];
  const countdown = connected && state ? state.countdown : null;
  $("countdown").hidden = !countdown;
  if (countdown) {
    const left = countdown.seconds;
    $("countdown-text").textContent =
      (countdown.action === "stop" ? "Stop" : "Restart") +
      " of " +
      countdown.maps.map(title).join(", ") +
      (left > 0
        ? " in " + (left >= 60 ? Math.floor(left / 60) + " min " + (left % 60) + " s" : left + " s")
        : " is starting");
    $("countdown-cancel").disabled = sending || left === 0;
  }
  if (connected && state && state.blocked && !countdown) notices.push(state.blocked);
  if (connected && state && state.maps.length) {
    if (!state.health_enabled)
      notices.push(
        "Health monitoring is disabled, so map states are unknown and the controls stay unavailable. Set health.enabled to true in config/controller.json.",
      );
    if (!state.stop_protected)
      notices.push(
        "Stop is unavailable because player awareness is disabled. Set players.enabled to true in config/controller.json, or use the controller console.",
      );
  }
  $("notice").hidden = !notices.length;
  $("notice").textContent = notices.join(" ");
  $("version").textContent = state ? state.version + (state.update ? " · Update available: " + state.update : "") : "";
  $("version").className = state && state.update ? "warning" : "muted";
  if (!state) {
    document.querySelectorAll("[data-action]").forEach((b) => (b.disabled = true));
    return;
  }
  const next = JSON.stringify(state.maps);
  if (next !== signature) {
    signature = next;
    $("maps").replaceChildren();
    for (const m of state.maps) {
      const card = node("article", "", "map");
      card.append(node("h3", title(m.alias)));
      let status = !m.enabled
        ? "Disabled"
        : m.state === "offline"
          ? "Offline"
          : m.health === "ready"
            ? "Online"
            : m.state === "running"
              ? (healths[m.health] ?? "Running · " + m.health)
              : m.state === "unknown"
                ? "State unknown"
                : m.state[0].toUpperCase() + m.state.slice(1);
      card.append(
        node(
          "div",
          status,
          "status " +
            (m.enabled && m.state === "running" && m.health === "ready"
              ? "ready"
              : m.state !== "offline" && m.enabled
                ? "warning"
                : ""),
        ),
      );
      if (m.note && m.enabled) card.append(node("div", m.note, "alarm"));
      else if (m.expected && m.enabled)
        card.append(node("div", m.expected === "online" ? "Should be online" : "Needs attention", "alarm"));
      const facts = node("dl", "", "facts");
      for (const [label, value] of [
        ["Players", m.players === null ? null : String(m.players)],
        ["CPU", m.cpu === null ? null : m.cpu + "%"],
        [
          "Memory",
          m.memory === null ? null : gib(m.memory) + (m.memory_limit ? " of " + gib(m.memory_limit) : "") + " GB",
        ],
        ["Running for", m.uptime === null ? null : duration(m.uptime)],
      ]) {
        const box = node("div", "");
        box.append(node("dt", label), node("dd", value === null ? "—" : value));
        if (label === "Players" && m.players_at) box.title = "Counted at " + time(m.players_at);
        facts.append(box);
      }
      if (m.enabled && m.state !== "offline") card.append(facts);
      card.append(node("div", "Last verified save: " + date(m.last_save), "save"));
      const a = node("div", "", "actions");
      a.append(
        button("start", m.alias, "Start"),
        button("save", m.alias, "Save", "primary"),
        button("restart", m.alias, "Restart"),
        button("stop", m.alias, "Stop", "danger"),
      );
      card.append(a);
      $("maps").append(card);
    }
    const list = $("message-target"),
      chosen = list.value;
    list.replaceChildren();
    for (const [value, label] of [
      ["all", "All maps"],
      ...state.maps.filter((m) => m.enabled).map((m) => [m.alias, title(m.alias)]),
    ]) {
      const o = node("option", label);
      o.value = value;
      list.append(o);
    }
    if ([...list.options].some((o) => o.value === chosen)) list.value = chosen;
  }
  $("message-send").disabled = !(ready && $("message-text").value.trim());
  const active = state.maps.filter((m) => m.enabled);
  document.querySelectorAll("[data-action]").forEach((b) => {
    const target = b.dataset.target;
    const maps = target === "all" ? active : active.filter((m) => m.alias === target);
    const known = maps.length && maps.every((m) => ["offline", "running"].includes(m.state));
    const possible =
      b.dataset.action === "start" ? maps.some((m) => m.state === "offline") : maps.some((m) => m.state === "running");
    b.disabled = !(ready && known && possible && (!confirmed.includes(b.dataset.action) || state.stop_protected));
    b.title = !b.disabled
      ? ""
      : !connected
        ? "No connection with the controller"
        : state.blocked
          ? state.blocked
          : !ready
            ? "Another action is running"
            : !known
              ? "The state of the map is unknown or changing"
              : !possible
                ? b.dataset.action === "start"
                  ? "Already online"
                  : "Not online"
                : "Player check is off";
  });
  const eventSig = JSON.stringify(state.events);
  if ($("events").dataset.signature !== eventSig) {
    $("events").dataset.signature = eventSig;
    $("events").replaceChildren();
    for (const e of [...state.events].reverse()) {
      const li = node("li", "");
      li.append(node("time", time(e.at)));
      li.append(eventText(e));
      $("events").append(li);
    }
  }
}
async function poll() {
  try {
    const r = await fetch("/api/state", {
      cache: "no-store",
      credentials: "same-origin",
      signal: AbortSignal.timeout(8000),
    });
    if (!r.ok) throw Error();
    state = await r.json();
    connected = true;
  } catch {
    connected = false;
  }
  render();
  setTimeout(poll, 2500);
}
async function post(route, payload) {
  const r = await fetch(route, {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", "X-CSRF-Token": state.csrf },
    body: JSON.stringify(payload),
  });
  const result = await r.json();
  if (!r.ok) throw Error(result.error || "Request refused");
  return result;
}
async function act(action, target) {
  if (sending || !connected || !state || state.busy || !state.live) return;
  sending = true;
  render();
  try {
    if (confirmed.includes(action)) {
      challenge = await post("/api/prepare", { action, target });
      challenge.target = target;
      challenge.action = action;
      if (action === "restart")
        challenge.maps = challenge.maps.filter((alias) =>
          state.maps.some((m) => m.alias === alias && m.state === "running"),
        );
      $("confirm-title").textContent = action === "stop" ? "Confirm stop" : "Confirm restart";
      $("restart-note").hidden = action !== "restart";
      $("stop-maps").textContent = "Selected maps: " + challenge.maps.map(title).join(", ");
      const online = state.maps.filter((m) => challenge.maps.includes(m.alias) && m.players > 0);
      $("stop-players").textContent = online.length
        ? "Players at the last count: " + online.map((m) => title(m.alias) + " " + m.players).join(", ")
        : "";
      $("when").value = "now";
      whenLabel();
      $("expected").textContent = challenge.phrase;
      $("phrase").value = "";
      $("stop-confirm").disabled = true;
      $("confirm").showModal();
      $("phrase").focus();
    } else {
      await post("/api/action", { action, target });
      state.busy = true;
    }
  } catch (e) {
    window.alert(e.message);
  } finally {
    sending = false;
    render();
  }
}
document.addEventListener("click", (e) => {
  const b = e.target.closest("button[data-action]");
  if (b && !b.disabled) act(b.dataset.action, b.dataset.target);
});
const typed = () => $("phrase").value.trim().toUpperCase();
function whenLabel() {
  const when = $("when").value,
    action = challenge ? challenge.action : "stop";
  $("stop-confirm").textContent =
    when === "now" ? "Confirm " + action : when === "force" ? "Force " + action : "Start countdown";
  $("when-note").textContent =
    when === "now"
      ? "Refused when a player is online or the number of players is unknown."
      : when === "force"
        ? "Players who are online are disconnected without a warning."
        : "Players see a message in the game now and again shortly before. After that it continues, also when players are still online. You can cancel until then. Maps that are offline are skipped.";
}
$("when").onchange = whenLabel;
$("countdown-cancel").onclick = async () => {
  if (sending) return;
  sending = true;
  render();
  try {
    await post("/api/countdown/cancel", {});
    state.countdown = null;
  } catch (e) {
    window.alert(e.message);
  } finally {
    sending = false;
    render();
  }
};
$("phrase").addEventListener("input", () => {
  $("stop-confirm").disabled = !challenge || typed() !== challenge.phrase;
});
$("phrase").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !$("stop-confirm").disabled) $("stop-confirm").click();
});
$("cancel").onclick = () => $("confirm").close();
$("confirm").addEventListener("close", () => {
  challenge = null;
  $("phrase").value = "";
});
$("stop-confirm").onclick = async () => {
  if (!challenge || sending || typed() !== challenge.phrase) return;
  const c = challenge;
  const when = $("when").value,
    options = when === "now" ? {} : when === "force" ? { force: true } : { delay: Number(when) };
  challenge = null;
  $("confirm").close();
  sending = true;
  render();
  try {
    await post("/api/action", {
      action: c.action,
      target: c.target,
      token: c.token,
      confirmation: c.phrase,
      ...options,
    });
    state.busy = true;
  } catch (e) {
    window.alert(e.message);
  } finally {
    sending = false;
    render();
  }
};
$("message-text").addEventListener("input", render);
$("message-send").onclick = async () => {
  const message = $("message-text").value.trim();
  if (!message || sending || !connected || !state || state.busy || !state.live) return;
  sending = true;
  render();
  try {
    await post("/api/broadcast", { target: $("message-target").value, message });
    $("message-text").value = "";
    state.busy = true;
  } catch (e) {
    window.alert(e.message);
  } finally {
    sending = false;
    render();
  }
};
let statusTimer;
async function loadStatus() {
  clearTimeout(statusTimer);
  if ($("status-panel").hidden) return;
  try {
    const r = await fetch("/api/status", {
      cache: "no-store",
      credentials: "same-origin",
      signal: AbortSignal.timeout(8000),
    });
    if (!r.ok) throw 0;
    const data = await r.json(),
      box = $("status-groups"),
      list = $("schedules");
    box.replaceChildren();
    for (const group of data.groups) {
      const card = node("article", undefined, group.title === "Cluster" ? "map wide" : "map");
      card.append(node("h3", group.title));
      for (const row of group.rows) {
        const line = node("div", undefined, "row");
        line.append(node("span", row.label, "muted"), node("span", row.value, row.level));
        card.append(line);
      }
      if (group.title === "Controller") {
        const line = node("div", undefined, "row");
        line.append(node("span", "Running since", "muted"), node("span", new Date(data.started).toLocaleString()));
        card.append(line);
      }
      box.append(card);
    }
    list.replaceChildren();
    if (!data.schedules.length) list.append(node("li", "No schedules configured.", "muted"));
    for (const item of data.schedules) {
      const li = node("li");
      li.append(
        node(
          "time",
          item.next
            ? new Date(item.next).toLocaleString([], {
                weekday: "short",
                day: "numeric",
                month: "short",
                hour: "2-digit",
                minute: "2-digit",
              })
            : "Off",
        ),
        node(
          "span",
          item.action[0].toUpperCase() +
            item.action.slice(1) +
            " " +
            (item.target === "all" ? "all maps" : title(item.target)) +
            " · " +
            item.name,
          item.next ? "" : "muted",
        ),
      );
      list.append(li);
    }
  } catch (_) {
    $("status-groups").replaceChildren(node("p", "Status is not available. Trying again…", "warning"));
  } finally {
    statusTimer = setTimeout(loadStatus, 10000);
  }
}
let historyBefore = null,
  historyRequest = 0;
async function loadHistory(older) {
  const request = ++historyRequest;
  const query = new URLSearchParams();
  if (older && historyBefore) query.set("before", historyBefore);
  if ($("history-map").value) query.set("map", $("history-map").value);
  if ($("history-problems").checked) query.set("problems", "1");
  const list = $("history-events");
  $("history-more").disabled = true;
  try {
    const r = await fetch("/api/history" + (query.size ? "?" + query : ""), {
      cache: "no-store",
      credentials: "same-origin",
      signal: AbortSignal.timeout(8000),
    });
    if (!r.ok) throw Error();
    const data = await r.json();
    if (request !== historyRequest) return; // a newer choice was made meanwhile
    if (!older) list.replaceChildren();
    for (const e of data.events) {
      const li = node("li");
      li.append(node("time", moment(e.at)));
      li.append(eventText(e));
      list.append(li);
    }
    historyBefore = data.before;
    if (!list.children.length) list.append(node("li", "Nothing recorded for this choice.", "muted"));
  } catch {
    if (request !== historyRequest) return;
    if (!older) list.replaceChildren(node("li", "Could not load the history. Try again.", "warning"));
  }
  $("history-more").hidden = !historyBefore;
  $("history-more").disabled = false;
}
let settings = null;
async function loadSettings(refresh) {
  const box = $("settings-messages");
  box.replaceChildren(node("p", "Reading the settings…", "muted"));
  $("settings-refresh").disabled = true;
  try {
    const r = await fetch("/api/settings" + (refresh ? "?refresh=1" : ""), {
      cache: "no-store",
      credentials: "same-origin",
      signal: AbortSignal.timeout(60000),
    });
    if (!r.ok) throw Error();
    settings = await r.json();
    const chosen = $("settings-category").value;
    const all = node("option", "All categories");
    all.value = "";
    const names = [...new Set(settings.rows.map((row) => row.category))];
    $("settings-category").replaceChildren(all, ...names.map((name) => node("option", name)));
    if (names.includes(chosen)) $("settings-category").value = chosen;
    if (settings.maps.length < 2 && $("settings-view").value === "differs") $("settings-view").value = "changed";
    drawSettings();
  } catch {
    settings = null;
    $("settings-table").replaceChildren();
    $("settings-count").textContent = "";
    box.replaceChildren(node("p", "Could not read the settings. Try again.", "warning"));
  }
  $("settings-refresh").disabled = false;
}
const cellNotes = { default: "default", start: "start command", conflict: "set more than once", hidden: "hidden" };
const changeStates = {
  waiting: "Waiting for the next start",
  writing: "Not confirmed; see the console",
  applied: "Changed",
  failed: "Not changed",
  cancelled: "Cancelled",
  replaced: "Replaced by a newer change",
};
function drawChanges() {
  const box = $("settings-changes"),
    unfolded = !!box.querySelector("details[open]"),
    open = settings.changes.filter((c) => ["waiting", "writing"].includes(c.status)),
    recent = settings.changes.filter((c) => !open.includes(c)).slice(0, 5);
  box.replaceChildren();
  if (!open.length && !recent.length) return;
  const waiting = node("ul", undefined, "changes"),
    finished = node("ul", undefined, "changes");
  for (const c of [...open, ...recent]) {
    const li = node("li"),
      text = node("span", title(c.map) + " · " + c.name + " → " + (c.value ?? "default"));
    text.append(
      node(
        "small",
        changeStates[c.status] + (c.reason ? ": " + c.reason : "") + (c.finished ? " · " + moment(c.finished) : ""),
      ),
    );
    li.append(text);
    if (c.status === "waiting") {
      const b = node("button", "Cancel");
      b.onclick = async () => {
        b.disabled = true;
        try {
          await post("/api/settings/cancel", { id: c.id });
        } catch (e) {
          alert(e.message);
        }
        loadSettings();
      };
      li.append(b);
    } else if (c.status === "applied" && settings.writable.includes(c.map)) {
      const row = settings.rows.find((r) => r.editable && r.ref === c.ref);
      if (row) {
        const b = node("button", "Undo");
        b.onclick = () => openEdit(row, [c.map], c.previous);
        li.append(b);
      }
    }
    (open.includes(c) ? waiting : finished).append(li);
  }
  if (open.length) box.append(node("h3", "Waiting changes"), waiting);
  if (recent.length) {
    const more = node("details"),
      failed = recent.filter((c) => c.status === "failed").length;
    more.open = unfolded;
    more.append(node("summary", "Recent changes" + (failed ? " (" + failed + " failed)" : "")), finished);
    box.append(more);
  }
}
let editing = null,
  plan = null;
function clearPlan() {
  plan = null;
  $("edit-save").disabled = true;
  $("edit-preview").replaceChildren();
}
function openEdit(row, maps, value) {
  editing = row;
  clearPlan();
  const known = Object.values(row.cells).find((c) => c.value !== null && c.source !== "conflict");
  $("edit-title").textContent = row.label;
  $("edit-name").textContent = row.name + " in " + row.file;
  const isBool = row.kind === "bool";
  $("edit-bool").hidden = !isBool;
  $("edit-value").hidden = isBool;
  $("edit-value").inputMode = row.kind === "text" || row.ref.includes("|") ? "text" : "decimal";
  const start = value !== undefined && value !== null ? value : known ? known.value : (row.default ?? "");
  if (isBool) $("edit-bool").value = String(start).toLowerCase() === "true" ? "True" : "False";
  else $("edit-value").value = start;
  // Without a known default, removing the line is left to the file itself.
  $("edit-default").parentElement.hidden = row.ref.includes("|");
  $("edit-default").checked = value === null;
  $("edit-default-text").textContent =
    "Use ARK's default" + (row.default === null ? "" : " (" + row.default + ")") + " and remove the line from the file";
  const box = $("edit-maps");
  box.replaceChildren(node("legend", "Maps"));
  for (const map of settings.writable) {
    const line = node("label", undefined, "check"),
      input = node("input");
    input.type = "checkbox";
    input.value = map;
    input.checked = !maps || maps.includes(map);
    const c = row.cells[map];
    line.append(input, node("span", title(map) + (c && c.value !== null ? " · now " + c.value : "")));
    box.append(line);
  }
  lockValue();
  $("edit").showModal();
}
function lockValue() {
  $("edit-value").disabled = $("edit-bool").disabled = $("edit-default").checked;
}
$("edit").addEventListener("input", () => {
  lockValue();
  clearPlan();
});
$("edit-cancel").onclick = () => $("edit").close();
$("edit-check").onclick = async () => {
  clearPlan();
  const box = $("edit-preview"),
    maps = [...document.querySelectorAll("#edit-maps input:checked")].map((x) => x.value);
  if (!maps.length) {
    box.append(node("p", "Choose at least one map.", "warning"));
    return;
  }
  const value = $("edit-default").checked
    ? null
    : editing.kind === "bool"
      ? $("edit-bool").value
      : $("edit-value").value;
  $("edit-check").disabled = true;
  box.append(node("p", "Reading the files…", "muted"));
  try {
    const result = await post("/api/settings/preview", { name: editing.ref, value, maps });
    box.replaceChildren();
    for (const row of result.maps) {
      const item = node("div", undefined, "planned");
      item.append(node("strong", title(row.map)));
      if (row.error) item.append(node("p", "Not changed: " + row.error, "warning"));
      else {
        item.append(node("code", "− " + (row.before ?? "(not in the file)")));
        item.append(node("code", "+ " + (row.after ?? "(line removed, ARK's default)")));
        item.append(
          node(
            "small",
            row.when === "now"
              ? "The map is offline: the file is changed right away."
              : "The map is online: changed at the next start or restart by the controller.",
          ),
        );
      }
      box.append(item);
    }
    plan = result.token;
    $("edit-save").disabled = !plan;
    if (plan) $("edit-save").focus();
  } catch (e) {
    box.replaceChildren(node("p", e.message, "warning"));
  }
  $("edit-check").disabled = false;
};
$("edit-save").onclick = async () => {
  if (!plan) return;
  const token = plan;
  $("edit-save").disabled = true;
  try {
    await post("/api/settings/save", { token });
    $("edit").close();
    setTimeout(loadSettings, 1500);
  } catch (e) {
    clearPlan();
    $("edit-preview").replaceChildren(node("p", e.message, "warning"));
  }
};
function drawSettings() {
  if (!settings) return;
  const box = $("settings-messages"),
    table = $("settings-table"),
    maps = settings.maps;
  box.replaceChildren();
  for (const [map, text] of Object.entries(settings.errors))
    box.append(node("p", (map ? title(map) + ": " : "") + text, "warning"));
  for (const [map, lines] of Object.entries(settings.warnings))
    for (const line of lines) box.append(node("p", title(map) + ": " + line, "warning"));
  if (settings.unread.length)
    box.append(
      node(
        "p",
        "Reading is off for: " +
          settings.unread.map(title).join(", ") +
          ". Turn it on in the console with map edit NAME game_settings=read.",
        "muted",
      ),
    );
  drawChanges();
  const view = $("settings-view").value,
    category = $("settings-category").value,
    words = $("settings-search").value.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const rows = settings.rows.filter(
    (row) =>
      (view === "all" || row[view]) &&
      (!category || row.category === category) &&
      words.every((word) => (row.label + " " + row.name).toLowerCase().includes(word)),
  );
  table.replaceChildren();
  if (rows.length) {
    const head = node("tr");
    head.append(node("th", "Setting"), ...maps.map((map) => node("th", title(map))), node("th", "Default"));
    const top = node("thead");
    top.append(head);
    const body = node("tbody");
    let group = null;
    for (const row of rows) {
      if (row.category !== group) {
        group = row.category;
        const line = node("tr", undefined, "group"),
          cell = node("th", group);
        cell.colSpan = maps.length + 2;
        line.append(cell);
        body.append(line);
      }
      const line = node("tr", undefined, row.differs ? "differs" : ""),
        name = node("th", row.editable && settings.writable.length ? undefined : row.label);
      if (row.editable && settings.writable.length) {
        const b = node("button", row.label, "link");
        b.onclick = () => openEdit(row);
        name.append(b);
      }
      name.scope = "row";
      name.title = row.file + " [" + row.section + "] " + row.name;
      line.append(name);
      for (const map of maps) {
        const c = row.cells[map],
          cell = node(
            "td",
            c.source === "hidden"
              ? (c.value ?? "Set")
              : c.value === null
                ? "Not set"
                : c.value === ""
                  ? "Empty"
                  : c.value,
            c.source,
          );
        cell.dataset.map = title(map);
        if (cellNotes[c.source]) cell.append(node("small", cellNotes[c.source]));
        line.append(cell);
      }
      const standard = node("td", row.default ?? "—", "standard");
      standard.dataset.map = "Default";
      line.append(standard);
      body.append(line);
    }
    table.append(top, body);
  }
  $("settings-count").textContent = !maps.length
    ? ""
    : rows.length
      ? rows.length + (rows.length === 1 ? " setting" : " settings") + " · read at " + time(settings.at)
      : view === "differs"
        ? "No differences between these maps · read at " + time(settings.at)
        : "Nothing found for this choice.";
}
function show(page) {
  for (const name of ["dashboard", "settings-panel", "history-panel", "status-panel"]) $(name).hidden = name !== page;
  $("pages").hidden = page !== "dashboard";
  clearTimeout(statusTimer);
  if (page === "status-panel") loadStatus();
  if (page === "settings-panel") loadSettings();
  if (page === "history-panel") {
    const all = node("option", "All maps");
    all.value = "";
    const maps = (state ? state.maps : []).map((m) => {
      const option = node("option", title(m.alias));
      option.value = m.alias;
      return option;
    });
    $("history-map").replaceChildren(all, ...maps);
    loadHistory();
  }
}
for (const b of document.querySelectorAll("[data-page]")) b.onclick = () => show(b.dataset.page + "-panel");
for (const b of document.querySelectorAll(".back")) b.onclick = () => show("dashboard");
$("history-map").onchange = $("history-problems").onchange = () => loadHistory();
$("history-more").onclick = () => loadHistory(true);
$("settings-refresh").onclick = () => loadSettings(true);
for (const id of ["settings-view", "settings-category", "settings-search"])
  $(id).addEventListener("input", drawSettings);
render();
poll();
