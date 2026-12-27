"use strict";
const $ = (selector) => document.querySelector(selector);
const icon = (name) =>
  `<svg class="icon" aria-hidden="true"><use href="#i-${name}"/></svg>`;
// Embedded previews and private windows may deny even reading window.sessionStorage.
// In that case retain the session in this document only, never in a URL or cookie.
function storage(name) {
  const memory = new Map();
  let browser;
  try {
    browser = window[name];
  } catch {
    /* Storage is disabled. */
  }
  return {
    getItem(key) {
      if (memory.has(key)) return memory.get(key);
      try {
        return browser?.getItem(key);
      } catch {
        return null;
      }
    },
    setItem(key, value) {
      memory.set(key, value);
      try {
        browser?.setItem(key, value);
      } catch {
        /* Memory only. */
      }
    },
    removeItem(key) {
      memory.set(key, null);
      try {
        browser?.removeItem(key);
      } catch {
        /* Memory only. */
      }
    },
  };
}
const settings = storage("localStorage"),
  session = storage("sessionStorage");
const preview = document.body.hasAttribute("data-demo");
const TOKEN_KEY = "astra_admin_token";
let active = "overview",
  request,
  timer;
function theme(mode) {
  document.documentElement.dataset.theme = mode;
  $("#theme").textContent = mode === "dark" ? "☼" : "◐";
  $("#login-theme").textContent = $("#theme").textContent;
  settings.setItem("astra_admin_theme", mode);
}
theme(settings.getItem("astra_admin_theme") === "dark" ? "dark" : "light");
$("#theme").onclick = () =>
  theme(document.documentElement.dataset.theme === "light" ? "dark" : "light");
function closeMenus() {
  $("#account-panel").hidden = true;
  $("#pages").classList.remove("open");
  $("#account").setAttribute("aria-expanded", "false");
  $("#menu").setAttribute("aria-expanded", "false");
}
$("#menu").onclick = () => {
  const open = $("#pages").classList.contains("open");
  closeMenus();
  if (!open) {
    $("#pages").classList.add("open");
    $("#menu").setAttribute("aria-expanded", "true");
    $("nav [aria-current]").focus();
  }
};
$("#account").onclick = () => {
  const closed = $("#account-panel").hidden;
  closeMenus();
  if (closed) {
    $("#account-panel").hidden = false;
    $("#account").setAttribute("aria-expanded", "true");
    $("#preferences").focus();
  }
};
document.addEventListener("click", (e) => {
  if (!e.target.closest("#account,#menu")) closeMenus();
});
const popup = $("#popup");
popup.addEventListener("close", () => {
  if (!popup.open) popup.replaceChildren();
});
function openPanel(title, body) {
  popup.classList.remove("bulk-update-popup");
  popup.innerHTML = `<div class="line"><h2 id="popup-title">${title}</h2><button class="bare" aria-label="Close">${icon("x")}</button></div>${body}`;
  popup.querySelector(".bare").onclick = () => popup.close();
  popup.showModal();
}
popup.onclick = (e) => {
  if (e.target === popup && !popup.matches(":hover")) popup.close();
};
const accents = ["Terracotta", "Forest", "Cobalt", "Ochre"];
function accent(name) {
  document.documentElement.dataset.accent = name.toLowerCase();
  $("#accentBtn").textContent =
    "Accent: " + (name === "Terracotta" ? "clay" : name.toLowerCase());
  $("#login-accent").textContent = $("#accentBtn").textContent;
  settings.setItem("astra_admin_accent", name);
}
accent(
  accents.find((a) => a === settings.getItem("astra_admin_accent")) ||
    accents[0],
);
$("#accentBtn").onclick = () => {
  const current = accents.findIndex(
    (a) => a.toLowerCase() === document.documentElement.dataset.accent,
  );
  accent(accents[(current + 1) % accents.length]);
};
$("#login-theme").onclick = $("#theme").onclick;
$("#login-accent").onclick = $("#accentBtn").onclick;
$("#preferences").onclick = () => {
  openPanel(
    "Preferences",
    `<p>These preferences apply to this browser.</p><label>Theme<select id="mode"><option value="light">Light</option><option value="dark">Dark</option></select></label><div class="segmented" role="group" aria-label="Accent color">${accents.map((a) => `<button data-choice="${a}"><i class="swatch" data-accent="${a.toLowerCase()}"></i>${a}</button>`).join("")}</div>`,
  );
  $("#mode").value = document.documentElement.dataset.theme;
  $("#mode").onchange = (e) => theme(e.target.value);
  const choices = popup.querySelectorAll("[data-choice]");
  const selected = () =>
    choices.forEach((b) =>
      b.setAttribute(
        "aria-pressed",
        b.dataset.choice.toLowerCase() ===
          document.documentElement.dataset.accent,
      ),
    );
  choices.forEach(
    (b) =>
      (b.onclick = () => {
        accent(b.dataset.choice);
        selected();
      }),
  );
  selected();
};
$("#find").onclick = () => {
  const commands = [...document.querySelectorAll("[data-tab][data-title]")].map(
    (b) => [b.dataset.title, () => b.click(), "Page"],
  );
  for (const [label, id] of [
    ["System health", "status"],
    ["Notifications", "alerts"],
    ["Preferences", "preferences"],
    ["Refresh data", "refresh"],
    ["Export data", "export"],
    ["Toggle dark mode", "theme"],
  ])
    commands.push([label, () => $("#" + id).click(), "Action"]);
  openPanel(
    "Search console",
    `<input type="search" aria-label="Search console" id="lookup" placeholder="Find a page or action…"><div class="commands"></div>`,
  );
  const lookup = $("#lookup"),
    results = $(".commands");
  lookup.oninput = () => {
    const matches = commands.filter(([name]) =>
      name.toLowerCase().includes(lookup.value.trim().toLowerCase()),
    );
    results.innerHTML =
      matches
        .map(
          ([label, , kind]) =>
            `<button>${esc(label)}<span>${kind}</span></button>`,
        )
        .join("") || "<p>No matches. Try “sensor” or “export”.</p>";
    results.querySelectorAll("button").forEach(
      (b, i) =>
        (b.onclick = () => {
          popup.close();
          matches[i][1]();
        }),
    );
  };
  lookup.oninput();
  lookup.focus();
  lookup.onkeydown = (e) => {
    if (e.key === "Enter") results.querySelector("button")?.click();
    if (e.key === "ArrowDown") results.querySelector("button")?.focus();
  };
};

