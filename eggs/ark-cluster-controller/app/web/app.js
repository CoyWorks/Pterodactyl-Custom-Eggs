"use strict";
let state = null,
  connected = false,
  sending = false,
  challenge = null,
  signature = "";
const $ = (id) => document.getElementById(id);
const names = {
  island: "The Island",
  theisland: "The Island",
  center: "The Center",
  thecenter: "The Center",
  scorchedearth: "Scorched Earth",
  crystalisles: "Crystal Isles",
  lostisland: "Lost Island",
};
const title = (x) =>
  names[x] ||
  String(x)
    .replace(/[^A-Za-z0-9]+/g, " ")
    .trim()
    .replace(/\b[a-z]/g, (c) => c.toUpperCase());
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
  sleep: "sleep",
  discord: "Discord",
};
function eventText(e) {
  const targets = e.targets.length ? e.targets.map(title).join(", ") + " · " : "";
  return node(
    "span",
    targets +
      e.message +
      (e.user && e.user !== "admin" ? " · by " + e.user : sources[e.source] ? " · by " + sources[e.source] : ""),
    e.level,
  );
}
function date(value) {
  return value ? new Date(value).toLocaleString() : "Not verified yet";
}
const confirmed = ["stop", "restart"]; // these take maps offline
const doing = {
  start: "Starting",
  stop: "Stopping",
  restart: "Restarting",
  save: "Saving",
  backup: "Backing up",
  restore: "Restoring",
};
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
  const me = state.me,
    operate = me.role !== "viewer";
  $("pages")
    .querySelectorAll("button")
    .forEach((b) => (b.hidden = me.role !== "admin" && b.dataset.page !== "history"));
  $("message-box").hidden = !operate;
  $("all-maps").hidden = !operate || !me.everywhere;
  $("countdown-cancel").hidden = !operate;
  if (me.role !== "admin") $("version").textContent += " · Signed in as " + me.name;
  for (const option of $("when").options)
    option.hidden = option.disabled = me.role !== "admin" && option.value !== "now";
  const next = JSON.stringify([state.maps, operate]);
  if (next !== signature) {
    signature = next;
    $("maps").replaceChildren();
    for (const m of state.maps) {
      const card = node("article", "", "map");
      card.append(node("h3", title(m.alias)));
      let status = !m.enabled
        ? "Disabled"
        : m.state === "offline"
          ? m.asleep
            ? "Asleep · nobody was playing"
            : "Offline"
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
      if (m.update) card.append(node("div", "Update available; restart to install it", "save warning"));
      card.append(node("div", "Last verified save: " + date(m.last_save), "save"));
      const a = node("div", "", "actions");
      a.append(
        button("start", m.alias, "Start"),
        button("save", m.alias, "Save", "primary"),
        button("restart", m.alias, "Restart"),
        button("stop", m.alias, "Stop", "danger"),
        button("day", m.alias, "Make it day", "quiet"),
      );
      if (operate) card.append(a);
      $("maps").append(card);
    }
    const list = $("message-target"),
      chosen = list.value;
    list.replaceChildren();
    for (const [value, label] of [
      ...(me.everywhere ? [["all", "All maps"]] : []),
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
      box = $("status-groups");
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
  } catch (_) {
    $("status-groups").replaceChildren(node("p", "Status is not available. Trying again…", "warning"));
  } finally {
    statusTimer = setTimeout(loadStatus, 10000);
  }
}
const roles = { viewer: "May look", operator: "May operate maps", admin: "May do everything" };
let users = null,
  editedUser = null;
async function loadUsers() {
  try {
    const r = await fetch("/api/users", {
      cache: "no-store",
      credentials: "same-origin",
      signal: AbortSignal.timeout(8000),
    });
    if (!r.ok) throw Error();
    users = await r.json();
  } catch {
    $("users-message").textContent = "Could not read the users.";
    return;
  }
  $("users-message").textContent = users.error || "";
  $("user-new").disabled = !!users.error;
  $("users-rows").replaceChildren(
    line("admin", "May do everything. The password is in secrets/webui.key."),
    ...users.users.map((u) =>
      line(
        u.name,
        roles[u.role] + (u.role === "admin" || u.maps === "all" ? "" : " · " + u.maps.map(title).join(", ")),
        action("Edit", () => openUser(u)),
        action("New password", () => {
          if (confirm("Make a new password for " + u.name + "? The old one stops working."))
            changeUser("reset", { name: u.name });
        }),
        action("Remove", () => {
          if (confirm("Remove " + u.name + "? This person can no longer sign in."))
            changeUser("remove", { name: u.name });
        }),
      ),
    ),
  );
}
async function changeUser(what, data) {
  try {
    const answer = await post("/api/users/" + what, data);
    if (answer.password) showSecret(data.name, answer.password);
  } catch (e) {
    $("users-message").textContent = e.message;
    return;
  }
  loadUsers();
}
function showSecret(name, password) {
  $("secret-name").textContent = name;
  $("secret-value").value = password;
  $("secret-copy").textContent = "Copy";
  $("secret").showModal();
  $("secret-value").select();
}
$("secret-copy").onclick = async () => {
  $("secret-value").select();
  try {
    await navigator.clipboard.writeText($("secret-value").value);
    $("secret-copy").textContent = "Copied";
  } catch {
    $("secret-copy").textContent = "Press Ctrl+C";
  }
};
$("secret-close").onclick = () => $("secret").close();
$("secret").addEventListener("close", () => ($("secret-value").value = ""));
function userRights() {
  const role = $("user-role").value;
  $("user-maps").hidden = role === "admin";
  $("user-note").textContent =
    role === "operator"
      ? "Stop and restart only when nobody is online. Force, countdowns, settings, mods, restoring and schedules stay with administrators."
      : role === "admin"
        ? "Also settings, mods, restoring worlds, schedules and users."
        : "";
}
function openUser(u) {
  editedUser = u ? u.name : null;
  $("user-title").textContent = u ? "Edit user" : "Add user";
  $("user-name").value = u ? u.name : "";
  $("user-name").readOnly = !!u;
  $("user-role").value = u ? u.role : "operator";
  $("user-maps").replaceChildren(
    $("user-maps").firstElementChild,
    ...users.maps.map((map) => {
      const label = node("label", undefined, "check"),
        box = node("input");
      box.type = "checkbox";
      box.value = map;
      box.checked = !u || u.maps === "all" || u.maps.includes(map);
      label.append(box, node("span", title(map)));
      return label;
    }),
  );
  $("user-error").textContent = "";
  userRights();
  $("user").showModal();
}
$("user-role").onchange = userRights;
$("user-new").onclick = () => users && openUser(null);
$("user-cancel").onclick = () => $("user").close();
$("user-save").onclick = async () => {
  const chosen = [...$("user-maps").querySelectorAll("input:checked")].map((box) => box.value),
    data = {
      name: $("user-name").value.trim().toLowerCase(),
      role: $("user-role").value,
      maps: chosen.length === users.maps.length ? "all" : chosen,
    };
  $("user-save").disabled = true;
  try {
    const answer = await post("/api/users/" + (editedUser ? "change" : "add"), data);
    $("user").close();
    if (answer.password) showSecret(data.name, answer.password);
    loadUsers();
  } catch (e) {
    $("user-error").textContent = e.message;
  }
  $("user-save").disabled = false;
};
const grants = {
  start: ["Start", "Starts a map at once. May also agree when somebody asks."],
  ask: ["Ask for a start", "Posts a question with a button. Somebody from the Start table decides."],
  stop: ["Stop", "Saves and stops a map, only when nobody is online."],
  restart: ["Restart", "Saves and restarts a map, only when nobody is online."],
  save: ["Save", "Saves the world of a running map."],
  day: ["Make it day", "Sets the time to morning for everyone on the map, and tries to stop rain and fog."],
  players: ["See players", "Shows the names of the people who play now, only to the person who asks."],
};
let discord = null,
  discordTimer,
  grantAction = null;
async function loadDiscord() {
  clearTimeout(discordTimer);
  if ($("discord-panel").hidden) return;
  try {
    const r = await fetch("/api/discord", {
      cache: "no-store",
      credentials: "same-origin",
      signal: AbortSignal.timeout(25000),
    });
    if (!r.ok) throw Error();
    discord = await r.json();
    drawDiscord();
  } catch {
    $("discord-state").textContent = "Could not read the Discord settings. Trying again…";
  }
  clearTimeout(discordTimer);
  discordTimer = setTimeout(loadDiscord, 5000);
}
function drawDiscord() {
  const d = discord;
  $("discord-turn").disabled = !d.token && !d.enabled;
  $("discord-turn").textContent = d.enabled ? "Turn off" : "Turn on";
  $("discord-state").textContent = d.error
    ? d.error + "."
    : !d.token
      ? "Make a bot in the Discord Developer Portal and put its token in secrets/discord-bot.key. The steps are in docs/DISCORD_BOT.md."
      : !d.enabled
        ? "Off. The token is in place."
        : !d.connected
          ? "Connecting…"
          : "Connected as " +
            d.name +
            (!d.guilds.length
              ? ". Invite the bot to your Discord server first."
              : d.guild
                ? "."
                : ". Choose your Discord server.");
  $("discord-state").className = d.error ? "warning" : "muted";
  $("discord-invite").hidden = !d.invite || !d.enabled;
  if (d.invite) $("discord-invite").href = d.invite;
  $("discord-server").hidden = !d.guilds.length;
  if (document.activeElement !== $("discord-guild")) {
    const none = node("option", "Choose…");
    none.value = "";
    $("discord-guild").replaceChildren(
      ...(d.guild ? [] : [none]),
      ...d.guilds.map((g) => {
        const option = node("option", g.name);
        option.value = g.id;
        return option;
      }),
    );
    $("discord-guild").value = d.guild || "";
  }
  const roleName = (id) => (d.roles.find((r) => r.id === id) || { name: d.connected ? "Removed role " + id : id }).name;
  $("discord-tables").replaceChildren(
    ...(d.guild
      ? Object.entries(grants).map(([what, [heading, text]]) => {
          const box = node("section", undefined, "activity"),
            head = node("div", undefined, "sectionhead"),
            add = action("Add role", () => openGrant(what, null)),
            rows = Object.entries(d.tables[what]);
          add.disabled = !d.roles.length;
          head.append(node("h2", heading), add);
          box.append(head, node("p", text, "muted"));
          if (!rows.length) box.append(node("p", "No roles yet, so nobody may do this."));
          for (const [role, maps] of rows)
            box.append(
              line(
                roleName(role),
                maps === "all" ? "All maps" : maps.map(title).join(", "),
                action("Edit", () => openGrant(what, role)),
                action("Remove", () => changeDiscord("role", { action: what, role, maps: [] })),
              ),
            );
          return box;
        })
      : []),
  );
}
async function changeDiscord(what, data) {
  try {
    await post("/api/discord/" + what, data);
    $("discord-message").textContent = "";
  } catch (e) {
    $("discord-message").textContent = e.message;
  }
  loadDiscord();
}
function openGrant(what, role) {
  grantAction = what;
  const maps = role ? discord.tables[what][role] : "all";
  $("grant-title").textContent = grants[what][0];
  $("grant-role").replaceChildren(
    ...discord.roles
      .filter((r) => r.id === role || (!role && !(r.id in discord.tables[what])))
      .map((r) => {
        const option = node("option", r.name);
        option.value = r.id;
        return option;
      }),
  );
  $("grant-maps").replaceChildren(
    $("grant-maps").firstElementChild,
    ...discord.maps.map((map) => {
      const label = node("label", undefined, "check"),
        box = node("input");
      box.type = "checkbox";
      box.value = map;
      box.checked = maps === "all" || maps.includes(map);
      label.append(box, node("span", title(map)));
      return label;
    }),
  );
  $("grant-error").textContent = "";
  $("grant").showModal();
}
$("discord-turn").onclick = () => changeDiscord("turn", { on: !discord.enabled });
$("discord-guild").onchange = () => {
  const guild = $("discord-guild").value;
  if (discord.guild && !confirm("Use another Discord server? All roles below are removed.")) {
    $("discord-guild").value = discord.guild;
    return;
  }
  $("discord-guild").blur();
  changeDiscord("server", { guild });
};
$("grant-cancel").onclick = () => $("grant").close();
$("grant-save").onclick = async () => {
  const chosen = [...$("grant-maps").querySelectorAll("input:checked")].map((box) => box.value);
  if (!chosen.length) {
    $("grant-error").textContent = "Choose at least one map.";
    return;
  }
  $("grant-save").disabled = true;
  try {
    await post("/api/discord/role", {
      action: grantAction,
      role: $("grant-role").value,
      maps: chosen.length === discord.maps.length ? "all" : chosen,
    });
    $("grant").close();
    loadDiscord();
  } catch (e) {
    $("grant-error").textContent = e.message;
  }
  $("grant-save").disabled = false;
};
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
    groups = new Map();
  // Changes that were saved together, such as a profile, are one line per map.
  for (const c of settings.changes) {
    const key = [c.created, c.map, c.status, c.status === "failed" ? c.id : ""].join("|");
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(c);
  }
  const recent = [...groups.values()].filter((group) => !open.includes(group[0])).slice(0, 5);
  box.replaceChildren();
  if (!open.length && !recent.length) return;
  const waiting = node("ul", undefined, "changes"),
    finished = node("ul", undefined, "changes");
  for (const group of [...[...groups.values()].filter((group) => open.includes(group[0])), ...recent]) {
    const c = group[0],
      many = group.length > 1,
      li = node("li"),
      text = node(
        "span",
        title(c.map) + " · " + (many ? group.length + " settings" : c.name + " → " + (c.value ?? "default")),
      );
    if (many) text.title = group.map((item) => item.name + " → " + (item.value ?? "default")).join("\n");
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
          for (const item of group) await post("/api/settings/cancel", { id: item.id });
        } catch (e) {
          alert(e.message);
        }
        loadSettings();
      };
      li.append(b);
    } else if (c.status === "applied" && many && settings.writable.includes(c.map)) {
      const b = node("button", "Undo");
      b.onclick = () => openUndo(group);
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
      failed = recent.filter((group) => group[0].status === "failed").length;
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
const megabytes = (bytes) => (bytes / 1048576).toFixed(bytes < 1048576 ? 2 : 0) + " MB";
const backupStates = { ready: "Ready", busy: "Being made", failed: "Failed" };
let restorePlan = null,
  backupTimer;
async function loadBackups() {
  clearTimeout(backupTimer);
  if ($("backups-panel").hidden) return;
  let page;
  try {
    const r = await fetch("/api/backups", {
      cache: "no-store",
      credentials: "same-origin",
      signal: AbortSignal.timeout(60000),
    });
    if (!r.ok) throw Error();
    page = await r.json();
  } catch {
    $("backups-message").textContent = "Could not read the backups. Try again.";
    return;
  }
  drawBackups(page);
  const active = state && (state.busy || state.active);
  if (active || page.maps.some((m) => m.restoring || m.rows.some((row) => row.status === "busy")))
    backupTimer = setTimeout(loadBackups, 5000);
}
async function backupAction(run) {
  $("backups-message").textContent = "";
  try {
    await run();
  } catch (e) {
    $("backups-message").textContent = e.message;
  }
  setTimeout(loadBackups, 1000);
}
function askRestore(map, row, offsite) {
  backupAction(async () => {
    restorePlan = await post("/api/backups/prepare", { map, uuid: row.uuid, offsite });
    $("restore-what").textContent =
      title(map) + ": " + moment(row.created) + (offsite ? ", from the copy outside the node" : "");
    $("restore-phrase").value = "";
    $("restore-go").disabled = true;
    $("restore").showModal();
  });
}
function drawOffsite(offsite) {
  $("offsite").hidden = !offsite;
  if (!offsite) return;
  $("offsite-message").textContent = offsite.error ? "No contact: " + offsite.error + "." : "";
  const unfolded = [...$("offsite-rows").querySelectorAll("details[open]")].map((d) => d.dataset.map);
  $("offsite-rows").replaceChildren(
    ...offsite.maps.flatMap((m) => {
      const head = line(
        title(m.map),
        [
          offsite.copying === m.map
            ? "Copying…"
            : m.rows.length
              ? m.rows.length + (m.rows.length === 1 ? " copy" : " copies") + ", newest of " + moment(m.rows[0].created)
              : offsite.error
                ? null
                : "No copies yet. The newest backup that was read back is copied.",
        ],
        ...(m.rows.length ? [action("Restore newest…", () => askRestore(m.map, m.rows[0], true))] : []),
      );
      if (m.error) head.firstChild.append(node("small", "Last copy failed: " + m.error, "warning"));
      if (m.rows.length < 2) return [head];
      const more = node("details");
      more.dataset.map = m.map;
      more.open = unfolded.includes(m.map);
      more.append(
        node("summary", "Older copies (" + (m.rows.length - 1) + ")"),
        ...m.rows.slice(1).map((row) =>
          line(
            moment(row.created),
            megabytes(row.bytes),
            action("Restore…", () => askRestore(m.map, row, true)),
          ),
        ),
      );
      return [head, more];
    }),
  );
}
function drawBackups(page) {
  drawOffsite(page.offsite);
  $("backups-off").hidden = page.on;
  $("backups-all").hidden = $("backups-rules").hidden = !page.on;
  if (page.bridge) {
    $("backups-why").textContent =
      "Backups use the bridge on the node; see backup status in the console. You can switch to the backups of Pterodactyl. Checking saves then goes through the panel too. The shared CrossARK folder is no longer included, also not at a coordinated restart. Backups of the bridge stay on the node.";
    $("backups-enable").textContent = "Switch to Pterodactyl backups";
  }
  const box = $("backups-maps"),
    unfolded = [...box.querySelectorAll("details[open]")].map((d) => d.dataset.map);
  box.replaceChildren();
  for (const m of page.maps) {
    const card = node("section", undefined, "activity"),
      head = node("div", undefined, "sectionhead"),
      make = action("Back up now", () => backupAction(() => post("/api/action", { action: "backup", target: m.map })));
    make.disabled = !state || state.busy || !state.live;
    head.append(node("h2", title(m.map)), make);
    card.append(head);
    if (m.restoring) card.append(node("p", "Restoring; do not start this map.", "warning"));
    if (m.unfinished) {
      const accept = action("I checked this world", () => {
        if (confirm("Allow " + title(m.map) + " to start with the world that is there now? It can be incomplete."))
          backupAction(() => post("/api/backups/accept", { map: m.map }));
      });
      card.append(
        line(
          "The last restore did not finish",
          ["The world can be incomplete, so this map does not start. Restore a backup again."],
          accept,
        ),
      );
    }
    if (m.error) card.append(node("p", m.error, "warning"));
    const own = m.rows.filter((row) => row.kind !== "other"),
      others = m.rows.length - own.length;
    if (!m.error && !own.length) card.append(node("p", "No world backups yet.", "muted"));
    const draw = (row) => {
      const details = [
          megabytes(row.bytes) + " · " + backupStates[row.status] + (row.locked ? " · Locked" : ""),
          row.check
            ? row.check.ok
              ? "Read back: " +
                row.check.files +
                " files, " +
                row.check.profiles +
                " survivors, " +
                row.check.tribes +
                " tribes"
              : "Not usable: " + row.check.reason
            : null,
        ],
        buttons = [];
      if (row.status === "ready") {
        buttons.push(
          action("Check", (e) => {
            e.target.disabled = true;
            e.target.textContent = "Checking…";
            backupAction(() => post("/api/backups/check", { map: m.map, uuid: row.uuid }));
          }),
          action(row.locked ? "Unlock" : "Lock", () =>
            backupAction(() => post("/api/backups/lock", { map: m.map, uuid: row.uuid })),
          ),
          action("Restore…", () => askRestore(m.map, row, false)),
        );
      }
      return line(moment(row.created) + (row.kind === "safety" ? " · before a restore" : ""), details, ...buttons);
    };
    card.append(...own.slice(0, 3).map(draw));
    if (own.length > 3) {
      const more = node("details");
      more.dataset.map = m.map;
      more.open = unfolded.includes(m.map);
      more.append(node("summary", "Older backups (" + (own.length - 3) + ")"), ...own.slice(3).map(draw));
      card.append(more);
    }
    if (others)
      card.append(node("p", others + " other backup(s) of this server are only shown in the panel.", "muted"));
    box.append(card);
  }
  if (page.on) {
    $("retain-now").textContent = page.retain
      ? "Now: keep the newest " +
        page.retain.last +
        ", one per day for " +
        page.retain.daily +
        " days and one per week for " +
        page.retain.weekly +
        " weeks."
      : "Now: nothing is removed. New backups stop at the backup limit of the server.";
    if (page.retain && !$("backups-rules").contains(document.activeElement))
      for (const key of ["last", "daily", "weekly"]) $("retain-" + key).value = page.retain[key];
  }
}
$("backups-refresh").onclick = loadBackups;
$("offsite-now").onclick = () => backupAction(() => post("/api/backups/copy", {}));
$("backups-enable").onclick = () => backupAction(() => post("/api/backups/enable", {}));
$("backups-all").onclick = () => backupAction(() => post("/api/action", { action: "backup", target: "all" }));
$("retain-off").onclick = () => backupAction(() => post("/api/backups/retain", { retain: null }));
$("retain-save").onclick = () => {
  const retain = Object.fromEntries(["last", "daily", "weekly"].map((key) => [key, Number($("retain-" + key).value)]));
  if (
    confirm(
      "After every new backup, older ones that do not fit this rule are removed for good. Locked backups and backups from before a restore stay. Save this rule?",
    )
  )
    backupAction(() => post("/api/backups/retain", { retain }));
};
$("restore-phrase").addEventListener("input", () => {
  $("restore-go").disabled = $("restore-phrase").value.trim().toUpperCase() !== "RESTORE";
});
$("restore-cancel").onclick = () => $("restore").close();
$("restore").addEventListener("close", () => (restorePlan = null));
$("restore-go").onclick = () => {
  if (!restorePlan) return;
  const token = restorePlan.token;
  $("restore").close();
  backupAction(() => post("/api/backups/restore", { token, confirmation: "RESTORE" }));
};
const listStates = {
  off: "Not kept in sync",
  same: "List is up to date",
  waiting: "New list at the next start by the controller",
  conflict: "The file was changed outside the controller",
};
const exclusiveStates = { start: "on (start command)", on: "on", off: "off" };
async function loadPlayers(refresh) {
  const message = $("players-message");
  $("players-refresh").disabled = true;
  let view;
  try {
    const r = await fetch("/api/players" + (refresh ? "?refresh=1" : ""), {
      cache: "no-store",
      credentials: "same-origin",
      signal: AbortSignal.timeout(60000),
    });
    if (!r.ok) throw Error();
    view = await r.json();
    message.textContent = view.error ?? "";
    drawPlayers(view);
  } catch {
    message.textContent = "Could not read the player list. Try again.";
  }
  $("players-refresh").disabled = false;
}
async function changePlayers(route, payload) {
  try {
    await post("/api/players/" + route, payload);
    // Maps that are offline get the list in the background.
    setTimeout(loadPlayers, 1500);
  } catch (e) {
    $("players-message").textContent = e.message;
    return;
  }
  loadPlayers();
}
function line(heading, detail, ...buttons) {
  const item = node("div", undefined, "entry"),
    text = node("div"),
    box = node("div", undefined, "actions");
  text.append(
    node("strong", heading),
    ...[detail]
      .flat()
      .filter(Boolean)
      .map((part) => node("small", part)),
  );
  box.append(...buttons);
  item.append(text, box);
  return item;
}
function action(label, run) {
  const b = node("button", label);
  b.onclick = run;
  return b;
}
function hours(seconds) {
  return seconds < 3600 ? Math.round(seconds / 60) + " min" : (seconds / 3600).toFixed(1) + " h";
}
function drawSeen(activity) {
  $("players-track").disabled = $("players-hint").disabled = !activity;
  $("seen-rows").replaceChildren();
  if (!activity) return;
  $("players-track").checked = activity.track;
  $("players-hint").checked = activity.hint;
  $("players-hint").disabled = !activity.track;
  if (!activity.track) return;
  $("seen-rows").append(node("h3", "Visits"));
  if (!activity.seen.length) $("seen-rows").append(node("p", "Nobody seen yet.", "muted"));
  for (const p of activity.seen.slice(0, 50))
    $("seen-rows").append(
      line(p.name || p.id, [
        (p.online ? "Online on " : "Last seen on ") + title(p.map) + (p.online ? "" : " · " + moment(p.last)),
        "Played " + hours(p.seconds) + " in total",
        p.id,
      ]),
    );
}
const remember = () =>
  changePlayers("remember", {
    track: $("players-track").checked,
    hint: $("players-track").checked && $("players-hint").checked,
  });
$("players-track").onchange = () => {
  if (!$("players-track").checked && !confirm("Delete all remembered visits?")) $("players-track").checked = true;
  else remember();
};
$("players-hint").onchange = remember;
$("survivors-read").onclick = async () => {
  const box = $("survivor-rows");
  $("survivors-read").disabled = true;
  box.replaceChildren(node("p", "Looking at the maps…", "muted"));
  try {
    const answer = await post("/api/players/survivors", {});
    box.replaceChildren(
      ...answer.players.map((p) => {
        const known = playerNames[p.id] || p.name;
        return line(known || p.id, [
          p.maps.map((m) => title(m.map) + (m.at ? " (saved " + moment(m.at) + ")" : "")).join(", "),
          p.maps.length > 1
            ? "Has a survivor on more than one map. Travelling with one normally replaces the other."
            : null,
          known ? p.id : null,
        ]);
      }),
    );
    box.prepend(node("h3", "Survivors"));
    if (!answer.players.length) box.append(node("p", "No survivors found.", "muted"));
    if (answer.unread.length)
      box.append(
        node("p", "Could not read " + answer.unread.map(title).join(", ") + ". This needs File > Read.", "warning"),
      );
  } catch (e) {
    box.replaceChildren(node("p", e.message, "warning"));
  }
  $("survivors-read").disabled = false;
};
let modView = null,
  draft = null,
  modPlan = null;
const modName = (id) => ((modView && modView.rows.find((m) => m.id === id)) || {}).title || modNames[id] || "Mod " + id;
const modNames = {};
function editMods(on) {
  draft = on
    ? modView.list.entries.map((e) => ({
        id: e.id,
        maps: e.maps === "all" ? modView.list.maps.map((m) => m.map) : [...e.maps],
      }))
    : null;
  $("mods-editor").hidden = $("mods-stop").hidden = $("mods-preview").hidden = !on;
  $("mods-rows").hidden = $("mods-maps").hidden = $("mods-edit").hidden = on;
  $("mods-error").textContent = "";
  if (on) drawDraft();
}
function drawDraft() {
  const all = modView.list.maps.map((m) => m.map);
  $("mods-draft").replaceChildren(
    ...draft.map((entry, index) => {
      const move = (step) => {
          draft.splice(index + step, 0, ...draft.splice(index, 1));
          drawDraft();
        },
        up = action("↑", () => move(-1)),
        down = action("↓", () => move(1)),
        row = line(
          modName(entry.id),
          entry.id,
          up,
          down,
          action("Remove", () => {
            draft.splice(index, 1);
            drawDraft();
          }),
        ),
        choices = node("div", undefined, "mapchoice");
      up.setAttribute("aria-label", "Move " + modName(entry.id) + " up");
      down.setAttribute("aria-label", "Move " + modName(entry.id) + " down");
      up.disabled = index === 0;
      down.disabled = index === draft.length - 1;
      for (const map of all) {
        const label = node("label", undefined, "check"),
          box = node("input");
        box.type = "checkbox";
        box.checked = entry.maps.includes(map);
        box.onchange = () => {
          entry.maps = all.filter((m) => (m === map ? box.checked : entry.maps.includes(m)));
        };
        label.append(box, node("span", title(map)));
        choices.append(label);
      }
      row.firstChild.append(choices);
      return row;
    }),
  );
  if (!draft.length) $("mods-draft").append(node("p", "No mods.", "muted"));
}
async function previewMods(route, payload) {
  $("mods-error").textContent = "";
  $("mods-preview").disabled = true;
  try {
    modPlan = await post(route, payload);
    Object.assign(modNames, modPlan.names);
    const changes = modPlan.maps.filter((m) => m.error || m.before.join() !== m.after.join()),
      removed = changes.some((m) => !m.error && m.removed.length);
    $("modplan-rows").replaceChildren(
      ...changes.map((m) =>
        line(title(m.map), [
          m.error ? "Not possible: " + m.error : null,
          m.added.length ? "Add: " + m.added.map(modName).join(", ") : null,
          m.removed.length ? "Remove: " + m.removed.map(modName).join(", ") : null,
          m.order ? "Change the order" : null,
        ]),
      ),
    );
    if (!changes.length) $("modplan-rows").append(node("p", "The maps already have this list.", "muted"));
    $("modplan-warning").hidden = !removed;
    $("modplan-warning").textContent =
      "Buildings, items and dinos of a removed mod disappear from the world, also when you add the mod again later. " +
      (modPlan.backup ? "A backup of those maps is made first." : "Backups are off, so make one yourself first.");
    $("modplan-save").textContent = removed && modPlan.backup ? "Back up and save" : "Save";
    $("modplan-save").disabled = changes.length > 0 && changes.every((m) => m.error);
    $("modplan").showModal();
  } catch (e) {
    $("mods-error").textContent = e.message;
  }
  $("mods-preview").disabled = false;
}
$("mods-edit").onclick = () => editMods(true);
$("mods-stop").onclick = () => editMods(false);
$("mods-add").onclick = async () => {
  $("mods-error").textContent = "";
  $("mods-add").disabled = true;
  try {
    const found = await post("/api/mods/find", { text: $("mods-new").value });
    if (draft.some((e) => e.id === found.id)) throw Error("This mod is already in the list");
    modNames[found.id] = found.title;
    draft.push({ id: found.id, maps: modView.list.maps.map((m) => m.map) });
    $("mods-new").value = "";
    drawDraft();
  } catch (e) {
    $("mods-error").textContent = e.message;
  }
  $("mods-add").disabled = false;
};
$("mods-preview").onclick = () => {
  const all = modView.list.maps.length;
  previewMods("/api/mods/preview", {
    list: draft.filter((e) => e.maps.length).map((e) => ({ id: e.id, maps: e.maps.length === all ? "all" : e.maps })),
  });
};
$("modplan-cancel").onclick = () => $("modplan").close();
$("modplan-save").onclick = async () => {
  $("modplan-save").disabled = true;
  try {
    await post("/api/mods/save", { token: modPlan.token });
    state.busy = true;
    $("modplan").close();
    editMods(false);
    waitMods();
  } catch (e) {
    $("modplan").close();
    $("mods-error").textContent = e.message;
  }
};
function waitMods() {
  $("mods-edit").disabled = true;
  $("mods-messages").replaceChildren(node("p", "Saving the mod list…", "muted"));
  setTimeout(() => (state && state.busy ? waitMods() : loadMods()), 3000);
}
function drawModMaps(list) {
  $("mods-edit").hidden = !list;
  $("mods-edit").disabled = false;
  $("mods-maps").replaceChildren();
  if (!list) return;
  for (const m of list.maps) {
    const text = [
      m.differs ? "Does not have your saved list" : null,
      m.restart ? "Changed " + moment(m.changed) + "; restart to use the new list" : null,
    ].filter(Boolean);
    if (!text.length && !(m.undo && m.changed)) continue;
    const buttons = [];
    if (m.differs)
      buttons.push(action("Use saved list…", () => previewMods("/api/mods/preview", { list: list.entries })));
    if (m.undo) buttons.push(action("Undo last change…", () => previewMods("/api/mods/undo", { map: m.map })));
    $("mods-maps").append(line(title(m.map), text.length ? text : "Last changed " + moment(m.changed), ...buttons));
  }
}
function drawGame(game) {
  $("game-box").hidden = !game;
  if (!game) return;
  $("game-watch").checked = game.watch;
  $("game-newest").textContent =
    (game.newest ? "Newest version: " + new Date(game.newest).toLocaleDateString() + "." : "") +
    (game.error ? " " + game.error + "." : "") +
    (game.differs ? " The maps do not have the same version." : "");
  $("game-rows").replaceChildren(
    ...game.rows.map((g) => {
      const item = line(title(g.map), [
          g.state === "current"
            ? "Newest version"
            : g.state === "old"
              ? null
              : "Version unknown" + (g.note ? ": " + g.note : ""),
          g.updated ? "Last updated " + new Date(g.updated).toLocaleDateString() : null,
        ]),
        old =
          g.auto === false
            ? "Old version. This map does not update at a start: set AUTO_UPDATE to 1 under Startup"
            : g.stuck
              ? "Still the old version after the last start; look at the console of the map"
              : g.running
                ? "Old version; restart to update"
                : "Old version; updates at the next start";
      if (g.state === "old") item.firstChild.append(node("small", old, "warning"));
      return item;
    }),
  );
}
async function loadMods(refresh) {
  const box = $("mods-messages");
  box.replaceChildren(node("p", "Reading…", "muted"));
  $("mods-refresh").disabled = true;
  try {
    const r = await fetch("/api/mods" + (refresh ? "?refresh=1" : ""), {
      cache: "no-store",
      credentials: "same-origin",
      signal: AbortSignal.timeout(60000),
    });
    if (!r.ok) throw Error();
    const view = await r.json();
    modView = view;
    box.replaceChildren();
    if (!draft) drawModMaps(view.list);
    if (view.error) box.append(node("p", view.error, "warning"));
    if (view.order_differs)
      box.append(
        node(
          "p",
          "All maps have the same mods, but not in the same order. The order decides which mod wins.",
          "warning",
        ),
      );
    if (view.hidden.length)
      box.append(
        node(
          "p",
          "Unknown for " +
            view.hidden.map(title).join(", ") +
            ". The mods are in a Startup variable. Give the API account the permission Startup > Read on these maps.",
          "warning",
        ),
      );
    if (view.unread.length)
      box.append(
        node(
          "p",
          "Unknown for " +
            view.unread.map(title).join(", ") +
            ". Turn on reading with map edit NAME game_settings=read.",
          "muted",
        ),
      );
    $("mods-watch").checked = view.watch;
    drawGame(view.game);
    $("mods-rows").replaceChildren(
      ...view.rows.map((m) => {
        const item = line(m.title || "Mod " + m.id, [
          m.missing.length ? "On " + m.maps.map(title).join(", ") : "On all maps",
          m.updated
            ? "Updated " + new Date(m.updated).toLocaleDateString()
            : m.gone
              ? "Not found on Steam: removed or private"
              : null,
          m.id,
        ]);
        const text = item.firstChild;
        if (m.missing.length) text.append(node("small", "Not on " + m.missing.map(title).join(", "), "warning"));
        if (m.absent.length)
          text.append(node("small", "Not installed yet on " + m.absent.map(title).join(", "), "warning"));
        if (m.outdated.length)
          text.append(
            node("small", "Old version on " + m.outdated.map(title).join(", ") + "; restart to update", "warning"),
          );
        return item;
      }),
    );
    if (!view.rows.length && !view.error && !view.hidden.length && !view.unread.length)
      $("mods-rows").append(node("p", "No mods found.", "muted"));
  } catch {
    box.replaceChildren(node("p", "Could not read the mods. Try again.", "warning"));
  }
  $("mods-refresh").disabled = false;
}
$("mods-refresh").onclick = () => loadMods(true);
for (const [id, what] of [
  ["mods-watch", "mod_check"],
  ["game-watch", "game_check"],
])
  $(id).onchange = async () => {
    try {
      await post("/api/mods/watch", { what, on: $(id).checked });
    } catch (e) {
      $(id).checked = !$(id).checked;
      alert(e.message);
    }
  };
const weekdays = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const verbs = {
  update: "Restart to update",
  start: "Start",
  stop: "Stop",
  restart: "Restart",
  save: "Save",
  backup: "Back up",
};
const zoneHere = Intl.DateTimeFormat().resolvedOptions().timeZone;
const mapsText = (target) => (target === "all" ? "all maps" : title(target));
let schedules = null,
  planned = null,
  schedulesTimer;
function daysText(days) {
  if (days.length === 7) return "Every day";
  if (days.join() === "1,2,3,4,5") return "Weekdays";
  if (days.join() === "6,7") return "Weekends";
  return days.map((d) => weekdays[d - 1]).join(", ");
}
async function loadSchedules() {
  clearTimeout(schedulesTimer);
  if ($("schedules-panel").hidden) return;
  try {
    const r = await fetch("/api/schedules", {
      cache: "no-store",
      credentials: "same-origin",
      signal: AbortSignal.timeout(8000),
    });
    if (!r.ok) throw Error();
    schedules = await r.json();
    drawSchedules();
  } catch {
    $("schedules-message").textContent = "Could not read the schedules. Trying again…";
  }
  schedulesTimer = setTimeout(loadSchedules, 10000);
}
async function changeSchedule(what, data) {
  $("schedules-message").textContent = "";
  try {
    await post("/api/schedules/" + what, data);
  } catch (e) {
    $("schedules-message").textContent = e.message;
  }
  loadSchedules();
}
function drawSchedules() {
  const s = schedules;
  $("schedules-message").textContent = s.failed ? "Schedules stopped after an error; see the console." : "";
  $("schedules-on").checked = s.enabled;
  $("schedules-on").disabled = !s.rows.length;
  $("schedules-waiting").replaceChildren(
    ...s.waiting.map((w) => {
      const box = node("div", undefined, "countdown"),
        skip = action("Skip this time", () => changeSchedule("skip", { name: w.name }));
      box.append(
        node(
          "span",
          verbs[w.action] +
            " of " +
            w.maps.map(title).join(", ") +
            (w.countdown
              ? " is counting down"
              : " waits until nobody is online, until " +
                time(w.until) +
                (w.online === "continue" ? ", and then goes on" : ", and is then skipped")),
        ),
        skip,
      );
      return box;
    }),
  );
  if (document.activeElement !== $("mode-name") && document.activeElement !== $("mode-days")) {
    $("mode-name").value = s.mode.name;
    $("mode-days").disabled = s.mode.name === "normal";
  }
  $("mode-now").textContent =
    s.mode.name === "normal"
      ? "All schedules run. A mode only holds back scheduled actions; it never starts or stops a map by itself."
      : "Active" +
        (s.mode.until ? " until " + moment(s.mode.until) : " until you change it") +
        "." +
        (s.mode.name === "keep-on" ? "" : " Crashed maps are not started automatically either.");
  $("schedules-rows").replaceChildren(
    ...s.rows.map((row) =>
      line(
        verbs[row.action] + " " + mapsText(row.target),
        [
          daysText(row.days) + " at " + row.time + (row.timezone === zoneHere ? "" : " · " + row.timezone),
          !row.enabled
            ? "Off"
            : row.next
              ? "Next: " + moment(row.next)
              : s.enabled && !s.failed
                ? "Held back by the mode"
                : "Schedules are off",
          row.online
            ? "Players online: waits up to " +
              hours(s.patience) +
              (row.online === "continue" ? ", then goes on" : ", then skips")
            : null,
          row.last ? "Last: " + moment(row.last.at) + " · " + row.last.result + lastReason(row.last) : null,
        ],
        action("Edit", () => openPlan(row)),
        action(row.enabled ? "Turn off" : "Turn on", () =>
          changeSchedule("toggle", { name: row.name, on: !row.enabled }),
        ),
        action("Remove", () => {
          if (confirm("Remove: " + verbs[row.action] + " " + mapsText(row.target) + " at " + row.time + "?"))
            changeSchedule("remove", { name: row.name });
        }),
      ),
    ),
  );
  if (!s.rows.length)
    $("schedules-rows").append(
      node("p", "Nothing planned. Opening hours start and stop a map at fixed times.", "muted"),
    );
  drawSleep(s.sleep);
  $("schedules-note").textContent = s.players
    ? "Before a scheduled stop or restart, players are warned in the game and every map is saved. Without a good save, nothing is stopped. A missed moment is not repeated."
    : "Scheduled stops and restarts need the player check. Set players.enabled to true in config/controller.json.";
}
const lastReason = (last) => (last.status === "skipped" || last.status === "failed" ? " (" + last.reason + ")" : "");
const sleepTime = (minutes) =>
  minutes % 60 ? minutes + " minutes" : minutes / 60 + (minutes === 60 ? " hour" : " hours");
function drawSleep(rows) {
  if ($("sleep-rows").contains(document.activeElement)) return;
  $("sleep-rows").replaceChildren(
    ...rows.map((row) => {
      const select = node("select"),
        choices = [15, 30, 60, 120, 240, 480];
      if (row.minutes && !choices.includes(row.minutes)) choices.push(row.minutes);
      select.setAttribute("aria-label", "Sleep " + title(row.map));
      for (const minutes of [null, ...choices.sort((a, b) => a - b)]) {
        const option = node("option", minutes ? "After " + sleepTime(minutes) : "Never");
        option.value = minutes ?? "";
        select.append(option);
      }
      select.value = row.minutes ?? "";
      select.onchange = () => {
        const minutes = select.value ? Number(select.value) : null;
        select.blur();
        changeSchedule("sleep", { map: row.map, minutes });
      };
      return line(title(row.map), row.asleep ? "Asleep now" : null, select);
    }),
  );
}
function openPlan(row, hours) {
  planned = { name: row ? row.name : null, hours: !!hours, zone: row ? row.timezone : zoneHere };
  $("plan-title").textContent = hours ? "Opening hours" : row ? "Edit schedule" : "New schedule";
  $("plan-action-box").hidden = $("plan-close-box").hidden = true;
  if (hours) $("plan-close-box").hidden = false;
  else $("plan-action-box").hidden = false;
  $("plan-time-label").textContent = hours ? "Opens" : "Time";
  $("plan-action").value = row ? row.action : "restart";
  $("plan-online").value = (row && row.online) || (hours ? "skip" : "continue");
  $("plan-online-label").textContent = (hours ? "At closing time, when" : "When") + " players are still online";
  planOnline();
  $("plan-target").replaceChildren(
    ...schedules.targets
      .filter((t) => !hours || t !== "all" || schedules.targets.length > 2)
      .map((t) => {
        const option = node("option", t === "all" ? "All maps" : title(t));
        option.value = t;
        return option;
      }),
  );
  if (row) $("plan-target").value = row.target;
  else if (hours && schedules.targets.length > 1) $("plan-target").value = schedules.targets[1];
  $("plan-time").value = row ? row.time : hours ? "16:00" : "05:00";
  $("plan-close").value = "23:30";
  const legend = $("plan-days").firstElementChild;
  $("plan-days").replaceChildren(
    legend,
    ...weekdays.map((name, index) => {
      const label = node("label", undefined, "check"),
        box = node("input");
      box.type = "checkbox";
      box.value = index + 1;
      box.checked = row ? row.days.includes(index + 1) : true;
      label.append(box, node("span", name));
      return label;
    }),
  );
  $("plan-zone").textContent =
    "Time zone: " + planned.zone + (hours ? ". A closing time before the opening time falls on the next day." : "");
  $("plan-error").textContent = "";
  $("plan").showModal();
}
const disruptive = () => planned.hours || ["stop", "restart", "update"].includes($("plan-action").value);
const planOnline = () => ($("plan-online-box").hidden = !disruptive());
$("plan-action").onchange = () => {
  $("plan-online").value = $("plan-action").value === "stop" ? "skip" : "continue";
  planOnline();
};
$("hours-new").onclick = () => schedules && openPlan(null, true);
$("schedule-new").onclick = () => schedules && openPlan(null, false);
$("plan-cancel").onclick = () => $("plan").close();
$("plan-save").onclick = async () => {
  const days = [...$("plan-days").querySelectorAll("input:checked")].map((box) => Number(box.value)),
    shared = {
      target: $("plan-target").value,
      days,
      timezone: planned.zone,
      online: disruptive() ? $("plan-online").value : null,
    };
  if (!days.length || !$("plan-time").value || (planned.hours && !$("plan-close").value)) {
    $("plan-error").textContent = "Choose a time and at least one day.";
    return;
  }
  $("plan-save").disabled = true;
  try {
    if (planned.hours)
      await post("/api/schedules/hours", { ...shared, opens: $("plan-time").value, closes: $("plan-close").value });
    else
      await post("/api/schedules/save", {
        ...shared,
        name: planned.name,
        action: $("plan-action").value,
        time: $("plan-time").value,
      });
    $("plan").close();
    loadSchedules();
  } catch (e) {
    $("plan-error").textContent = e.message;
  }
  $("plan-save").disabled = false;
};
$("schedules-on").onchange = () => changeSchedule("switch", { on: $("schedules-on").checked });
$("mode-name").onchange = () => ($("mode-days").disabled = $("mode-name").value === "normal");
$("mode-save").onclick = () => {
  const name = $("mode-name").value,
    days = $("mode-days").value;
  $("mode-save").focus();
  changeSchedule("mode", { name, days: name !== "normal" && days ? Number(days) : null });
};
let playerNames = {};
function drawPlayers(view) {
  playerNames = Object.fromEntries(view.players.map((p) => [p.id, p.name]));
  drawSeen(view.activity);
  $("player-rows").replaceChildren(
    ...view.players.map((p) =>
      line(
        p.name || "No name",
        [p.id, p.note],
        action("Edit", () => openPlayer(p, true)),
        action("Remove", () => {
          if (confirm("Remove " + (p.name || p.id) + "? Running maps follow at their next start."))
            changePlayers("remove", { id: p.id });
        }),
      ),
    ),
  );
  if (!view.players.length) $("player-rows").append(node("p", "The list is empty. Add yourself first.", "muted"));
  $("player-maps").replaceChildren(
    ...view.maps.map((m) => {
      const buttons = [],
        details = [m.error ?? listStates[m.state]];
      if (m.state === "conflict") {
        if (m.extra.length) details.push("Only on this map: " + m.extra.join(", "));
        if (m.missing) details.push("Missing on this map: " + m.missing);
        buttons.push(
          action("Add to list", () => changePlayers("resolve", { map: m.map, mode: "add" })),
          action("Overwrite file", () => {
            if (confirm("Replace the file on " + title(m.map) + " with this list?"))
              changePlayers("resolve", { map: m.map, mode: "overwrite" });
          }),
        );
      }
      details.push("Only listed players: " + (exclusiveStates[m.exclusive] ?? "unknown"));
      if (!m.writable)
        details.push("Changing files is off for this map. Use map edit " + m.map + " game_settings=write.");
      if (m.sync) buttons.push(action("Stop sync", () => changePlayers("sync", { map: m.map, on: false })));
      else if (m.writable) buttons.push(action("Keep in sync", () => changePlayers("sync", { map: m.map, on: true })));
      if (m.writable && (m.exclusive === "on" || (m.exclusive === "off" && m.sync)))
        buttons.push(
          action(m.exclusive === "on" ? "Allow everyone…" : "Only listed players…", async () => {
            await loadSettings();
            const row = settings && settings.rows.find((r) => r.editable && r.name === "UseExclusiveList");
            if (row) openEdit(row, [m.map], m.exclusive === "on" ? "False" : "True");
          }),
        );
      return line(title(m.map), details, ...buttons);
    }),
  );
}
function openPlayer(p, known) {
  $("player-title").textContent = known ? "Edit player" : "Add player";
  $("player-id").value = p.id ?? "";
  $("player-id").readOnly = !!p.id;
  $("player-name").value = p.name ?? "";
  $("player-note").value = p.note ?? "";
  $("player-error").textContent = "";
  $("player").showModal();
  $(p.id ? "player-name" : "player-id").focus();
}
$("player-new").onclick = () => openPlayer({}, false);
$("player-cancel").onclick = () => $("player").close();
$("player-save").onclick = async () => {
  $("player-save").disabled = true;
  try {
    await post("/api/players/save", {
      id: $("player-id").value.trim(),
      name: $("player-name").value,
      note: $("player-note").value,
    });
    $("player").close();
    $("online-rows").replaceChildren();
    loadPlayers();
    setTimeout(loadPlayers, 1500);
  } catch (e) {
    $("player-error").textContent = e.message;
  }
  $("player-save").disabled = false;
};
$("players-refresh").onclick = () => loadPlayers(true);
$("players-online").onclick = async () => {
  const box = $("online-rows");
  $("players-online").disabled = true;
  box.replaceChildren(node("p", "Asking the maps…", "muted"));
  try {
    const answer = await post("/api/players/online", {});
    box.replaceChildren(
      ...answer.online.map((p) =>
        line(
          p.name,
          [p.id, "Online on " + title(p.map), p.known ? "Already in the list" : null],
          ...(p.known ? [] : [action("Add", () => openPlayer({ id: p.id, name: p.name }, false))]),
        ),
      ),
    );
    if (!answer.online.length) box.append(node("p", "Nobody found online.", "muted"));
    if (answer.unread.length)
      box.append(node("p", "No complete answer from " + answer.unread.map(title).join(", "), "warning"));
  } catch (e) {
    box.replaceChildren(node("p", e.message, "warning"));
  }
  $("players-online").disabled = false;
};
let profilePlan = null,
  profileRequest = null,
  choices = [];
function profileView(name, heading) {
  for (const view of ["list", "save", "apply"]) $("profiles-" + view).hidden = view !== name;
  $("profiles-title").textContent = heading;
}
function clearProfilePlan() {
  profilePlan = null;
  $("profile-apply").disabled = true;
  $("profile-preview").replaceChildren();
}
async function listProfiles() {
  profileView("list", "Profiles");
  const box = $("profiles-rows");
  box.replaceChildren(node("p", "Reading…", "muted"));
  $("profiles-new").disabled = !settings || !settings.maps.length;
  let answer;
  try {
    const r = await fetch("/api/profiles", { cache: "no-store", credentials: "same-origin" });
    if (!r.ok) throw Error();
    answer = await r.json();
  } catch {
    box.replaceChildren(node("p", "Could not read the profiles. Try again.", "warning"));
    return;
  }
  box.replaceChildren();
  if (answer.error) box.append(node("p", answer.error, "warning"));
  else if (!answer.profiles.length) box.append(node("p", "No profiles yet.", "muted"));
  for (const profile of answer.profiles) {
    const item = node("div", undefined, "profile"),
      more = node("details"),
      buttons = node("div", undefined, "actions start"),
      apply = node("button", "Apply…"),
      remove = node("button", "Delete"),
      states = Object.entries(profile.differs).map(
        ([map, count]) => title(map) + ": " + (count ? count + (count === 1 ? " differs" : " differ") : "same"),
      );
    more.append(
      node("summary", profile.settings.length + (profile.settings.length === 1 ? " setting" : " settings")),
      ...profile.settings.map((s) => node("div", s.label + ": " + (s.value ?? "ARK's default"), "muted")),
    );
    apply.disabled = !settings || !settings.writable.length;
    apply.onclick = () => openApply(profile.name);
    remove.onclick = async () => {
      if (!confirm("Delete profile " + profile.name + "? No map changes.")) return;
      try {
        await post("/api/profiles/delete", { name: profile.name });
      } catch (e) {
        alert(e.message);
      }
      listProfiles();
    };
    buttons.append(apply, remove);
    item.append(node("h3", profile.name), node("p", states.join(" · "), "muted"), more, buttons);
    box.append(item);
  }
}
async function loadChoices() {
  const box = $("profile-choices");
  choices = [];
  $("profile-store").disabled = true;
  $("profile-message").textContent = "";
  box.replaceChildren(node("p", "Reading…", "muted"));
  try {
    choices = (await post("/api/profiles/choices", { map: $("profile-map").value })).settings;
    box.replaceChildren();
    if (!choices.length) box.append(node("p", "Nothing on this map can go into a profile.", "muted"));
    let group = null;
    for (const item of choices) {
      if (item.category !== group) box.append(node("h3", (group = item.category)));
      const line = node("label", undefined, "check"),
        input = node("input");
      input.type = "checkbox";
      input.checked = true;
      input.value = item.ref;
      line.append(
        input,
        node(
          "span",
          item.label + ": " + (item.value ?? "ARK's default" + (item.default ? " (" + item.default + ")" : "")),
        ),
      );
      box.append(line);
    }
    $("profile-store").disabled = !choices.length;
  } catch (e) {
    box.replaceChildren(node("p", e.message, "warning"));
  }
}
const choose = (on) => {
  for (const input of document.querySelectorAll("#profile-choices input")) input.checked = on;
};
$("profile-all").onclick = () => choose(true);
$("profile-none").onclick = () => choose(false);
$("profile-map").onchange = loadChoices;
$("profile-name").addEventListener("input", () => ($("profile-message").textContent = ""));
$("profiles-new").onclick = () => {
  profileView("save", "New profile");
  $("profile-map").replaceChildren(
    ...settings.maps.map((map) => {
      const option = node("option", title(map));
      option.value = map;
      return option;
    }),
  );
  $("profile-name").value = "";
  loadChoices();
};
$("profile-store").onclick = async () => {
  const message = $("profile-message"),
    name = $("profile-name").value.trim(),
    chosen = [...document.querySelectorAll("#profile-choices input:checked")].map((x) => x.value);
  message.textContent = !name ? "Type a name." : !chosen.length ? "Choose at least one setting." : "";
  if (message.textContent) return;
  $("profile-store").disabled = true;
  try {
    const known = (await (await fetch("/api/profiles", { cache: "no-store", credentials: "same-origin" })).json())
      .profiles;
    if (
      !known.some((p) => p.name.toLowerCase() === name.toLowerCase()) ||
      confirm("Profile " + name + " exists. Replace it? No map changes.")
    ) {
      await post("/api/profiles/save", { name, map: $("profile-map").value, settings: chosen });
      listProfiles();
    }
  } catch (e) {
    message.textContent = e.message;
  }
  $("profile-store").disabled = false;
};
function openApply(name) {
  profileView("apply", "Apply " + name);
  clearProfilePlan();
  const box = $("profile-maps");
  box.hidden = $("profile-check").hidden = false;
  box.replaceChildren(node("legend", "Maps"));
  for (const map of settings.writable) {
    const line = node("label", undefined, "check"),
      input = node("input");
    input.type = "checkbox";
    input.value = map;
    line.append(input, node("span", title(map)));
    box.append(line);
  }
  profileRequest = () => [
    "/api/profiles/preview",
    { name, maps: [...document.querySelectorAll("#profile-maps input:checked")].map((x) => x.value) },
  ];
}
function openUndo(group) {
  profileView("apply", "Undo " + group.length + " settings on " + title(group[0].map));
  $("profile-maps").hidden = $("profile-check").hidden = true;
  profileRequest = () => ["/api/settings/undo", { ids: group.map((c) => c.id) }];
  $("profiles").showModal();
  previewProfile();
}
async function previewProfile() {
  clearProfilePlan();
  const box = $("profile-preview"),
    request = profileRequest,
    [route, payload] = request();
  if (payload.maps && !payload.maps.length) {
    box.append(node("p", "Choose at least one map.", "warning"));
    return;
  }
  $("profile-check").disabled = true;
  box.append(node("p", "Reading the files…", "muted"));
  try {
    const result = await post(route, payload);
    if (request !== profileRequest) return;
    box.replaceChildren();
    for (const row of result.maps) {
      const item = node("div", undefined, "planned");
      item.append(node("strong", title(row.map)));
      if (row.error) item.append(node("p", "Not changed: " + row.error, "warning"));
      else if (!row.changes.length) item.append(node("p", "Nothing to change", "muted"));
      else {
        const more = node("details");
        more.open = row.changes.length <= 6;
        more.append(node("summary", row.changes.length + (row.changes.length === 1 ? " change" : " changes")));
        for (const c of row.changes) {
          more.append(node("code", "− " + (c.before ?? "(not in the file)")));
          more.append(node("code", "+ " + (c.after ?? "(line removed, ARK's default)")));
        }
        item.append(
          more,
          node(
            "small",
            row.when === "now"
              ? "The map is offline: the file is changed right away."
              : "The map is online: changed at the next start or restart by the controller.",
          ),
        );
      }
      for (const s of row.skipped) item.append(node("p", s.name + " is skipped: " + s.reason, "warning"));
      box.append(item);
    }
    profilePlan = result.token;
    $("profile-apply").disabled = !profilePlan;
  } catch (e) {
    box.replaceChildren(node("p", e.message, "warning"));
  } finally {
    $("profile-check").disabled = false;
  }
}
$("profile-check").onclick = previewProfile;
$("profile-maps").addEventListener("input", clearProfilePlan);
$("profile-apply").onclick = async () => {
  if (!profilePlan) return;
  const token = profilePlan;
  $("profile-apply").disabled = true;
  try {
    await post("/api/settings/save", { token });
    $("profiles").close();
    setTimeout(loadSettings, 1500);
  } catch (e) {
    clearProfilePlan();
    $("profile-preview").replaceChildren(node("p", e.message, "warning"));
  }
};
$("profiles-open").onclick = () => {
  $("profiles").showModal();
  listProfiles();
};
$("profiles").addEventListener("close", () => {
  profileRequest = null;
  clearProfilePlan();
});
for (const b of document.querySelectorAll(".profiles-close")) b.onclick = () => $("profiles").close();
for (const b of document.querySelectorAll(".profiles-back"))
  b.onclick = () => ($("profiles-apply").hidden || !$("profile-maps").hidden ? listProfiles() : $("profiles").close());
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
  for (const name of [
    "dashboard",
    "schedules-panel",
    "mods-panel",
    "backups-panel",
    "players-panel",
    "settings-panel",
    "history-panel",
    "discord-panel",
    "status-panel",
  ])
    $(name).hidden = name !== page;
  $("pages").hidden = page !== "dashboard";
  clearTimeout(statusTimer);
  if (page === "status-panel") {
    loadStatus();
    loadUsers();
  }
  if (page === "settings-panel") loadSettings();
  if (page === "backups-panel") loadBackups();
  if (page === "mods-panel") {
    if (draft) editMods(false);
    loadMods();
  }
  clearTimeout(discordTimer);
  if (page === "discord-panel") loadDiscord();
  if (page === "schedules-panel") loadSchedules();
  if (page === "players-panel") {
    $("online-rows").replaceChildren();
    $("survivor-rows").replaceChildren();
    loadPlayers();
  }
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