document.addEventListener("keydown", (e) => {
  if ($("dialog[open]") || $("#app").hidden) return;
  if (e.key === "Escape") {
    if (!$("#account-panel").hidden) $("#account").focus();
    if ($("#pages").classList.contains("open")) $("#menu").focus();
    closeMenus();
  }
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
    e.preventDefault();
    $("#find").click();
  }
});
function download(name, rows, fields) {
  const cell = (value) => {
    const text = String(value ?? "");
    const safe =
      typeof value === "string" && /^\s*[+@=\-]/.test(text) ? "'" + text : text;
    return '"' + safe.replaceAll('"', '""') + '"';
  };
  const csv = [fields, ...rows.map((row) => fields.map((key) => row[key]))]
    .map((row) => row.map(cell).join(","))
    .join("\r\n");
  const url = URL.createObjectURL(
    new Blob(["\uFEFF", csv], { type: "text/csv;charset=utf-8;" }),
  );
  const a = document.createElement("a");
  a.href = url;
  a.download = `astra-${document.body.hasAttribute("data-demo") ? "demo-" : ""}${name}-${new Date().toISOString().slice(0, 10)}.csv`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
const readingKeys = [
  "timestamp",
  "moisture_pct",
  "soil_temp_c",
  "air_temp_c",
  "humidity_pct",
  "ec_uscm",
];
const exportsByName = {
  devices: [
    "Device fleet",
    "fleet",
    {},
    ["id", "farm", "model", "firmware", "mode", "seen", "revoked"],
    "All registered devices, including de-enrollments.",
  ],
  farms: [
    "Farm directory",
    "fleet",
    {},
    ["name", "id", "owner", "crop", "district", "area"],
    "Registered farms and owners.",
  ],
  jobs: [
    "Update history",
    "fleet",
    {},
    ["batch", "device", "kind", "target", "status", "updated"],
    "Individual delivery records.",
  ],
  advice: [
    "Advisory responses",
    "fleet",
    {},
    ["farm", "crop", "message", "issued", "response", "responded"],
    "Advisories and recorded responses.",
  ],
  support: [
    "Support tickets",
    "fleet",
    {},
    [
      "id",
      "owner",
      "category",
      "farm",
      "device",
      "topic",
      "message",
      "status",
      "updated",
    ],
    "Setup requests and guidance.",
  ],
  readings: [
    "Legacy sensor readings",
    "readings-history",
    { limit: 1440 },
    readingKeys,
    "Up to 1,440 readings in the active session.",
  ],
  crops: [
    "Legacy crop suitability",
    "crop-status",
    {},
    ["name", "fitness_0_1", "mandi_price", "ec_limit"],
    "Current scores, prices and conductivity limits.",
  ],
  entries: [
    "Activity log",
    "activity-log",
    { limit: 200 },
    ["ts", "method", "path", "ip"],
    "The latest 200 requests, including client IP addresses.",
  ],
};
$("#export").onclick = () => {
  if (active === "research" && $("#research-csv")) {
    if ($("#research-csv").disabled) return toast("No reports yet");
    return $("#research-csv").click();
  }
  const board = active === "telemetry" && $("#board-picker")?.value;
  if (board)
    exportsByName.samples = [
      "Node check-ins",
      "fleet",
      { action: "history", device: board },
      sampleKeys,
      `Latest 288 reports for ${board}, including sensor validity flags.`,
    ];
  else delete exportsByName.samples;
  openPanel(
    "Export data",
    `<label>CSV dataset<select id="dataset">${Object.entries(exportsByName)
      .map(([key, [label]]) => `<option value="${key}">${label}</option>`)
      .join(
        "",
      )}</select></label><p id="scope"></p><div class="error" role="alert"></div><button class="button button--primary primary">${icon("download")}Download CSV</button>`,
  );
  const dataset = $("#dataset"),
    btn = popup.querySelector(".primary"),
    error = popup.querySelector(".error");
  dataset.value =
    {
      telemetry: board ? "samples" : "devices",
      activity: "entries",
      graphs: "readings",
      crops: "crops",
      updates: "jobs",
      advisories: "advice",
      farms: "farms",
      support: "support",
    }[active] || "devices";
  dataset.onchange = () => {
    $("#scope").textContent = exportsByName[dataset.value][4];
    error.textContent = "";
  };
  dataset.onchange();
  btn.onclick = async () => {
    const name = dataset.value,
      [, path, params, keys] = exportsByName[name];
    btn.disabled = dataset.disabled = true;
    try {
      const data = await api("/api/admin/" + path, params);
      if (!popup.open || !btn.isConnected) return;
      const rows = data[name] || [];
      if (!rows.length) {
        error.textContent = "No records available for this dataset.";
        return;
      }
      download(
        name,
        rows.map((r) => ({
          ...r,
          ...(name === "entries"
            ? { ts: iso(r.ts) }
            : name === "readings"
              ? { timestamp: iso(r.timestamp) }
              : {}),
        })),
        keys,
      );
      popup.close();
    } catch (e) {
      error.textContent = e.message;
    } finally {
      btn.disabled = dataset.disabled = false;
    }
  };
};
function notifications(data, fleet) {
  const messages = [];
  if (!data.admin_auth?.supabase_service_role_configured)
    messages.push("Supabase account directory is not configured.");
  if (!fleet) messages.push("Fleet registry unavailable.");
  else {
    const offline = fleet.devices.filter(
      (d) => deviceStatus(d, fleet.now) === "Offline",
    ).length;
    const open = fleet.support.filter((t) =>
      ["Requested", "Open"].includes(t.status),
    ).length;
    const failed = fleet.jobs.filter((j) => j.status === "Failed").length;
    if (offline) messages.push(`${offline} device(s) offline.`);
    if (open) messages.push(`${open} open support request(s).`);
    if (failed) messages.push(`${failed} failed device update(s).`);
  }
  const key = "astra_last_notifications";
  const snapshot = JSON.stringify(messages);
  $("#alerts i").hidden = !messages.length || session.getItem(key) === snapshot;
  const warning =
    !data.admin_auth?.supabase_service_role_configured ||
    !data.market_weather_cache?.cache_available;
  $("#status i").hidden = false;
  $("#status i").classList.toggle("warn", warning);
  return { messages, key, snapshot };
}
async function inspect(healthView) {
  openPanel(
    healthView ? "System health" : "Notifications",
    '<div id="report" aria-live="polite">Checking…</div>',
  );
  const report = $("#report");
  try {
    const [data, fleet] = await Promise.all([
      api("/api/admin/overview"),
      api("/api/admin/fleet").catch(() => null),
    ]);
    if (!report.isConnected || !popup.open) return;
    const { messages, key, snapshot } = notifications(data, fleet);
    if (healthView)
      report.innerHTML = health({
        ...data,
        registry: fleet ? "Connected" : null,
      });
    else {
      report.innerHTML =
        messages.map((m) => `<div class="notice">${esc(m)}</div>`).join("") ||
        "<p>No notifications.</p>";
      session.setItem(key, snapshot);
      $("#alerts i").hidden = true;
    }
  } catch (e) {
    report.textContent = e.message;
  }
}
$("#alerts").onclick = () => inspect(false);
$("#status").onclick = () => inspect(true);
function toast(message) {
  clearTimeout(timer);
  $("#toast").textContent = message;
  $("#toast").hidden = false;
  timer = setTimeout(() => ($("#toast").hidden = true), 3500);
}
function signOut(message = "") {
  request?.abort();
  if (!preview) session.removeItem(TOKEN_KEY);
  closeMenus();
  $("dialog").close();
  popup.close();
  popup.replaceChildren();
  $("#action").replaceChildren();
  selectedNode = "";
  clearPlatform();
  $("#environment").textContent = "Connecting";
  $("#app").hidden = true;
  $("#login-screen").hidden = false;
  document
    .querySelectorAll("#readings > section")
    .forEach((el) => el.replaceChildren());
  $("#error-msg").textContent = message;
  window.scrollTo({ top: 0, behavior: "instant" });
}
async function api(path, body = {}, signal = request?.signal) {
  if (preview) return window.previewRequest(path, body);
  const token = session.getItem(TOKEN_KEY);
  const response = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...body, admin_token: token }),
    signal,
  });
  if (
    response.status === 401 &&
    path !== "/api/admin/login" &&
    token === session.getItem(TOKEN_KEY)
  )
    signOut("Session expired. Sign in again.");
  if (!response.headers.get("content-type")?.includes("application/json")) {
    throw Error(
      "The admin API did not respond. Open /admin on the ASTRA backend and try again.",
    );
  }
  const data = await response.json();
  if (!response.ok || data.ok === false)
    throw Error(
      data.error?.message ||
        (typeof data.error === "string"
          ? data.error
          : "Request failed. Check the server configuration."),
    );
  return data;
}
$("#login").onsubmit = async (e) => {
  e.preventDefault();
  $("#error-msg").textContent = "";
  $("#secret-input")?.removeAttribute("aria-invalid");
  const button = $("#sign-in");
  button.disabled = true;
  const label = button.innerHTML;
  button.textContent = "Signing in…";
  const pending = new AbortController();
  const timeout = setTimeout(() => pending.abort(), 15000);
  try {
    const result = await api(
      "/api/admin/login",
      { secret: $("#secret-input").value },
      pending.signal,
    );
    if (!result.token) throw Error("Sign in failed.");
    if (!preview) session.setItem(TOKEN_KEY, result.token);
    $("#login").reset();
    showApp();
  } catch (err) {
    $("#secret-input").setAttribute("aria-invalid", "true");
    $("#error-msg").textContent =
      err.name === "AbortError"
        ? "The server did not respond in time. Try again."
        : err instanceof TypeError
          ? "Unable to reach ASTRA. Check your connection and open /admin on the backend server."
          : err.message;
  } finally {
    clearTimeout(timeout);
    button.disabled = false;
    button.innerHTML = label;
  }
};
$("#logout-btn").onclick = () => {
  api("/api/admin/logout", {}, null).catch(() => {});
  signOut();
};
function showApp() {
  $("#login-screen").hidden = true;
  $("#app").hidden = false;
  go(
    preview && document.body.hasAttribute("data-telemetry")
      ? "telemetry"
      : preview || location.hash === "#research"
        ? "research"
        : "overview",
  );
}
document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-tab]");
  if (b) {
    e.preventDefault();
    go(b.dataset.tab);
  }
});
function go(name) {
  const mobileNav = $("#pages").classList.contains("open");
  closeMenus();
  if (mobileNav) $("#menu").focus();
  $("#intro").hidden = name !== "overview";
  active = name;
  document.querySelectorAll("[data-tab][data-title]").forEach((b) => {
    if (b.dataset.tab === name) {
      b.setAttribute("aria-current", "page");
      $("#title").innerHTML =
        name === "overview"
          ? "Platform <em>activity.</em>"
          : esc(b.dataset.title);
    } else b.removeAttribute("aria-current");
  });
  document
    .querySelectorAll("#readings > section")
    .forEach((s) => (s.hidden = s.id !== "tab-" + name));
  window.scrollTo({ top: 0, behavior: "instant" });
  refresh();
}
$("#refresh").onclick = refresh;
async function refresh() {
  request?.abort();
  request = new AbortController();
  const { signal } = request;
  const panel = $("#tab-" + active);
  $("#refresh").disabled = true;
  $("#updated").textContent = "Updating…";
  if (!panel.childElementCount)
    panel.innerHTML = '<p role="status">Loading…</p>';
  $("#date span").textContent = new Date().toLocaleDateString("en-US", {
    weekday: "long",
    month: "long",
    day: "numeric",
    year: "numeric",
  });
  try {
    const loader = {
      research: loadResearch,
      connections: loadConnections,
      users: loadPlatform,
      activity: loadActivityLog,
      graphs: loadGraphs,
      crops: loadCropStatus,
      overview: loadPlatform,
      farms: loadPlatform,
      devices: loadPlatform,
      telemetry: loadPlatform,
      updates: loadPlatform,
      advisories: loadPlatform,
      support: loadPlatform,
    }[active];
    if (loader) await loader();
    else {
      const overview = await api("/api/admin/overview");
      renderFromOverview(active, overview);
    }
    if (signal.aborted) return;
    $("#connection").className = "";
    $("#connection").textContent = document.body.hasAttribute("data-demo")
      ? "Demo data"
      : "Connected";
    $("#environment").textContent = $("#connection").textContent;
    $("#updated").textContent =
      "Updated " +
      new Date().toLocaleTimeString("en-US", {
        hour: "numeric",
        minute: "2-digit",
      });
  } catch (e) {
    if (!signal.aborted) {
      panel.innerHTML =
        '<div class="card error">' + esc(e.message) + " Try refreshing.</div>";
      $("#updated").textContent = "Update failed";
      $("#connection").textContent = "Request failed";
      if (active === "overview") {
        clearPlatform();
        $("#environment").textContent = "Request failed";
      }
      $("#connection").className = "error";
    }
  } finally {
    if (!signal.aborted) $("#refresh").disabled = false;
  }
}
function esc(s) {
  if (s === null || s === undefined)
    return '<span class="text-muted">&mdash;</span>';
  return String(s).replace(/[&<>"']/g, function (c) {
    return {
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      '"': "&quot;",
      "'": "&#39;",
    }[c];
  });
}
function fmtDate(s) {
  if (!s) return '<span class="text-muted">never</span>';
  try {
    return new Date(s).toLocaleString();
  } catch (e) {
    return esc(s);
  }
}
function iso(epochSeconds) {
  return new Date(epochSeconds * 1000).toISOString();
}
function metric(label, valueHtml) {
  return (
    '<div class="metric"><div class="eyebrow">' +
    esc(label) +
    '</div><div class="metric__value">' +
    valueHtml +
    "</div></div>"
  );
}
function pill(kind, text) {
  // kind: 'success' | 'warning' | 'danger' | '' (neutral/accent)
  return (
    '<span class="pill' +
    (kind ? " pill--" + kind : "") +
    '">' +
    esc(text) +
    "</span>"
  );
}
const sensors = [
  ["moisture_pct", "Soil moisture", "%"],
  ["soil_temp_c", "Soil temperature", "°C"],
  ["humidity_pct", "Air humidity", "%"],
  ["ec_uscm", "Conductivity", "µS/cm"],
];
const allSensors = [...sensors, ["air_temp_c", "Air temperature", "°C"]];
function value(number, unit) {
  return Number.isFinite(number)
    ? number.toFixed(unit === "µS/cm" ? 0 : 1) +
        (unit === "µS/cm" ? " " : "") +
        unit
    : "—";
}
function change(current, base, unit) {
  if (!Number.isFinite(current) || !Number.isFinite(base))
    return "No comparison";
  const diff = current - base;
  return diff === 0
    ? "Unchanged"
    : `${diff > 0 ? "↑" : "↓"} ${value(Math.abs(diff), unit === "%" ? " pp" : unit)}`;
}
// Fieldnote B1: keep cubic tangents inside measured extrema.
function curve(points) {
  const tangent = (u, v) =>
    u * v > 0 ? (Math.sign(u) * Math.min(Math.abs(u), Math.abs(v))) / 3 : 0;
  let path = "M" + points[0];
  for (let i = 1; i < points.length; i++) {
    const [x, y] = points[i],
      [a, b] = points[i - 1];
    const prev = points[i - 2]?.[1] ?? b,
      next = points[i + 1]?.[1] ?? y;
    path += ` C${a + (x - a) / 3} ${b + tangent(b - prev, y - b)} ${x - (x - a) / 3} ${y - tangent(y - b, next - y)} ${x} ${y}`;
  }
  return path;
}
function sourceTable(rows) {
  return `<div class="data-table-wrap"><table class="data-table" aria-label="Sensor readings"><thead><tr><th>Time</th>${allSensors.map(([, label]) => `<th>${label}</th>`).join("")}</tr></thead><tbody>${rows
    .slice()
    .reverse()
    .map(
      (r) =>
        `<tr><td>${fmtDate(iso(r.timestamp))}</td>${allSensors.map(([key, , unit]) => `<td>${value(r[key], unit)}</td>`).join("")}</tr>`,
    )
    .join("")}</tbody></table></div>`;
}
function trendBoard() {
  return `<article class="tile trend"><div class="tile-head"><div><div class="label">01 / Sensor trends</div><h2></h2></div><div class="range" role="group" aria-label="Select graph time range">${[24, 12, 6, 1].map((h) => `<button data-range="${h}">${h}h</button>`).join("")}</div></div>
 <div class="trend-summary"></div><div class="legend"><span><i class="swatch"></i>Current period</span><span><i class="swatch previous"></i>Previous period</span></div><div class="plot"></div><div class="trend-caption"></div><details class="source"><summary>View source data</summary><div></div></details></article>`;
}
let hours = 24;
function bindTrend(panel, readings) {
  const board = panel.querySelector(".trend"),
    plot = board.querySelector(".plot"),
    selector = panel.querySelector("#measure-select");
  const options = board.querySelectorAll(".range button");
  const draw = () => {
    const [key, label, unit] = allSensors[selector?.selectedIndex ?? 0];
    board.querySelector("h2").textContent = label + " over time";
    options.forEach((b) =>
      b.setAttribute("aria-pressed", Number(b.dataset.range) === hours),
    );
    const end = readings.at(-1)?.timestamp,
      span = hours * 3600,
      start = end - span;
    const period = readings.filter((r) => r.timestamp > start),
      prior = readings.filter(
        (r) => r.timestamp > start - span && r.timestamp <= start,
      );
    const valid = (r) => Number.isFinite(r[key]);
    const current = period.filter(valid),
      previous = prior.filter(valid);
    const last = current.at(-1)?.[key],
      base = previous.at(-1)?.[key];
    const compare =
      Number.isFinite(base) && Number.isFinite(last)
        ? change(last, base, unit) + " vs previous period"
        : "Previous period unavailable";
    board.querySelector(".trend-summary").innerHTML =
      `<strong>${value(last, unit)}</strong><span class="delta">${compare}</span>`;
    board.querySelector(".legend span:last-child").hidden = !previous.length;
    const caption = board.querySelector(".trend-caption");
    caption.textContent = "";
    const details = board.querySelector("details");
    details.hidden = !period.length;
    const source = details.querySelector("div");
    source.innerHTML = sourceTable([...prior, ...period]);
    if (!current.length) {
      plot.innerHTML =
        '<div class="empty-state__body">No samples for this measurement. Start a session or select a different range.</div>';
      return;
    }
    const values = [...current, ...previous].map((r) => r[key]);
    const low = Math.min(...values),
      high = Math.max(...values);
    const interval = unit === "%" ? 10 : unit === "°C" ? 2 : 50;
    const bottom = Math.floor((low - interval * 0.5) / interval) * interval;
    const min = unit === "°C" ? bottom : Math.max(0, bottom);
    const max = Math.ceil((high + interval * 0.5) / interval) * interval;
    const scale = (max - min) / 4;
    const x = (t) => ((t - start) / span) * 1000;
    const points = (list, shift) =>
      list.map((r) => [
        x(r.timestamp + shift),
        200 - ((r[key] - min) / (max - min)) * 200,
      ]);
    const line = points(current, 0),
      comparison = points(previous, span),
      d = curve(line);
    const narrow = board.clientWidth < 560,
      n = narrow ? 3 : 6;
    const time = (t) => new Date(t * 1000).toTimeString().slice(0, 5);
    const ticks = Array.from(
      { length: n + 1 },
      (_, i) =>
        `<span style="left:${(100 * i) / n}%">${time(start + (span * i) / n)}</span>`,
    ).join("");
    const labels = Array.from(
      { length: 5 },
      (_, i) =>
        `<span style="bottom:${i * 25}%">${+(min + i * scale).toFixed(2)}${unit === "%" ? "%" : ""}</span>`,
    ).join("");
    const priorPath =
      comparison.length > 1
        ? `<path class="plot-compare" d="${curve(comparison)}"/>`
        : "";
    plot.innerHTML = `<div class="axes"><div class="plot-y">${labels}</div><svg viewBox="0 0 1000 200" preserveAspectRatio="none" role="img" aria-label="${label}, ${hours} hours ending ${time(end)}. Current period solid, previous period dashed. Range ${value(low, unit)} to ${value(high, unit)}."><defs><linearGradient id="area-${key}-${panel.id}" x2="0" y2="1"><stop offset="0" stop-color="var(--clay)" stop-opacity=".17"/><stop offset="1" stop-color="var(--clay)" stop-opacity=".035"/></linearGradient></defs><path class="plot-grid" d="M0 0H1000M0 50H1000M0 100H1000M0 150H1000M0 200H1000"/>
 <path class="plot-area" fill="url(#area-${key}-${panel.id})" d="${d} L${line.at(-1)[0]} 200 L${line[0][0]} 200Z"/>${priorPath}<path class="plot-line" d="${d}"/></svg>
 <span class="point" style="left:${line.at(-1)[0] / 10}%;top:${line.at(-1)[1] / 2}%"></span><div class="plot-x">${ticks}</div><div hidden class="tooltip"></div></div>`;
    const axes = plot.querySelector(".axes"),
      tip = axes.querySelector(".tooltip");
    axes.onpointermove = (e) => {
      const cursor =
        ((e.clientX - axes.getBoundingClientRect().left) / axes.clientWidth) *
        1000;
      const r = current.reduce((a, b) =>
        Math.abs(x(a.timestamp) - cursor) < Math.abs(x(b.timestamp) - cursor)
          ? a
          : b,
      );
      tip.hidden = false;
      tip.textContent = `${time(r.timestamp)} · ${value(r[key], unit)}`;
      tip.style.left =
        Math.max(
          0,
          Math.min(
            axes.clientWidth - tip.offsetWidth,
            (x(r.timestamp) * axes.clientWidth) / 1000,
          ),
        ) + "px";
    };
    axes.onpointerleave = () => (tip.hidden = true);
    caption.innerHTML = `<span>${current.length} readings · ${hours}h ending ${fmtDate(iso(end))}</span><span>${label} · ${unit}</span>`;
  };
  options.forEach(
    (b) =>
      (b.onclick = () => {
        hours = Number(b.dataset.range);
        draw();
      }),
  );
  if (selector) selector.onchange = draw;
  draw();
}
function rankings(data, limit = 5) {
  const crops = (data?.crops || [])
    .filter((c) => Number.isFinite(c.fitness_0_1))
    .sort((a, b) => b.fitness_0_1 - a.fitness_0_1)
    .slice(0, limit);
  if (!crops.length)
    return `<p>${data ? "No crop scores available for this session." : "Crop data unavailable."}</p>`;
  return `<div class="horizontal">${crops
    .map((c) => {
      const score = Math.round(c.fitness_0_1 * 100);
      return `<div class="h-row"><span class="h-name">${esc(c.name)}</span><div class="track"><div class="fill" style="width:${score}%"></div></div><span class="h-val">${score}%</span></div>`;
    })
    .join("")}</div>`;
}
function health(data) {
  const auth = data.admin_auth || {};
  return [
    [
      "shield-check",
      "Admin secret",
      auth.admin_secret_configured ? "Configured" : null,
    ],
    [
      "server",
      "Supabase role",
      auth.supabase_service_role_configured ? "Configured" : null,
    ],
    [
      "cloud-sun",
      "IMD weather cache",
      data.market_weather_cache?.cache_available
        ? data.market_weather_cache.data_status === "expired" ? "Out of date" : "Available"
        : null,
    ],
    ["users", "Admin sessions", auth.active_admin_sessions],
    ["database", "Fleet registry", data.registry],
  ]
    .map(
      ([symbol, label, value]) =>
        `<div class="line health"><span class="pair">${icon(symbol)}${label}</span>${pill(value == null ? "warning" : "success", value ?? "Unavailable")}</div>`,
    )
    .join("");
}
async function loadGraphs() {
  const { readings } = await api("/api/admin/readings-history", {
    limit: 1440,
  });
  const panel = $("#tab-graphs");
  panel.innerHTML = `<div class="line"><label for="measure-select">Measurement</label><select id="measure-select">${allSensors.map(([, name]) => `<option>${name}</option>`).join("")}</select></div>${trendBoard()}<div class="card"><h2>Session readings</h2>${readings.length ? sourceTable(readings) : "<p>No session readings available.</p>"}</div>`;
  bindTrend(panel, readings);
}
async function loadCropStatus() {
  const data = await api("/api/admin/crop-status"),
    panel = $("#tab-crops");
  if (!data.has_live_reading) {
    panel.innerHTML = `<div class="empty-state"><h2>No sensor readings</h2><p>${esc(data.note || "Start an analysis session to see crop suitability.")}</p></div>`;
    return;
  }
  const risks = data.disease_risks || [];
  panel.innerHTML = `<div class="card"><h2>Scoring inputs</h2><div class="stats">${allSensors.map(([key, label, unit]) => metric(label, value(data.inputs[key], unit))).join("")}</div><p class="sub">Soil pH is assumed to be ${esc(data.inputs.assumed_soil_ph)}, not measured.</p></div>
 <div class="grid-2"><article class="tile"><h2>Crop suitability</h2><p class="sub">Match to optimal moisture, temperature, pH and conductivity.</p>${rankings(data, Infinity)}</article>
 <article class="tile"><h2>Mandi reference prices</h2><div class="data-table-wrap"><table class="data-table"><thead><tr><th>Crop</th><th>Price (₹)</th><th>EC limit</th></tr></thead><tbody>${data.crops.map((c) => `<tr><td>${esc(c.name)}</td><td>${esc(c.mandi_price)}</td><td>${esc(c.ec_limit)}</td></tr>`).join("")}</tbody></table></div></article></div>
 <div class="card"><h2>Disease risk alerts</h2>${risks.map((r) => `<div class="notice notice--warning"><strong>${esc(r.pathogen)} · ${esc(r.risk_level)} · Severity ${esc(r.severity_index)}</strong><p>${esc(r.action)}</p></div>`).join("") || "<p>No active risk triggers under current conditions.</p>"}</div>`;
}
function activityTable(entries, brief = false) {
  return `<div class="data-table-wrap"><table class="data-table"><thead><tr><th>Method</th><th>Endpoint</th>${brief ? "" : "<th>Client IP</th>"}<th>Time</th></tr></thead><tbody>${entries.map((e) => `<tr><td>${pill(e.method === "GET" ? "info" : "success", e.method)}</td><td>${esc(e.path)}</td>${brief ? "" : `<td>${esc(e.ip)}</td>`}<td>${brief ? new Date(e.ts * 1000).toLocaleTimeString() : fmtDate(iso(e.ts))}</td></tr>`).join("") || '<tr><td colspan="4">No matching requests.</td></tr>'}</tbody></table></div>`;
}
async function loadActivityLog() {
  const { entries } = await api("/api/admin/activity-log", { limit: 200 });
  $("#tab-activity").innerHTML =
    `<div class="card"><p>Latest ${entries.length} backend requests. Requests are not linked to individual accounts.</p><div class="cluster filters"><input id="query" type="search" aria-label="Search requests" placeholder="Search endpoint or IP"><select aria-label="Method" id="filter"><option value="">All methods</option><option>GET</option><option>POST</option></select></div><div id="results"></div></div>`;
  const render = () =>
    ($("#results").innerHTML = activityTable(
      entries.filter(
        (e) =>
          (!$("#filter").value || e.method === $("#filter").value) &&
          `${e.path} ${e.ip}`
            .toLowerCase()
            .includes($("#query").value.toLowerCase()),
      ),
    ));
  $("#filter").onchange = $("#query").oninput = render;
  render();
}
const banned = (u) => Date.parse(u.banned_until) > Date.now();
function userAction(user, action) {
  const dialog = $("dialog"),
    form = $("#action"),
    identity = user.email || user.id;
  const [title, path, fields] = {
    edit: [
      "Edit account",
      "update-user",
      `<label>Email<input name="email" type="email" value="${esc(user.email || "")}" ${user.email ? "required" : ""}></label><label>Account access<select name="status"><option value="">Keep ${banned(user) ? "banned" : "active"}</option><option value="${banned(user) ? "none" : "876000h"}">${banned(user) ? "Unban" : "Ban"} account</option></select></label>`,
    ],
    reset: [
      "Request recovery email",
      "reset-password",
      "<p>Supabase will send a recovery link to the registered email. Only the user sets the password.</p>",
    ],
    delete: [
      "Delete account",
      "delete-user",
      `<p>This permanently deletes the account and cannot be undone. Fleet records and device credentials are separate. De-enroll associated devices first.</p><label>Type the ${user.email ? "email" : "user ID"} to confirm<input name="confirm" required autocomplete="off"></label>`,
    ],
  }[action];
  form.innerHTML = `<h2 id="action-name">${title}</h2><p>${esc(identity)}</p>${fields}<div class="line"><button class="button button--secondary" type="button">Cancel</button><button class="${action === "delete" ? "button button--danger" : "button button--primary primary"}" type="submit">${action === "edit" ? "Save changes" : title}</button></div><div role="alert" class="error"></div>`;
  form.querySelector("button").onclick = () => dialog.close();
  dialog.onclose = () => form.replaceChildren();
  dialog.showModal();
  form.onsubmit = async (e) => {
    e.preventDefault();
    const data = new FormData(form),
      payload = { user_id: user.id },
      error = form.querySelector(".error");
    if (action === "delete" && data.get("confirm") !== identity) {
      error.textContent = "Confirmation does not match.";
      return;
    }

    if (action === "edit") {
      if (data.get("email") !== (user.email || ""))
        payload.email = data.get("email");
      if (data.get("status")) payload.ban_duration = data.get("status");
      if (Object.keys(payload).length === 1) {
        dialog.close();
        return;
      }
    }
    dialog.oncancel = (e) => e.preventDefault();
    form.querySelectorAll("button").forEach((b) => (b.disabled = true));
    try {
      await api("/api/admin/" + path, payload);
      dialog.close();
      toast(
        action === "delete"
          ? "Account deleted"
          : action === "reset"
            ? preview
              ? "Demo only · no email sent"
              : "Recovery email requested"
            : "Account updated",
      );
      refresh();
    } catch (e) {
      error.textContent = e.message;
    } finally {
      dialog.oncancel = null;
      form.querySelectorAll("button").forEach((b) => (b.disabled = false));
    }
  };
}
function diagnostics(data) {
  return `<details><summary>Technical details</summary><pre>${esc(JSON.stringify(data, null, 2))}</pre></details>`;
}
function renderFromOverview(which, data) {
  if (which === "session") {
    const s = data.active_session || {},
      engine = data.watering_engine || {};
    const progress =
      s.session_id != null
        ? `<div class="grid-2">
 ${metric("Session ID", esc(s.session_id))}
 ${metric("Target days", esc(s.target_days))}
 ${metric("Readings collected", `${esc(s.readings_collected)} / ${esc(s.target_readings)}`)}
 ${metric("Progress", s.is_complete ? pill("success", "Complete") : pill("warning", "In progress"))}
 ${metric("Started", fmtDate(s.start_time ? iso(s.start_time) : null))}</div>`
        : "";
    $("#tab-session").innerHTML =
      `<div class="card"><h2>Analysis session</h2><p>${esc(s.error || s.note || "This session is shared across all accounts.")}</p>${progress}</div>
 <div class="card"><h2>Watering decision engine</h2><div class="grid-2">
 ${metric("State", esc(engine.state))}${metric("Moisture threshold", engine.moisture_threshold == null ? "—" : esc(engine.moisture_threshold) + "%")}${metric("Override mode", esc(engine.override_mode))}</div>
 <p>${esc(engine.error || engine.last_decision?.reason || "No watering decisions recorded yet.")}</p>${diagnostics(engine)}</div>`;
  }
  if (which === "market") {
    const m = data.market_weather_cache || {};
    $("#tab-market").innerHTML =
      `<div class="card"><div class="line"><h2>IMD weather cache</h2><button class="button button--secondary" id="force-refresh-btn">${icon("refresh-cw")}Refresh IMD data</button></div>
 <div class="grid-2">${metric("Weather cache", m.cache_available ? pill("success", "Available") : pill("warning", "Unavailable"))}
 ${metric("Forecast issued", m.data_issued_on ? `${esc(m.data_issued_on)} ${m.data_status === "current" ? pill("success", "Today") : pill("warning", `${esc(m.data_age_days)} days old`)}` : "—")}${metric("Automatic refresh", m.refresh_failed ? pill("danger", "Failed: check IMD access and approved IP") : m.refresh_configured ? pill("success", "On") : pill("warning", "Off: IMD access not set"))}${metric("Cache size", esc(m.cache_size_mb) + " MB")}${metric("IMD token", m.token_valid ? pill("success", "Valid") : pill("warning", "Invalid or missing"))}
 ${metric("Token expires", m.token_expires_at ? fmtDate(iso(m.token_expires_at)) : "—")}</div>${diagnostics(m)}</div>
 <div class="card line"><h2>Mandi reference prices</h2><button class="link" data-tab="crops">View crop status ${icon("arrow-right")}</button></div>`;
    const btn = $("#force-refresh-btn");
    btn.onclick = async () => {
      btn.disabled = true;
      try {
        await api("/api/admin/force-refresh-imd");
        toast("Refresh started. Check the cache again in a moment.");
        setTimeout(() => (btn.disabled = false), 3000);
      } catch (e) {
        btn.disabled = false;
        if (e.name !== "AbortError") toast(e.message);
      }
    };
  }
  if (which === "models") {
    const ml = data.ml_models || {};
    const list = (label, items = []) =>
      `<div class="card"><h2>${label} (${items.length})</h2><div class="cluster">${items.map((item) => pill("success", item)).join("") || "<p>None available.</p>"}</div></div>`;
    $("#tab-models").innerHTML =
      `<div class="notice">${esc(ml.note || ml.error || "Model inventory")}</div>${list("Crops in database", ml.crops_in_database)}${list("Cached model files", ml.cached_model_files)}`;
    if ((ml.crops_in_database || []).length) mountPlanningControls($("#tab-models"), ml.crops_in_database, request.signal);
  }
}
if (preview) {
  if (!new URLSearchParams(location.search).has("login")) showApp();
} else if (session.getItem(TOKEN_KEY)) showApp();

// Refresh only read-only fleet views. Never interrupt a modal, a selection or an active form.
if (!preview)
  setInterval(() => {
    if (
      document.hidden ||
      $("#app").hidden ||
      $("#refresh").disabled ||
      $("dialog[open]") ||
      (active === "research" && $("#tab-research").dataset.researchWorking === "1")
    )
      return;
    if (
      !["overview", "telemetry", "research"].includes(active) ||
      document.activeElement?.matches("input,textarea")
    )
      return;
    refresh();
  }, 60000);

// Crop planning controls are deliberately declarative; arbitrary pickle uploads are never loaded.
function mountPlanningControls(panel, crops, signal) {
  panel.insertAdjacentHTML('beforeend', `<section class="card" id="planning-controls"><div class="label">MODEL CONTROL / CROP PLANNING</div><h2>Crop settings &amp; model replacement</h2>
  <p>Changes affect Core crop-planning recommendations after Apply. They do not update device firmware, watering thresholds, or other crop databases. Existing synthetic models remain in use unless a replacement is specified; editing a baseline does not retrain them. Validate agronomic inputs and models before relying on results.</p>
  <div class="notice notice--warning">Use a persistent fleet database in production. Firebase device backups do not back up these settings. Existing native PostgreSQL deployments require the crop-planning schema migration before use.</div>
  <label>Crop <select data-pc-crop>${crops.map(c=>`<option value="${esc(c)}">${esc(c)}</option>`).join('')}</select></label><div data-pc-body>Loading settings…</div></section>`);
  const card=panel.querySelector('#planning-controls'), crop=card.querySelector('[data-pc-crop]'), body=card.querySelector('[data-pc-body]');
  let loadId=0;
  async function load() {
    const id=++loadId, key=crop.value;body.textContent='Loading settings…';
    try {
      const data=await fleetCall('planning_control_get',{crop:key});
      if(signal.aborted || !card.isConnected || id!==loadId) return;
      const config=data.config || {baseline:{},source:'',yield_model:null,price_model:null};
      const keys=['yield','mandi_price','seeds','fertilizer','elec','labor','kc','ec_min','ec_limit','ph_range','moisture_opt','temp_opt','npk_opt'];
      const fields=keys.map(k=>{const value=(config.baseline || {})[k] ?? data.defaults[k];return `<label>${esc(k)} <input data-pc-field="${esc(k)}" value="${esc(Array.isArray(value)?JSON.stringify(value):String(value))}" required></label>`;}).join('');
      const exampleYield=JSON.stringify({type:'linear_v1',intercept:0,coefficients:{n_gap:0,p_gap:0,k_gap:0,max_temp:0,rain_vol:0}},null,2);
      body.innerHTML=`<p>Revision ${data.revision} · storage: ${esc(data.storage || 'local fleet database; persistence not verified')}</p><form data-pc-form><div class="grid-2">${fields}</div>
        <p>Ranges use JSON arrays, for example <code>[20, 50]</code>. Values are validated on the server. Predictions may be unsafe without domain review.</p>
        <label>Yield replacement JSON (optional; blank uses current RandomForest)<textarea data-pc-yield rows="7" placeholder="${esc(exampleYield)}">${esc(config.yield_model?JSON.stringify(config.yield_model,null,2):'')}</textarea></label>
        <label>Price replacement JSON (optional; blank uses current ARIMA)<textarea data-pc-price rows="4" placeholder='{"type":"constant_v1","value":2500}'>${esc(config.price_model?JSON.stringify(config.price_model,null,2):'')}</textarea></label>
        <label>Load a declarative JSON configuration <input type="file" accept=".json,application/json" data-pc-file></label>
        <p>Only <code>linear_v1</code> yield coefficients (n_gap, p_gap, k_gap, max_temp, rain_vol) and <code>constant_v1</code> price are accepted. JSON is data, not executable code; pickle uploads are not supported. Set both model boxes blank to restore default models. Blank baseline fields are not allowed.</p>
        <label>Source / validation provenance <input data-pc-source maxlength="500" required value="${esc(config.source || '')}" placeholder="Training data, method and validation"></label>
        <label>Type APPLY to confirm <input data-pc-confirm required autocomplete="off"></label>
        <div class="cluster"><button class="button button--primary" type="submit">Apply crop planning settings</button><button type="button" class="smallbtn" data-pc-download>Download current configuration</button><button type="button" class="smallbtn" data-pc-defaults>Load default baselines</button></div><p class="error" role="alert" data-pc-error></p></form>`;
      const form=body.querySelector('[data-pc-form]'), error=body.querySelector('[data-pc-error]');
      const fieldMap=()=>Object.fromEntries([...form.querySelectorAll('[data-pc-field]')].map(input=>{
        const raw=input.value.trim(); if(!raw) throw Error('All baseline fields are required.');
        const array=['ph_range','moisture_opt','temp_opt','npk_opt'].includes(input.dataset.pcField);
        const value=array?JSON.parse(raw):Number(raw); if(!array && !Number.isFinite(value)) throw Error('Enter valid numbers.');
        return [input.dataset.pcField,value];
      }));
      const readConfig=()=>({baseline:fieldMap(),source:form.querySelector('[data-pc-source]').value.trim(),yield_model:form.querySelector('[data-pc-yield]').value.trim()?JSON.parse(form.querySelector('[data-pc-yield]').value):null,price_model:form.querySelector('[data-pc-price]').value.trim()?JSON.parse(form.querySelector('[data-pc-price]').value):null});
      form.querySelector('[data-pc-defaults]').onclick=()=>{for(const input of form.querySelectorAll('[data-pc-field]')) {const v=data.defaults[input.dataset.pcField];input.value=Array.isArray(v)?JSON.stringify(v):v;}form.querySelector('[data-pc-yield]').value='';form.querySelector('[data-pc-price]').value='';};
      form.querySelector('[data-pc-file]').onchange=async e=>{try{const f=e.target.files[0];if(!f)return;if(f.size>100000)throw Error('Configuration is too large.');const c=JSON.parse(await f.text());if(!c || typeof c!=='object' || Array.isArray(c))throw Error('Invalid configuration.');for(const input of form.querySelectorAll('[data-pc-field]')) {const v=c.baseline?.[input.dataset.pcField] ?? data.defaults[input.dataset.pcField];input.value=Array.isArray(v)?JSON.stringify(v):String(v);}form.querySelector('[data-pc-source]').value=c.source || '';form.querySelector('[data-pc-yield]').value=c.yield_model?JSON.stringify(c.yield_model,null,2):'';form.querySelector('[data-pc-price]').value=c.price_model?JSON.stringify(c.price_model,null,2):'';error.textContent='Loaded for review; not applied.';}catch(e){error.textContent=e.message;}};
      form.querySelector('[data-pc-download]').onclick=()=>{try{const url=URL.createObjectURL(new Blob([JSON.stringify(readConfig(),null,2)],{type:'application/json'}));const a=document.createElement('a');a.href=url;a.download=`astra-${key}-planning.json`;a.click();setTimeout(()=>URL.revokeObjectURL(url),10000);}catch(e){error.textContent=e.message;}};
      form.onsubmit=async e=>{e.preventDefault();const button=form.querySelector('[type=submit]');try{const config=readConfig();button.disabled=true;error.textContent='';await fleetCall('planning_control_save',{crop:key,revision:data.revision,confirm:form.querySelector('[data-pc-confirm]').value,config});if(!signal.aborted && card.isConnected)await load();}catch(e){error.textContent=e.message;}finally{button.disabled=false;}};
    } catch(e) {if(!signal.aborted && card.isConnected && id===loadId)body.textContent=e.message || 'Settings unavailable.';}
  }
  crop.onchange=load;void load();
}
