"use strict";
// The fleet and its account directory are independent of ACTIVE_SESSION.
const pendingStates = ["Queued", "Paused", "Offered", "Received"];
const fleetCall = (action, params = {}) =>
  api("/api/admin/fleet", { action, ...params });
// Approval is tied to the exact server-reported revision; another change asks again.
async function fleetCallWithWifiApproval(action, params) {
  const approvals = {};
  for (let attempts = 0; attempts < 510; attempts++) {
    try { return await fleetCall(action, {...params, wifi_overrides: approvals}); }
    catch (error) {
      const match = String(error.message || '').match(/WIFI_CHANGED\|([^|\s]+)\|(\d+)/);
      if (!match) throw error;
      const [, device, revision] = match;
      if (!window.confirm(`Wi-Fi settings changed since the build for ${device} (current revision ${revision}). The image may contain older Wi-Fi defaults and the board could lose connectivity or revert settings. Proceed with this signed image anyway? Keep USB recovery available.`))
        throw Error('Installation cancelled: Wi-Fi settings changed.');
      approvals[device] = Number(revision);
    }
  }
  throw Error('Wi-Fi settings changed repeatedly; refresh and review again.');
}
const when = (t) => (t ? fmtDate(iso(t)) : "—");
// Presence is for display only. Firmware, commands and measurements use verified check-ins.
const recent = (stamp, now) => !!stamp && stamp <= now && now - stamp <= 720;
const lastActivity = (d) =>
  Math.max(d.seen || 0, d.sensor_activity || d.previous_upload || 0);
function deviceStatus(d, now) {
  if (d.revoked) return "De-enrolled";
  if (recent(d.seen, now) || recent(d.sensor_activity, now)) return "Online";
  return lastActivity(d) ? "Offline" : "Awaiting check-in";
}
function source(d, now) {
  if (deviceStatus(d, now) !== "Online") return "";
  return recent(d.seen, now) ? "Verified check-in" : "Sensor only · unverified";
}
function activitySummary(devices, available, now, error) {
  if (available == null) return "";
  if (!available)
    return `<p class="notice notice--warning">Sensor archive unavailable. ${esc(error || "Check Firebase readings access in Core connections.")} Online counts use verified check-ins only.</p>`;
  const online = devices.filter((d) => deviceStatus(d, now) === "Online");
  const verified = online.filter((d) => recent(d.seen, now)).length;
  return `<p class="meta">Online in the last 12 min: <strong>${verified} verified · ${online.length - verified} sensor only</strong>. Sensor-only matches use unverified IDs from the latest 500 Firebase readings.</p>`;
}
function connectionDetail(d, available, now) {
  const archive =
    d.sensor_activity || d.previous_upload
      ? `Sensor upload · ${when(d.sensor_activity || d.previous_upload)} (unverified)`
      : available === false
        ? "Archive unavailable"
        : "No recent upload found";
  const failure =
    d.checkin_error === 503
      ? "503 · Enrollment registry or storage unavailable"
      : d.checkin_error === 403
        ? "403 · Credential rejected for this ID"
        : d.checkin_error === 400
          ? "400 · Invalid check-in data"
          : "";
  return (
    `<div class="meta">${source(d, now)}<br>${esc(archive)}</div>` +
    (failure
      ? `<div class="notice notice--warning">${failure} · ${when(d.rejected_at)}</div>`
      : "")
  );
}
function badge(state) {
  const good = [
    "Online",
    "Applied",
    "Followed",
    "Acknowledged",
    "Resolved",
    "Closed",
    "Active",
    "Verified",
  ];
  const bad = ["Failed", "De-enrolled", "Banned", "Declined"];
  return pill(
    good.includes(state)
      ? "success"
      : bad.includes(state)
        ? "danger"
        : "warning",
    state,
  );
}
function clearPlatform() {
  for (let i = 0; i < 3; i++) {
    $("#latest-" + i).textContent = "—";
    $("#report-" + i).textContent = "No data loaded.";
  }
  $("#online-count").textContent = "—";
  $("#sensor-note").textContent = "Registry unavailable.";
  $("#intro .device-chart svg").replaceChildren();
}
async function directory() {
  const accounts = new Map();
  for (let i = 1; ; i++) {
    const { users } = await api("/api/admin/users", { page: i, per_page: 100 });
    const before = accounts.size;
    users.forEach((user) => accounts.set(user.id, user));
    if (users.length < 100) break;
    if (before === accounts.size) throw Error("Account pagination stalled.");
  }
  return [...accounts.values()];
}
function platformIntro(f) {
  const enrolled = f.devices.filter((d) => !d.revoked),
    online = enrolled.filter((d) => deviceStatus(d, f.now) === "Online").length;
  const offline = enrolled.filter(
    (d) => deviceStatus(d, f.now) === "Offline",
  ).length;
  const pending = f.jobs.filter((j) => pendingStates.includes(j.status)).length;
  const open = f.support.filter((t) =>
    ["Requested", "Open"].includes(t.status),
  ).length;
  [
    f.directoryError ? "—" : f.users.length,
    f.farms.length,
    enrolled.length,
  ].forEach((n, i) => ($("#latest-" + i).textContent = n));
  $("#online-count").textContent = `${online} online`;
  $("#sensor-note").textContent =
    `${offline} offline · ${enrolled.length - online - offline} not yet seen.`;
  $("#report-0").textContent =
    `${online} online, ${offline} offline. Inspect the latest vitals and operating mode of each device.`;
  $("#report-1").textContent =
    `${pending} pending, ${f.jobs.filter((j) => j.status === "Failed").length} failed. Track each delivery by device and batch.`;
  $("#report-2").textContent =
    `${open} open requests. Review support tickets and send replies.`;
  const svg = $("#intro .device-chart svg");
  // Actual fleet check-in distribution across the last hour, not invented telemetry.
  const bins = Array(12).fill(0);
  for (const d of enrolled) {
    const age = Math.max(0, f.now - d.seen);
    if (d.seen && age < 3600) bins[11 - Math.floor(age / 300)]++;
  }
  const max = Math.max(1, ...bins);
  svg.setAttribute("aria-hidden", "false");
  svg.setAttribute("role", "img");
  svg.setAttribute(
    "aria-label",
    "Last check-ins by five-minute bucket, oldest first: " + bins.join(", "),
  );
  svg.innerHTML =
    "<title>Latest check-ins · past hour</title>" +
    bins
      .map(
        (n, i) =>
          `<rect x="${i * 14}" y="${60 - (56 * n) / max}" width="10" height="${(56 * n) / max}" rx="2" fill="var(--accent)"><title>${n} devices</title></rect>`,
      )
      .join("");
}
const actionButton = (action, label, kind = "secondary") =>
  `<button type="button" class="button button--${kind} button--sm" data-op="${action}">${label}</button>`;
const inputField = (name, label, attrs = "") =>
  `<label>${label}<input required name="${name}" ${attrs}></label>`;
function choices(name, label, items) {
  return `<label>${label}<select name="${name}" required><option value="">Select…</option>${items.map(([id, title]) => `<option value="${esc(id)}">${esc(title)}</option>`).join("")}</select></label>`;
}
function revealDeviceToken(d) {
  openPanel(`Device token · ${esc(d.id)}`, `<p class="notice notice--warning"><strong>Security disclaimer:</strong> This token authenticates the device. Anyone who obtains it may impersonate the device. Reveal it only in a private place; never share it, commit it to source control, or include it in screenshots or support messages.</p>
    <p>Only tokens stored in the encrypted vault can be displayed. Older hash-only tokens cannot be recovered.</p>
    <label><input type="checkbox" id="token-confirm"> I understand the risk and want to reveal this token.</label>
    <p role="alert" class="error"></p><button type="button" class="button button--danger" id="token-reveal">Reveal token</button><div id="token-result" aria-live="polite"></div>`);
  const panel = popup.querySelector("#token-result"), button = popup.querySelector("#token-reveal");
  button.onclick = async () => {
    const error = popup.querySelector(".error");
    if (!popup.querySelector("#token-confirm").checked) { error.textContent = "Please acknowledge the disclaimer first."; return; }
    button.disabled = true; error.textContent = "";
    try {
      const result = await fleetCall("reveal_device_token", {device: d.id, confirm: "REVEAL"});
      if (!popup.open || !panel.isConnected) return;
      panel.replaceChildren();
      const text = document.createElement("pre");
      text.textContent = result.credential;
      const note = document.createElement("p"); note.textContent = "Hidden automatically after 30 seconds or when this dialog closes.";
      panel.append(text, note);
      setTimeout(() => { text.textContent = ""; note.textContent = "Token hidden."; if (button.isConnected) button.disabled = false; }, 30000);
    } catch (err) {
      if (panel.isConnected) { error.textContent = err.message; button.disabled = false; }
    }
  };
}
function deviceVitals(d, now) {
  const v = d.vitals || {};
  const measure = (n, u) => (n == null ? "Not reported" : `${esc(n)} ${u}`);
  const flag = (x) => (x == null ? "Not reported" : x ? "Yes" : "No");
  const fields = [
    ["Connectivity", deviceStatus(d, now)],
    ["Mode", esc(d.mode)],
    ["Board", esc(d.model)],
    ["Firmware", esc(d.firmware)],
    ["Signed OTA", otaStatus(d)],
    ["Connectivity firmware", esc(v.ota_modem || "Not reported")],
    ["Online source", source(d, now) || "—"],
    ["Last verified check-in", when(d.seen)],
    [
      "Check-in age",
      d.seen ? Math.max(0, Math.floor((now - d.seen) / 60)) + " min" : "—",
    ],
    ["Enrolled", when(d.enrolled)],
    ["Wi-Fi signal", measure(v.rssi, "dBm")],
    ["Uptime", measure(v.uptime_s, "seconds")],
    ["Battery", measure(v.battery_pct, "%")],
    ["Relay on", flag(v.relay)],
    ["Profile loaded", flag(v.profile)],
    ["Diagnostics", esc(v.diagnostics)],
    ["Buffer", measure(v.buffer, "samples")],
    ["Free heap", measure(v.free_heap, "bytes")],
    ["Moisture", measure(v.moisture_pct, "%")],
    [
      "Soil temperature",
      v.soil_ok === false ? "Sensor fallback" : measure(v.soil_temp_c, "°C"),
    ],
    [
      "Air temperature",
      v.air_ok === false ? "Sensor fallback" : measure(v.air_temp_c, "°C"),
    ],
    [
      "Humidity",
      !channelOk(v, "humidity_ok")
        ? "Sensor fallback"
        : measure(v.humidity_pct, "%"),
    ],
    ["Conductivity", measure(v.ec_uscm, "µS/cm")],
    [
      "Illuminance",
      v.light_ok === false ? "No sensor" : measure(v.light_lux, "lux"),
    ],
  ];
  return `<p>Last reported values. Online includes recent sensor uploads. Vitals require authenticated check-ins.</p><div class="vitals">${fields.map(([label, val]) => `<div class="meta-line"><span>${label}</span><strong>${val}</strong></div>`).join("")}</div>`;
}
function fleetForm(title, fields, submit, run, danger = false) {
  openPanel(
    title,
    `<form id="fleet-form">${fields}<p role="alert" class="error"></p><div class="line"><button class="button button--secondary" type="button" data-fleet-cancel>Cancel</button><button type="submit" class="button button--${danger ? "danger" : "primary"}">${submit}</button></div></form>`,
  );
  const form = $("#fleet-form");
  form.querySelector("[data-fleet-cancel]").onclick = () => popup.close();
  form.onsubmit = async (e) => {
    e.preventDefault();
    const btn = e.submitter || form.querySelector("[type=submit]");
    if (btn.disabled) return;
    btn.disabled = true;
    const params = Object.fromEntries(new FormData(form));
    try {
      const result = await run(params);
      if (!form.isConnected || !popup.open) return;
      popup.close();
      if (result?.staged) return reviewOTA(result);
      if (result?.bulkStaged) return reviewBulkOTA(result);
      if (result?.managedReview) return reviewManagedHeaders(result);
      if (result?.buildsQueued) return reviewWorkerBatch(result.fleet,result.jobs,result.devices,result.target);
      if (result?.sharedStaged) return reviewSharedOTA(result);
      if (result?.credential) {
        const search = $("#tab-devices input[type=search]"),
          status = $("#tab-devices select");
        if (search) search.value = "";
        if (status) status.value = "";
        openPanel(
          "Device credential",
          `<p>Copy these definitions into this board’s private <code>arduino_secrets.h</code> before flashing. Save this credential privately. It can only be viewed again if it was stored in the encrypted vault. Do not commit it.</p><pre>${esc(`#define ASTRA_DEVICE_ID "${params.device}"\n#define ASTRA_DEVICE_TOKEN "${result.credential}"${result.ping_host ? `\n#define ASTRA_FIREBASE_PING_HOST "${result.ping_host}"` : ""}`)}</pre>${preview ? "<p>Simulation only. This credential cannot connect to a real device.</p>" : ""}`,
        );
      } else
        toast(
          result?.batch
            ? `Batch ${result.batch} queued`
            : result?.imported != null
              ? `${result.imported} farms imported · ${result.skipped} invalid`
              : "Changes saved",
        );
      refresh();
    } catch (err) {
      form.querySelector(".error").textContent = err.message;
      btn.disabled = false;
    }
  };
}
function otaTransfer(j) {
  if (j.kind !== "OTA") return "";
  const size = j.ota_size, bytes = j.ota_bytes;
  const valid = Number.isSafeInteger(size) && size > 0 && Number.isSafeInteger(bytes) && bytes >= 0 && bytes <= size;
  const elapsed = Number.isFinite(j.ota_ms) && j.ota_ms >= 0 ? ` · ${(j.ota_ms / 1000).toFixed(2)} s` : "";
  const status = valid
    ? `<p><strong>Last reported package download · ${Math.floor(100 * bytes / size)}%</strong></p>
       <progress class="ota-progress" aria-label="Last reported package download" max="${size}" value="${bytes}"></progress>
       <p class="meta">${bytes.toLocaleString()} / ${size.toLocaleString()} bytes · ${esc(j.ota_phase || "unknown phase")}${elapsed}</p>`
    : `<p><strong>Download progress unavailable</strong></p><div class="ota-progress-empty" aria-hidden="true"></div><p class="meta">${Number.isSafeInteger(size) && size > 0 ? `Package size: ${size.toLocaleString()} bytes. ` : ""}No byte progress has been reported by this device yet.</p>`;
  return `<section class="ota-transfer" aria-label="OTA download progress">${status}
    <p class="meta">This is the last device report, not a live counter. Some firmware reports only after verification or failure. Download percentage does not measure installation or reboot; 100% does not confirm an update.</p>
    ${j.ota_modem ? `<p class="meta">Connectivity firmware: ${esc(j.ota_modem)}</p>` : ""}
    ${j.ota_phase === "install" && j.status === "Received" ? "<p>Device reported package verification; waiting for target-version check-in.</p>" : ""}
    ${j.ota_phase && j.ota_phase !== "preflight" && j.status === "Failed" && j.ota_source === "Device" ? "<p>Before another attempt, confirm installation is inactive and restart the board under supervision.</p>" : ""}</section>`;
}

function showDeliveryDetails(initial) {
  openPanel("Delivery details", `<div id="delivery-detail-content"></div><p id="delivery-refresh-status" class="meta" role="status" aria-live="polite"></p>`);
  const content = popup.querySelector("#delivery-detail-content"), refreshStatus = popup.querySelector("#delivery-refresh-status");
  const draw = j => { content.innerHTML = `<p>${esc(j.device)} · ${esc(j.kind)} → ${esc(j.target)}</p><p>Queued ${when(j.created)} · ${esc(j.status)} · status updated ${when(j.updated)}</p>${otaDiagnostic(j)}${otaTransfer(j)}${j.url ? `<pre>${esc(j.url)}\nSHA-256: ${esc(j.digest)}</pre>` : j.digest ? `<pre>SHA-256\n${esc(j.digest)}</pre>` : ""}`; };
  draw(initial);
  if (initial.kind !== "OTA" || preview) return;
  let timer, controller, stopped = false;
  const cleanup = () => { stopped = true; clearTimeout(timer); controller?.abort(); };
  popup.addEventListener("close", cleanup, { once: true });
  async function update() {
    if (stopped || !popup.open || !content.isConnected) { cleanup(); return; }
    controller = new AbortController();
    try {
      const result = await api("/api/admin/fleet", {action: "ota_delivery_detail", job: initial.id}, controller.signal);
      if (stopped || !popup.open || !content.isConnected) return;
      draw({...initial, ...result.delivery});
      refreshStatus.textContent = `Checked ${new Date().toLocaleTimeString()} · refreshes every 10 seconds while open.`;
    } catch (error) {
      if (stopped || !content.isConnected) return;
      refreshStatus.textContent = `Could not refresh; showing last available data. ${error.message}`;
    }
    if (!stopped && popup.open && content.isConnected) timer = setTimeout(update, 10000);
  }
  update();
}

function otaDiagnostic(j) {
  if (!j.ota_error)
    return j.kind === "OTA" && j.status === "Failed"
      ? "<p>No failure stage was recorded for this delivery.</p>"
      : "";
  const hints = {
    OTA_MODEM_UNKNOWN:
      "Could not read the connectivity firmware version. Check the UNO R4 WiFi bridge using Arduino IDE.",
    OTA_MODEM_UNSUPPORTED:
      "Asynchronous OTA requires UNO R4 WiFi connectivity firmware 0.5.0 or newer. Update via Arduino IDE over USB, then restore the sketch.",
    OTA_DNS_FAILED:
      "The board could not resolve the Core hostname. Check router DNS and internet connectivity.",
    OTA_URL_TOO_LONG:
      "Core host is too long for the UNO WiFiS3 OTA command buffer. Use a shorter HTTPS host; no download was started.",
    OTA_SIZE_INVALID:
      "Package length or byte count was missing or inconsistent. Deploy the matching backend and check the signed release before retrying.",
    OTA_DOWNLOAD_TIMEOUT:
      "No new bytes for 30 seconds or the 120-second download limit was reached. The sketch did not request installation.",
    OTA_RESTART_REQUIRED:
      "The previous transfer may still be active on the bridge. Confirm it is safe, then restart the board before authorizing another attempt.",
    OTA_INIT_FAILED:
      "The updater could not start. Check the board’s OTA support and available update space.",
    OTA_CA_FAILED:
      "The modem rejected the CA setup. Check the trusted PEM in the flashed header.",
    OTA_DOWNLOAD_FAILED:
      "The board could not finish downloading. Check Wi-Fi, HTTPS trust and Core availability. This code alone does not identify a TLS fault.",
    OTA_OFFER_UNCONFIRMED:
      "The offer expired without a confirmed download request. The device may be offline or restarted; the cause is unknown. It will not be offered again without your authorization.",
    OTA_TICKET_EXPIRED:
      "The request arrived after the 90-second download window. Check network and server delays.",
    OTA_STORAGE_FAILED:
      "Core could not read the signed release. Check private storage access, object and signature availability.",
    OTA_VERIFY_FAILED:
      j.ota_source === "Server"
        ? "Core rejected release verification. Check the stored image, digest and signing key."
        : "The board rejected the package. Check the board model, package format and integrity.",
    OTA_INSTALL_FAILED:
      "The board reported an install error. Inspect it locally with stable power and USB recovery available.",
    OTA_CREDENTIALS_CHANGED:
      "Wi-Fi settings changed after the image was built or approved. Reattempt to review the risk and decide whether to proceed, or build a release with the current settings.",
    OTA_STAGING_UNCONFIRMED:
      "The release staging record is missing. Re-stage the same verified image and review before authorizing a new installation.",
    OTA_BUILD_CONFIG_CHANGED:
      "The OTA trust certificate or device connection changed after this image was built. Review the configuration and rebuild before another installation.",
    OTA_VERSION_MISMATCH:
      "The reported version does not match the target. Check the compiled ASTRA_FIRMWARE_VERSION and rebuild before retrying.",
    OTA_NOT_IDLE:
      "The relay or BLE became active before installation. Wait for an idle maintenance window.",
    OTA_DEVICE_FAILED:
      "The board reported failure without a recognized stage. Install diagnostic firmware to see future stages.",
  };
  const modem =
    j.model === "UNO R4 WiFi" &&
    j.ota_source === "Device" &&
    j.ota_native === -26
      ? "UNO R4 modem command failed (−26). Check bridge firmware and compare the audit log for a download request. This is not proof of a TLS or signing error."
      : "";
  const result = Number.isInteger(j.ota_native)
    ? ` · result ${j.ota_native}`
    : "";
  return `<div class="notice notice--warning"><strong>${esc(j.ota_error)}</strong> · ${esc(j.ota_source)}${result}<p>${esc(modem || hints[j.ota_error] || "Check the fleet audit log.")}</p></div>`;
}

function otaStatus(d) {
  if (!d.firmware && !Object.keys(d.vitals || {}).length)
    return "Unknown · awaiting a full check-in";
  if (!d.seen) return "Waiting for first report";
  if (!d.vitals?.ota) return "Not advertised in last report";
  if (d.vitals.relay || d.vitals.ble_connected)
    return "Enabled · waiting for idle";
  return "Enabled";
}

function openOTAStudio(fleet) {
  if (preview || !fleet.ota_ready)
    return openPanel(
      "OTA Studio unavailable",
      "<p>Sign in and configure private OTA storage and the verification key first.</p>",
    );
  openPanel(
    "OTA Studio",
    `<p>Package and sign locally in your browser. Your private key is never uploaded. A verified upload only stages the release; installation still requires confirmation.</p><p id="studio-status" role="status"></p><iframe id="ota-studio-frame" title="OTA Studio" src="/admin/ota-studio.html" sandbox="allow-scripts allow-downloads" style="width:100%;height:70vh;border:0;background:white"></iframe>`,
  );
  const frame = $("#ota-studio-frame");
  let busy = false;
  async function receive(event) {
    if (!popup.open || !frame.isConnected) {
      window.removeEventListener("message", receive);
      return;
    }
    if (
      event.source !== frame.contentWindow ||
      event.origin !== "null" ||
      event.data?.type !== "astra-studio-stage" ||
      busy
    )
      return;
    const { device, version, board, image, signature } = event.data;
    const selected = fleet.devices.find(
      (d) => !d.revoked && d.id === device && d.model === board,
    );
    const status = $("#studio-status");
    if (
      !selected ||
      !(image instanceof Uint8Array) ||
      !image.length ||
      image.length > 8388608 ||
      !(signature instanceof Uint8Array) ||
      signature.length !== 64 ||
      typeof version !== "string" ||
      !/^\d{1,5}\.\d{1,5}\.\d{1,5}(?:-[A-Za-z0-9.-]+)?$/.test(version)
    ) {
      status.textContent =
        "Invalid release or target device. Check the device ID, board and version.";
      return;
    }
    busy = true;
    status.textContent = "Uploading and verifying signed release…";
    try {
      const hex = Array.from(signature, (b) =>
        b.toString(16).padStart(2, "0"),
      ).join("");
      const response = await fetch("/api/admin/ota-upload", {
        method: "POST",
        redirect: "error",
        headers: {
          "X-Admin-Token": session.getItem(TOKEN_KEY),
          "X-Device-ID": device,
          "X-Firmware-Version": version,
          "X-Release-Signature": hex,
          "Content-Type": "application/octet-stream",
        },
        body: image,
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok || !result.digest)
        throw Error(result.error || `Upload failed (${response.status}).`);
      if (frame.isConnected && popup.open) {
        window.removeEventListener("message", receive);
        popup.close();
        reviewOTA({ staged: result, board: selected });
      }
      refresh();
    } catch (e) {
      if (frame.isConnected) status.textContent = e.message || "Upload failed.";
    } finally {
      busy = false;
    }
  }
  window.addEventListener("message", receive);
  popup.addEventListener(
    "close",
    () => window.removeEventListener("message", receive),
    { once: true },
  );
}

function uploadOTA(fleet, selected) {
  const devices = fleet.devices.filter((d) => !d.revoked);
  if (!devices.length) return openPanel("Prepare OTA", "<p>Enroll a device first.</p>");
  const enabled = !preview && fleet.ota_ready;
  fleetForm("Prepare OTA update", `
    ${enabled ? "" : `<div class="notice notice--warning">${esc(fleet.ota_error || "OTA storage unavailable.")}</div>`}
    ${choices("device", "Target device", devices.map(d => [d.id, `${d.id} · ${d.model} · ${d.firmware || "Unknown version"}`]))}
    ${inputField("target", "Version compiled into this image", 'maxlength="32" placeholder="3.0.5" required')}
    ${inputField("image", "Firmware application (.bin or .ota)", 'type="file" accept=".bin,.ota" required')}
    <label>Signing key PEM (required once on this browser)<input name="pem" type="file" accept=".pem"></label>
    <button type="button" id="forget-ota-key" class="button button--secondary">Forget saved key</button>
    <p>Signing key ID: <code>${esc(fleet.ota_key_id || "not configured")}</code>. The key is stored as a non-extractable browser key on this browser and origin. Keep a secure backup; clearing browser data removes it. Any script running in this Admin origin could use it.</p>
    <label><input name="identity" type="checkbox" required> I confirm this image was built with the selected device’s own ID and token. A signature cannot verify this.</label>
    <p>Admin converts, signs and stages locally and shows installation review. No board is updated until INSTALL is confirmed. Common-image bulk updates are not yet safe for existing device-specific builds.</p>
    <p id="ota-state" role="status" aria-live="polite"></p>`,
    "Prepare &amp; upload", async ({device, target, image, pem, identity}) => {
      if (!enabled) throw Error("OTA storage unavailable.");
      const board = devices.find(d => d.id === device);
      if (!board || !identity) throw Error("Choose a device and confirm its embedded identity.");
      if (!image || !image.size || image.size > 8388608) throw Error("Select a valid application image up to 8 MiB.");
      const status = $("#ota-state"), activeForm = $("#fleet-form");
      const show = async (text) => { if (status) status.textContent = text; await new Promise(r => setTimeout(r, 0)); };
      await show("Checking signing key…");
      const key = pem && pem.size ? await AstraOta.importPem(pem, fleet.ota_key_id) : await AstraOta.getKey(fleet.ota_key_id);
      await show("Validating and packaging firmware…");
      const bytes = new Uint8Array(await image.arrayBuffer());
      const packaged = AstraOta.packageImage(board.model, image.name, bytes);
      if (board.model === "UNO R4 WiFi") AstraOta.checkEmbeddedUnoId(image.name, bytes, device);
      await show("Signing and verifying locally…");
      const signed = await AstraOta.sign(key, device, board.model, target, packaged);
      await show("Uploading and verifying staged release…");
      if (!activeForm.isConnected || !popup.open) throw Error("Preparation cancelled before upload.");
      const response = await fetch("/api/admin/ota-upload", {
        method:"POST", redirect:"error", headers: {
          "X-Admin-Token":session.getItem(TOKEN_KEY), "X-Device-ID":device,
          "X-Firmware-Version":target, "X-Release-Signature":AstraOta.hex(signed.signature),
          "Content-Type":"application/octet-stream"
        }, body:packaged,
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok || !result.digest) throw Error(result.error || `Upload failed (${response.status}).`);
      if (result.digest !== signed.digest) throw Error("Server digest differs; do not install this release.");
      return {staged:result, board};
    });
  const form = $("#fleet-form");
  if (selected) form.elements.device.value = selected.id;
  form.querySelector("#forget-ota-key").onclick = async () => {
    try { await AstraOta.forgetKey(); $("#ota-state").textContent = "Saved signing key removed from this browser."; }
    catch (error) { $("#ota-state").textContent = error.message; }
  };
  form.querySelector("[type=submit]").disabled = !enabled;
}

// Existing firmware contains per-device credentials. Batch staging accepts one
// explicitly named, independently built image per selected UNO; never clones one.
function prepareBulkOTA(fleet, devices) {
  if (preview || !fleet.ota_ready) return openPanel("Prepare batch", "<p>Private OTA storage and the verification key must be configured.</p>");
  if (!devices.length || devices.some(d => d.model !== "UNO R4 WiFi"))
    return openPanel("Prepare batch", "<p>This batch preparer currently accepts UNO R4 WiFi boards only.</p>");
  fleetForm("Prepare device-specific batch", `
    <p>${devices.length} selected. Select exactly one application per device, named <code>DEVICE-ID.bin</code> or <code>DEVICE-ID.ota</code>. Every file must be built with that board’s own credentials; naming a file does not change them.</p>
    <details><summary>Selected devices</summary>${devices.map(d => esc(d.id)).join(", ")}</details>
    ${inputField("target", "Version compiled into every image", 'maxlength="32" placeholder="3.0.5"')}
    <label>Device-specific firmware files<input name="images" type="file" accept=".bin,.ota" multiple required></label>
    <label>Signing PEM (only if not already saved on this browser)<input name="pem" type="file" accept=".pem"></label>
    <label><input name="identity" type="checkbox" required> I confirm each build contains the corresponding device’s own ID and token. Filename and ID checks cannot verify tokens.</label>
    <p>Key ID <code>${esc(fleet.ota_key_id || "not configured")}</code>. The key stays on this browser and origin; keep a secure backup. Clearing browser data removes it. Any script running in this Admin origin could use it.</p>
    <p>Images are staged one at a time. If staging fails, earlier stages remain, but nothing is queued. Review and confirm INSTALL separately.</p>
    <p id="bulk-ota-state" role="status" aria-live="polite"></p>`, "Prepare batch", async (params) => {
      const form = $("#fleet-form"), status = $("#bulk-ota-state");
      const files = [...form.elements.images.files];
      if (!params.identity || files.length !== devices.length) throw Error(`Select exactly ${devices.length} matching files and confirm the credentials.`);
      const byId = new Map();
      for (const file of files) {
        const match = /^([A-Za-z0-9_-]{1,64})\.(bin|ota)$/i.exec(file.name);
        if (!match || byId.has(match[1]) || !devices.some(d => d.id === match[1]))
          throw Error(`Unrecognized or duplicate filename: ${file.name}. Use the exact device ID.`);
        if (!file.size || file.size > 300000) throw Error(`Invalid image size: ${file.name}.`);
        byId.set(match[1], file);
      }
      const show = async text => { if (status) status.textContent = text; await new Promise(r => setTimeout(r,0)); };
      await show("Checking signing key…");
      const key = params.pem && params.pem.size ? await AstraOta.importPem(params.pem, fleet.ota_key_id) : await AstraOta.getKey(fleet.ota_key_id);
      let staged = 0;
      try {
        // Validate all images and signatures before sending the first one.
        const prepared = [];
        for (const d of devices) {
          await show(`Validating ${prepared.length + 1}/${devices.length}: ${d.id}…`);
          const file = byId.get(d.id), raw = new Uint8Array(await file.arrayBuffer());
          const image = AstraOta.packageImage(d.model, file.name, raw);
          AstraOta.checkEmbeddedUnoId(file.name, raw, d.id);
          const sig = await AstraOta.sign(key, d.id, d.model, params.target, image);
          prepared.push({d, image, sig});
        }
        for (const item of prepared) {
          await show(`Staging ${staged + 1}/${devices.length}: ${item.d.id}…`);
          if (!form.isConnected || !popup.open) throw Error("Cancelled before the next upload.");
          const response = await fetch("/api/admin/ota-upload", {method:"POST", redirect:"error", headers:{
            "X-Admin-Token":session.getItem(TOKEN_KEY), "X-Device-ID":item.d.id,
            "X-Firmware-Version":params.target, "X-Release-Signature":AstraOta.hex(item.sig.signature),
            "Content-Type":"application/octet-stream"
          }, body:item.image});
          const result = await response.json().catch(() => ({}));
          if (!response.ok || result.digest !== item.sig.digest) throw Error(result.error || `Upload failed or digest mismatch (${response.status}).`);
          staged++;
        }
        return {bulkStaged:true, devices, target:params.target};
      } catch (error) { throw Error(`${error.message} ${staged} of ${devices.length} confirmed staged; the last upload may have an unknown outcome. Nothing was queued.`); }
    });
}
function reviewBulkOTA({devices, target, entries}) {
  return reviewBatchOTA({devices, target, entries, shared:false});
}

// Test-only managed builds: secret-bearing BINs stay on the worker; the browser
// signs a digest and still requires the separate INSTALL confirmation.
function managedHeaderSummary(device, target, r) {
  return `#define SECRET_SSID [hidden]\n#define SECRET_PASS [hidden]\n#define ASTRA_DEVICE_ID "${device}"\n#define ASTRA_DEVICE_TOKEN [hidden]\n#define ASTRA_FIRMWARE_VERSION "${target}"\n#define ASTRA_ENABLE_OTA 1\n#define ASTRA_ENABLE_CREDENTIAL_SYNC 1\n#define ASTRA_ENABLE_WIFI_PROVISIONING 1\n${r.ping_host ? `#define ASTRA_FIREBASE_PING_HOST "${r.ping_host}"\n` : "// Core check-in\n"}// Wi-Fi settings revision: ${r.revision}\n// OTA certificate SHA-256: ${r.ca_fingerprint}`;
}
function prepareManagedOTA(fleet, devices, {selectAll = true} = {}) {
  if (!devices.length) return openPanel("Bulk update", "<p>No eligible UNO R4 WiFi devices. Enroll a device first.</p>");
  if (devices.length > 1000) return openPanel("Bulk update", "<p>Select at most 1,000 UNO R4 WiFi devices from the device table, then choose Push update.</p>");
  const farms = new Map((fleet.farms || []).map(f => [f.id,f]));
  const accounts = new Map((fleet.users || []).map(u => [u.id,u.email || u.phone || u.id]));
  const available = !preview && fleet.ota_ready && fleet.managed_builder && fleet.wifi_sync_enabled;
  const pending = new Set((fleet.jobs || []).filter(j => pendingStates.includes(j.status)).map(j => j.device));
  const rows = devices.map(d => {
    const f = farms.get(d.farm) || {}, blocked = d.revoked || d.pending || pending.has(d.id) || d.model !== "UNO R4 WiFi";
    const account=accounts.get(f.owner) || f.owner || "—";
    return `<tr><td data-label="Select"><input type="checkbox" class="managed-select" value="${esc(d.id)}" aria-label="Select ${esc(d.id)}" ${selectAll && !blocked ? "checked" : ""} ${blocked ? "disabled" : ""}></td><td data-label="Device">${esc(d.id)}</td><td data-label="Farm / location">${esc(f.name || d.farm || "—")}<br><small>${esc(f.district || "Location not set")}</small></td><td data-label="Account">${esc(account)}</td><td data-label="Header status"><span class="managed-row-label">${blocked ? "Unavailable or update pending" : "Not checked"}</span><div class="managed-row-status" role="status"></div><details class="initial-editor" data-device="${esc(d.id)}"><summary>Edit .h settings and Wi-Fi</summary><p>Wi-Fi is optional when already synced. Enter replacement credentials for this build; existing passwords remain hidden.</p><label>New Wi-Fi network<input class="initial-wifi-ssid" data-device="${esc(d.id)}" autocomplete="off" maxlength="32"></label><label>New Wi-Fi password<input class="initial-wifi-password" data-device="${esc(d.id)}" type="password" autocomplete="new-password" maxlength="64"></label><label>V4 non-secret .h settings<textarea class="initial-header" data-device="${esc(d.id)}" rows="4" spellcheck="false">#define ASTRA_MOISTURE_AIR_RAW 16288
#define ASTRA_MOISTURE_WATER_RAW 7680
#define ASTRA_RELAY_ACTIVE_LOW 1</textarea></label><p>Editable calibration requires the V4 sketch. Saved Wi-Fi on an existing board takes priority; use BLE to change its active network.</p></details></td><td data-label="Device actions"><button type="button" class="button button--secondary managed-check" data-device="${esc(d.id)}" ${blocked ? "disabled" : ""}>View .h / errors</button><button type="button" class="button button--secondary managed-single" data-device="${esc(d.id)}" ${blocked ? "disabled" : ""}>Build this device</button></td></tr>`;
  }).join("");
  fleetForm("Bulk firmware update", `
    <p>Upload a compatible UNO sketch once, choose a version, then select the devices below. ASTRA uses each device’s stored ID, token and latest synced Wi-Fi to generate a private header and build a separate image.</p>
    <p><strong>Not installed yet.</strong> Builds are signed and staged first; installation requires a separate typed INSTALL confirmation. ${fleet.managed_builder_mode === 'durable' ? (fleet.managed_auto_stage ? 'Workers continue building while this window is closed. Review the completed digests and explicitly authorize worker signatures; INSTALL remains separate.' : 'Workers can continue queued builds if this window closes. Return to Updates → Recover builds to sign and stage completed jobs.') : 'The current local builder requires this window to remain open.'}</p>
    ${!available ? '<p class="notice notice--warning">Builder unavailable: configure the worker, encrypted credential vault and signed OTA storage. This window is for review only until configured.</p>' : ''}
    ${inputField("sketch","Select compatible UNO sketch (.ino)",'type="file" accept=".ino"')}
    <button type="button" id="managed-prelim" class="button button--secondary">Create Prelim Header</button>
    <p>Creates masked previews using the latest fleet information. Select devices below first, or leave none selected to preview all eligible devices. This does not build or validate the sketch.</p>
    ${inputField("target","Firmware version",'maxlength="17" placeholder="3.0.5"')}
    ${fleet.managed_auto_stage ? '<p>After building, explicitly authorize the configured worker to digitally sign each selected image. Its private signing key stays on the worker.</p>' : '<label>Signing PEM (only if not already saved)<input name="pem" type="file" accept=".pem"></label>'}
    <p>Uploaded sketches must be compatible with the ASTRA UNO firmware, its generated header and installed libraries; compilation alone cannot prove OTA or device compatibility. The sketch can access device credentials. A standard compiled BIN cannot be given new per-device headers. The configured certificate is shared; its fingerprint is checked for every board.</p>
    <button type="button" id="managed-use-bins" class="button button--secondary">Use already-built device-specific BINs instead</button>
    <div class="line"><button type="button" id="managed-select-all" class="button button--secondary">Select all eligible</button><button type="button" id="managed-select-none" class="button button--secondary">Clear selection</button></div>
    <div class="data-table-wrap"><table class="data-table managed-device-table"><thead><tr><th>Select</th><th>Device</th><th>Farm / location</th><th>Account</th><th>Header status</th><th>Device actions</th></tr></thead><tbody>${rows}</tbody></table></div>
    <p id="managed-state" role="status" aria-live="polite"></p>`,"Review selected headers",async params=>{
      const selected=[...document.querySelectorAll('#fleet-form .managed-select:checked')].map(box=>box.value);
      if (!selected.length) throw Error("Select at least one device.");
      return getManagedReview(params,selected);
    });
  const form=$("#fleet-form");
  form.closest('dialog')?.classList.add('bulk-update-popup');
  function createPreliminary(button) {
    const row=button.closest('tr'), status=row.querySelector('.managed-row-status'), label=row.querySelector('.managed-row-label');
    const d=devices.find(item=>item.id===button.dataset.device), target=form.elements.target.value.trim();
    const issues=[];
    if (!d.wifi_sync_revision) issues.push('No synced Wi-Fi record reported.');
    if (!d.wifi_sync_key_present) issues.push('No stored device token reported.');
    if (!fleet.wifi_sync_enabled) issues.push('Credential vault unavailable; stored values cannot be verified.');
    if (!target) issues.push('Select a firmware version before build validation.');
    else if (!/^(0|[1-9][0-9]{0,4})\.(0|[1-9][0-9]{0,4})\.(0|[1-9][0-9]{0,4})$/.test(target)) issues.push('Firmware version must be numeric major.minor.patch.');
    if (!form.elements.sketch.files.length) issues.push('Select the approved sketch before build validation.');
    if (!fleet.managed_builder) issues.push('Build worker is not configured.');
    if (!fleet.ota_ready) issues.push('Signed OTA storage is not configured.');
    const network=d.wifi_sync_revision ? '[stored, hidden, not verified]' : '[not synced]';
    const token=d.wifi_sync_key_present ? '[stored, hidden, not verified]' : '[not stored]';
    const header=`// PRELIMINARY SUMMARY ONLY — not a compilable header\n#define SECRET_SSID ${network}\n#define SECRET_PASS ${network}\n#define ASTRA_DEVICE_ID ${JSON.stringify(d.id)}\n#define ASTRA_DEVICE_TOKEN ${token}\n#define ASTRA_FIRMWARE_VERSION ${target ? JSON.stringify(target) : '[version not selected]'}\n#define ASTRA_ENABLE_OTA 1\n#define ASTRA_ENABLE_CREDENTIAL_SYNC 1\n#define ASTRA_ENABLE_WIFI_PROVISIONING 1\n// Wi-Fi revision: ${d.wifi_sync_revision || 'not synced'}\n// Check-in: ${d.firebase ? 'Firebase host resolved by server' : 'Core'}\n// OTA certificate: server must validate before build`;
    status.replaceChildren();
    const details=document.createElement('details'),summary=document.createElement('summary'),pre=document.createElement('pre');
    summary.textContent='Preliminary .h summary (private fields hidden)';pre.textContent=header;details.append(summary,pre);details.open=true;status.append(details);
    if(issues.length) {const list=document.createElement('ul');for(const issue of issues){const li=document.createElement('li');li.textContent=issue;list.append(li);}status.append(list);}
    label.textContent=issues.length ? 'Preliminary · needs attention' : 'Preliminary · not validated';
  }
  form.querySelector('#managed-prelim').onclick=()=>{
    const selected=new Set([...form.querySelectorAll('.managed-select:checked')].map(box=>box.value));
    const buttons=[...form.querySelectorAll('.managed-check:not(:disabled)')].filter(button=>!selected.size || selected.has(button.dataset.device));
    if(!buttons.length){form.querySelector('.error').textContent='No eligible devices to preview.';return;}
    form.querySelector('.error').textContent='';buttons.forEach(createPreliminary);
    form.querySelector('#managed-state').textContent=`Preliminary headers created for ${buttons.length} device(s). No credentials were displayed or changed.`;
  };
  async function getManagedReview(params, ids) {
    if(!available) throw Error("Configure the build worker, encrypted vault and signed OTA storage first.");
    if(!params.sketch || !params.sketch.size || params.sketch.size>512*1024 || !/\.ino$/i.test(params.sketch.name)) throw Error("Select the approved sketch.");
    const sourceBytes=new Uint8Array(await params.sketch.arrayBuffer());
    const hash=AstraOta.hex(new Uint8Array(await crypto.subtle.digest("SHA-256",sourceBytes)));
    let supportsHeader=false;
    try { supportsHeader=new TextDecoder('utf-8',{fatal:true}).decode(sourceBytes).includes('ASTRA_MANAGED_HEADER_OVERRIDES_V1'); }
    catch { throw Error('Sketch must be valid UTF-8.'); }
    if(hash!==fleet.managed_source_digest) {
      if(fleet.managed_builder_mode!=='durable') throw Error("Custom sketches require the durable worker.");
      let binary='';
      for(let i=0;i<sourceBytes.length;i+=8192) binary+=String.fromCharCode(...sourceBytes.subarray(i,i+8192));
      const uploaded=await fleetCall("build_upload_source",{source_b64:btoa(binary)});
      if(uploaded.source_digest!==hash) throw Error("Uploaded sketch digest did not match. Try again.");
    }
    if (!form.isConnected || form.elements.target.value!==params.target || form.elements.sketch.files[0]!==params.sketch)
      throw Error("Sketch or version changed. Review again.");
    form.querySelector("#managed-state").textContent="Checking private device settings…";
    const review=await fleetCall("build_preview",{devices:ids,target:params.target,source_digest:hash});
    if (!form.isConnected || form.elements.target.value!==params.target || form.elements.sketch.files[0]!==params.sketch)
      throw Error("Sketch or version changed. Review again.");
    if(!Array.isArray(review.devices) || review.devices.length!==ids.length || review.target!==params.target || review.source_digest!==hash ||
       new Set(review.devices.map(d=>d.device)).size!==ids.length || review.devices.some(d=>!ids.includes(d.device)))
      throw Error("Invalid device review response. Refresh and try again.");
    const initial=new Map(ids.map(id=>{
      const get=cls=>[...form.querySelectorAll(cls)].find(el=>el.dataset.device===id)?.value || '';
      return [id,{ssid:get('.initial-wifi-ssid'),password:get('.initial-wifi-password'),header:get('.initial-header')}];
    }));
    return {managedReview:true,devices:devices.filter(d=>ids.includes(d.id)),fleet,pem:params.pem,target:params.target,hash,review:review.devices,editableHeader:supportsHeader && fleet.managed_builder_mode==='durable',initial};
  }
  form.querySelector('#managed-use-bins').onclick=()=>{
    const ids=[...form.querySelectorAll('.managed-select:checked')].map(box=>box.value);
    if (!ids.length) {form.querySelector('.error').textContent='Select at least one device first.';return;}
    popup.close();prepareBulkOTA(fleet,devices.filter(d=>ids.includes(d.id)));
  };
  for (const name of ['sketch','target']) form.elements[name].addEventListener(name==='target'?'input':'change',()=>{
    form.querySelectorAll('.managed-row-status').forEach(status=>status.replaceChildren());
    form.querySelectorAll('.managed-row-label').forEach(label=>{if(label.textContent.startsWith('Preliminary'))label.textContent='Not checked';});
  });
  form.querySelector('#managed-select-all').onclick=()=>form.querySelectorAll('.managed-select:not(:disabled)').forEach(box=>box.checked=true);
  form.querySelector('#managed-select-none').onclick=()=>form.querySelectorAll('.managed-select').forEach(box=>box.checked=false);
  for (const button of form.querySelectorAll('.managed-check')) button.onclick=()=>createPreliminary(button);
  for (const button of form.querySelectorAll('.managed-single')) button.onclick=async()=>{
    button.disabled=true;
    const status=button.closest('tr').querySelector('.managed-row-status');
    status.textContent='Checking for build…';
    try {
      const params=Object.fromEntries(new FormData(form));
      const result=await getManagedReview(params,[button.dataset.device]);
      if(!form.isConnected || !popup.open) return;
      popup.close();return reviewManagedHeaders(result);
    } catch(error) {status.textContent=error.message || 'Header validation failed.';}
    finally {if(button.isConnected)button.disabled=false;}
  };
}
function reviewManagedHeaders({fleet,devices,pem,target,hash,review,editableHeader=false,initial=new Map()}) {
  const farms=new Map(fleet.farms.map(f=>[f.id,f])), byId=new Map(review.map(r=>[r.device,r]));
  const rows=devices.map(d=>{
    const farm=farms.get(d.farm)||{}, r=byId.get(d.id);
    const header=r.ready ? managedHeaderSummary(d.id,target,r) : "";
    const editHeader=editableHeader && r.ready ? `<details><summary>Edit non-secret .h settings</summary><p>Dry and wet ADC calibration (0–16383), and relay polarity (0 or 1). Secrets and device identity remain hidden and unchanged.</p><textarea class="header-overrides" data-device="${esc(d.id)}" rows="4" spellcheck="false" aria-label="Edit header settings for ${esc(d.id)}">#define ASTRA_MOISTURE_AIR_RAW 16288
#define ASTRA_MOISTURE_WATER_RAW 7680
#define ASTRA_RELAY_ACTIVE_LOW 1</textarea></details>` : '';
    const editWifi=fleet.managed_builder_mode==='durable' && r.ready ? `<details><summary>Replace Wi-Fi in this build</summary><p>Enter new credentials to replace the build’s defaults. ${r.wifi_required ? "A network is required because none is synced." : ""} Existing passwords stay hidden. A board with saved Wi-Fi continues using its saved network; use BLE to change that board’s active Wi-Fi.</p><label>New Wi-Fi network<input class="build-wifi-ssid" data-device="${esc(d.id)}" autocomplete="off" maxlength="32"></label><label>New Wi-Fi password<input class="build-wifi-password" data-device="${esc(d.id)}" type="password" autocomplete="new-password" maxlength="64"></label></details>` : '';
    return `<tr><td>${esc(d.id)}</td><td>${esc(farm.name||d.farm||"—")}<br><small>${esc(farm.district||"Location not set")}</small></td><td>${esc((fleet.users||[]).find(u=>u.id===farm.owner)?.email||farm.owner||"—")}</td><td>${r.ready ? `Ready · revision ${esc(r.revision)}<details><summary>View .h summary</summary><pre>${esc(header)}</pre></details>${editHeader}${editWifi}` : `<span role="alert">${esc(r.error||"Settings unavailable")}</span>`}</td><td>${r.ready ? `<label><input type="checkbox" class="approve-header" data-device="${esc(d.id)}" required> Approve</label>` : "Fix errors first"}</td></tr>`;
  }).join("");
  const invalid=review.filter(r=>!r.ready).length;
  fleetForm("Review device headers", `
    <p>Version ${esc(target)} · ${devices.length} device(s). Private fields are masked; this is a summary, not the downloadable header.</p>
    <p>Certificate fingerprints show the configured certificate, not proof it trusts the endpoint. Approving headers does not install firmware.</p>${editableHeader ? "<p>Edit each device’s non-secret .h settings below. Device identity, tokens, Wi-Fi and the trusted certificate remain managed separately.</p>" : "<p>This sketch does not declare editable .h settings; its managed identity and credentials remain protected.</p>"}
    <div class="data-table-wrap"><table><thead><tr><th>Device</th><th>Farm</th><th>Account</th><th>Header / validation</th><th>Approval</th></tr></thead><tbody>${rows}</tbody></table></div>
    <p>${invalid ? `${invalid} device(s) have errors. Correct them and reopen this review.` : ""}</p>
    <button type="button" id="approve-all-headers" class="button button--secondary">Approve all valid headers</button>
    <p>Each approved revision, check-in host, certificate and source is rechecked before building. Staged images contain the private settings.</p>
    <p id="managed-state" role="status" aria-live="polite"></p>`,"Start builds",async ()=>{
      const form=$("#fleet-form"),status=$("#managed-state");
      if(invalid || [...form.querySelectorAll('.approve-header')].length!==devices.length ||
         [...form.querySelectorAll('.approve-header')].some(box=>!box.checked)) throw Error("Approve every valid device header and fix all errors first.");
      const autoStage=fleet.managed_builder_mode==='durable' && fleet.managed_auto_stage===true;
      status.textContent=autoStage ? "Preparing builds for explicit signature review…" : "Checking signing key…";
      const key=autoStage ? null : (pem && pem.size ? await AstraOta.importPem(pem,fleet.ota_key_id) : await AstraOta.getKey(fleet.ota_key_id));
      let done=0,job=null;
      if (fleet.managed_builder_mode === 'durable') {
        // Keep signing in the Admin browser. Independent workers can compile up
        // to four approved devices at once; queued jobs survive a closed tab.
        status.textContent='Queueing approved device builds…';
        let batch;
        try {
          batch=await fleetCall('build_start_batch',{target,source_digest:hash,devices:devices.map(d=>{
            const r=byId.get(d.id), entry={device:d.id,revision:r.revision,ping_host:r.ping_host,ca_fingerprint:r.ca_fingerprint};
            if(editableHeader) entry.header_overrides=[...form.querySelectorAll('.header-overrides')].find(el=>el.dataset.device===d.id)?.value || '';
            const ssid=[...form.querySelectorAll('.build-wifi-ssid')].find(el=>el.dataset.device===d.id)?.value || '';
            const password=[...form.querySelectorAll('.build-wifi-password')].find(el=>el.dataset.device===d.id)?.value || '';
            if(r.wifi_required && !ssid)throw Error(`Enter the Wi-Fi network for ${d.id}.`);
            if(ssid || password) {
              if(!ssid)throw Error(`Enter the new Wi-Fi network for ${d.id}.`);
              entry.wifi_override={ssid,password};
            }
            return entry;
          })});
        } catch(error) {
          throw Error(`${error.message || 'Could not queue builds'}. If the response was lost, check Updates → Recover builds before retrying.`);
        }
        if(!Array.isArray(batch.jobs) || batch.jobs.length!==devices.length ||
           new Set(batch.jobs.map(j=>j.device)).size!==devices.length || batch.jobs.some(j=>!devices.some(d=>d.id===j.device) || !/^[a-f0-9]{32}$/.test(j.job)))
          throw Error('Unexpected build queue response. Check Updates → Recover builds before retrying.');
        if(autoStage) return {buildsQueued:true,fleet,jobs:batch.jobs,devices,target};
        const jobs=new Map(batch.jobs.map(j=>[j.device,j.job]));
        let next=0;const failures=[];
        async function compileNext() {
          while (next<devices.length && form.isConnected && popup.open) {
            const device=devices[next++],id=jobs.get(device.id);
            try {
              let current;
              do {
                await new Promise(resolve=>setTimeout(resolve,1500));
                if (!form.isConnected || !popup.open) return;
                current=await fleetCall("build_status",{job:id});
                status.textContent=`${done}/${devices.length} staged · ${device.id}: ${current.status}`;
              } while(current.status==="building" || (autoStage && current.status==="ready" && !current.error));
              if(current.status!=="ready" && current.status!=="staged") throw Error(current.error||"Build did not finish.");
              if(current.device!==device.id || current.target!==target || !/^[a-f0-9]{64}$/.test(current.digest || ''))
                throw Error("Build result does not match the approved device and version.");
              if(current.status==="staged") {done++;continue;}
              if(autoStage) throw Error(current.error || "Automatic staging is pending. Use Recover builds.");
              const signed=await AstraOta.signDigest(key,device.id,device.model,target,current.digest);
              const result=await fleetCall("build_stage",{job:id,signature:AstraOta.hex(signed.signature)});
              if(result.digest!==current.digest) throw Error("Staged digest did not match the signed build.");
              done++;
            } catch(error) {failures.push(`${device.id}: ${error.message || 'Build failed'}${id ? ` (job ${id})` : ''}`);}
          }
        }
        await Promise.all(Array.from({length:Math.min(4,devices.length)},()=>compileNext()));
        if(!form.isConnected || !popup.open)return;
        if(failures.length) throw Error(`${done}/${devices.length} staged; nothing was queued. ${failures.slice(0,3).join('; ')}. Use Updates → Recover builds to review remaining jobs.`);
        return {bulkStaged:true,devices,target};
      }
      try {
        for(const device of devices) {
          if(!form.isConnected || !popup.open) throw Error("Stopped before the next build.");
          const r=byId.get(device.id);
          status.textContent=`Starting ${done+1}/${devices.length}: ${device.id}…`;
          job=(await fleetCall("build_start",{device:device.id,target,source_digest:hash,
            approved_revision:r.revision,approved_host:r.ping_host,approved_ca:r.ca_fingerprint})).job;
          let current;
          do {
            await new Promise(resolve=>setTimeout(resolve,1500));
            current=await fleetCall("build_status",{job});
            if(form.isConnected) status.textContent=`${device.id}: ${current.status} · ${done}/${devices.length} staged`;
          } while(current.status==="building");
          if(current.status!=="ready") {await fleetCall("build_discard",{job});job=null;throw Error(current.error||"Build did not finish.");}
          if(current.device!==device.id || current.target!==target || !/^[a-f0-9]{64}$/.test(current.digest || ''))
            throw Error("Build result does not match the approved device and version.");
          if(!form.isConnected || !popup.open) {await fleetCall("build_discard",{job});return;}
          const signed=await AstraOta.signDigest(key,device.id,device.model,target,current.digest);
          const result=await fleetCall("build_stage",{job,signature:AstraOta.hex(signed.signature)});
          if(result.digest!==current.digest) throw Error("Staged digest did not match the signed build.");
          job=null;done++;
        }
        return {bulkStaged:true,devices,target};
      } catch(error) {
        if(job) { try { await fleetCall("build_discard",{job}); } catch {} }
        throw Error(`${error.message} ${done}/${devices.length} confirmed staged; inspect history before retrying. Build job ${job||"none"} may still be running. Nothing was queued.`);
      }
    });
  const form=$("#fleet-form");
  for(const [id,values] of initial) {
    for(const [selector,key] of [['.header-overrides','header'],['.build-wifi-ssid','ssid'],['.build-wifi-password','password']]) {
      const el=[...form.querySelectorAll(selector)].find(x=>x.dataset.device===id);
      if(el && values[key])el.value=values[key];
    }
  }
  form.closest('dialog')?.classList.add('bulk-update-popup');
  form.querySelector("#approve-all-headers").onclick=()=>form.querySelectorAll(".approve-header").forEach(box=>box.checked=true);
  if(invalid) form.querySelector('[type="submit"]').disabled=true;
}

// One explicit signature authorization for the entire selected build batch.
function reviewWorkerBatch(fleet,jobs,devices,target) {
  let current=[];
  fleetForm('Review builds and digitally sign', `<p>${jobs.length} builds queued for version ${esc(target)}. The worker compiles each device privately. When all are ready, review the digests and type SIGN to authorize the worker to digitally sign and stage them. This does not install firmware.</p>
    <p id="batch-sign-status" role="status">Loading build statuses…</p>
    <div class="data-table-wrap"><table><thead><tr><th>Device</th><th>Status</th><th>SHA-256</th></tr></thead><tbody id="batch-sign-rows"></tbody></table></div>
    <label>Type SIGN to authorize worker digital signatures<input name="confirm" autocomplete="off"></label>`, 'Authorize digital signatures',async params=>{
      if(params.confirm!=='SIGN')throw Error('Type SIGN to authorize digital signatures.');
      if(current.length!==jobs.length || current.some(j=>j.status!=='ready' || !/^[a-f0-9]{64}$/.test(j.digest || '')))
        throw Error('Wait until every build is ready, or use Recover builds to review failures.');
      const result=await fleetCall('build_authorize_sign',{confirm:'SIGN',jobs:current.map(j=>({job:j.job,digest:j.digest}))});
      if(result.authorized!==jobs.length)throw Error('Signature authorization was not confirmed. Review Recover builds.');
      setTimeout(()=>{openPanel('Signatures authorized',`<p>The worker will digitally sign and stage ${jobs.length} approved image(s). Once staged, select them in Recover builds to review the separate INSTALL confirmation.</p><button type="button" id="return-recover" class="button button--primary">Recover builds</button>`);$('#return-recover').onclick=()=>recoverDurableBuilds(fleet);},0);
      return {};
    });
  const form=$('#fleet-form'),button=form.querySelector('[type="submit"]');button.disabled=true;
  async function update() {
    if(!form.isConnected || !popup.open)return;
    try {
      const result=await fleetCall('build_status_batch',{jobs:jobs.map(j=>j.job)});
      if(!form.isConnected || !popup.open)return;
      if(!Array.isArray(result.jobs) || result.jobs.length!==jobs.length)throw Error('Invalid build status response.');
      const expected=new Map(jobs.map(j=>[j.job,j.device]));
      if(new Set(result.jobs.map(j=>j.job)).size!==jobs.length || result.jobs.some(j=>expected.get(j.job)!==j.device || j.target!==target))
        throw Error('Build identity or version changed. Use Recover builds.');
      current=result.jobs;
      const ready=current.filter(j=>j.status==='ready').length;
      $('#batch-sign-status').textContent=`${ready}/${jobs.length} ready for signature. Builds continue if this window closes; use Updates → Recover builds.`;
      $('#batch-sign-rows').innerHTML=current.map(j=>`<tr><td>${esc(j.device)}</td><td>${esc(j.status)}${j.error ? `<br>${esc(j.error)}` : ''}</td><td><small>${esc(j.digest||'Pending')}</small></td></tr>`).join('');
      button.disabled=ready!==jobs.length;
    } catch(error) { if(form.isConnected) $('#batch-sign-status').textContent=error.message || 'Status unavailable; retrying.';button.disabled=true; }
    if(form.isConnected && popup.open)setTimeout(update,3000);
  }
  update();
}

// Review finished durable builds and explicitly authorize a worker signature.
// Authorization does not install firmware.
async function recoverDurableBuilds(fleet,cursor=null) {
  if(preview || fleet.managed_builder_mode!=='durable')
    return openPanel('Recover builds','<p>Durable worker mode is not configured.</p>');
  openPanel('Recover builds','<p role="status">Loading build jobs…</p>');
  const loading=popup.querySelector('p');
  try {
    const result=await fleetCall('build_list',cursor ? {cursor} : {});
    if(!loading.isConnected || !popup.open)return;
    if(!Array.isArray(result.jobs))throw Error('Invalid build list.');
    const byId=new Map(fleet.devices.filter(d=>!d.revoked && d.model==='UNO R4 WiFi').map(d=>[d.id,d]));
    const rows=result.jobs.map(j=>`<tr><td>${j.status==='ready' && byId.has(j.device) ? `<input type="checkbox" class="recover-select" value="${esc(j.job)}" aria-label="Select ready ${esc(j.device)}">` : j.status==='staged' && byId.has(j.device) ? `<input type="checkbox" class="recover-staged-select" value="${esc(j.job)}" aria-label="Select staged ${esc(j.device)}">` : '—'}</td><td>${['ready','failed'].includes(j.status) ? `<input type="checkbox" class="recover-delete-select" value="${esc(j.job)}" aria-label="Select ${esc(j.device)} ${esc(j.target)} for deletion">` : '—'}</td><td>${esc(j.device)}</td><td>${esc(j.target)}${j.digest ? `<br><small>SHA-256 ${esc(j.digest)}</small>` : ''}</td><td>${esc(j.status)}${j.status==='ready' && Number.isSafeInteger(j.size) && j.size>0 ? `<br><small>Image: ${j.size.toLocaleString()} bytes</small>` : ''}${j.error ? `<br><small>${esc(j.error)}</small>` : ''}</td><td><small>${esc(j.job)}</small></td><td>${j.status==='staged' ? 'Protected release' : `<button type="button" class="button button--secondary recover-discard" data-job="${esc(j.job)}">Delete</button>`}</td></tr>`).join('');
    popup.close();
    fleetForm('Recover builds',`<p>Ready builds require your explicit authorization before the worker digitally signs and stages them. Review the device, version and SHA-256, then type SIGN. Select staged builds to review the separate INSTALL step.</p>
      <p>Showing up to 200 jobs, newest first. To clean up, use the separate Delete column for ready or failed builds. Deleting a ready build removes its encrypted queue image; staged releases, database backups and uploaded sketches are not deleted. Actual storage reclamation may be delayed.</p>
      <div class="line"><button type="button" id="recover-select-all" class="button button--secondary">Select ready on this page</button><button type="button" id="recover-clear" class="button button--secondary">Clear sign/install selection</button><button type="button" id="recover-select-staged" class="button button--secondary">Select staged on this page</button><button type="button" id="recover-review-staged" class="button button--secondary">Review staged for INSTALL</button><button type="button" id="recover-delete-selected" class="button button--danger">Delete selected builds</button><button type="button" id="recover-refresh" class="button button--secondary">Refresh newest</button>${result.next_cursor ? '<button type="button" id="recover-next" class="button button--secondary">Older builds</button>' : ''}</div>
      <div class="data-table-wrap"><table class="data-table"><thead><tr><th>Sign / install</th><th>Delete</th><th>Device</th><th>Version</th><th>Status</th><th>Job</th><th>Action</th></tr></thead><tbody>${rows || '<tr><td colspan="7">No pending builds.</td></tr>'}</tbody></table></div>
      ${fleet.managed_auto_stage ? '<label>Type SIGN to authorize worker digital signatures<input name="confirm" autocomplete="off"></label>' : '<label>Signing PEM (only if not already saved)<input name="pem" type="file" accept=".pem"></label>'}
      <p id="recover-state" role="status"></p>`, fleet.managed_auto_stage ? 'Authorize digital signatures' : 'Sign and stage selected',async params=>{
        const form=$('#fleet-form'),ids=[...form.querySelectorAll('.recover-select:checked')].map(box=>box.value);
        if(!ids.length)throw Error('Select at least one ready build.');
        const selected=ids.map(id=>result.jobs.find(j=>j.job===id));
        if(new Set(selected.map(j=>j.device)).size!==selected.length)throw Error('Select only one build per device.');
        if(fleet.managed_auto_stage) {
          if(params.confirm!=='SIGN')throw Error('Type SIGN to authorize digital signatures.');
          const jobs=selected.map(j=>({job:j.job,digest:j.digest}));
          if(jobs.some(j=>!/^[a-f0-9]{64}$/.test(j.digest || '')))throw Error('A build digest is missing; refresh.');
          const approved=await fleetCall('build_authorize_sign',{jobs,confirm:'SIGN'});
          if(approved.authorized!==jobs.length)throw Error('Signature authorization was not confirmed; refresh.');
          setTimeout(()=>openPanel('Signatures authorized',`<p>The worker will digitally sign and stage ${jobs.length} approved build(s). Refresh Recover builds to review staged images and proceed to the separate INSTALL confirmation.</p><button type="button" id="return-recover" class="button button--primary">Recover builds</button>`),0);
          setTimeout(()=>{const button=$('#return-recover');if(button)button.onclick=()=>recoverDurableBuilds(fleet);},0);
          return {};
        }
        const key=params.pem && params.pem.size ? await AstraOta.importPem(params.pem,fleet.ota_key_id) : await AstraOta.getKey(fleet.ota_key_id);
        let done=0;
        for(const job of selected) {
          if(!form.isConnected || !popup.open)return;
          $('#recover-state').textContent=`Signing ${job.device} · ${done}/${selected.length} staged`;
          const latest=await fleetCall('build_status',{job:job.job});
          if(latest.status!=='ready' || latest.device!==job.device || latest.target!==job.target || latest.digest!==job.digest || !/^[a-f0-9]{64}$/.test(latest.digest || ''))throw Error(`${job.device}: build is no longer ready or does not match. ${done} already staged.`);
          const signed=await AstraOta.signDigest(key,job.device,'UNO R4 WiFi',job.target,latest.digest);
          const staged=await fleetCall('build_stage',{job:job.job,signature:AstraOta.hex(signed.signature)});
          if(staged.digest!==latest.digest)throw Error(`${job.device}: digest mismatch. ${done} already staged.`);
          done++;
        }
        return {bulkStaged:true,devices:selected.map(j=>byId.get(j.device)),entries:selected.map(j=>({device:j.device,target:j.target,digest:j.digest}))};
      });
    const form=$('#fleet-form');
    form.closest('dialog')?.classList.add('bulk-update-popup');
    form.querySelector('#recover-select-all').onclick=()=>form.querySelectorAll('.recover-select').forEach(box=>box.checked=true);
    form.querySelector('#recover-clear').onclick=()=>form.querySelectorAll('.recover-select,.recover-staged-select').forEach(box=>box.checked=false);
    form.querySelector('#recover-select-staged').onclick=()=>form.querySelectorAll('.recover-staged-select').forEach(box=>box.checked=true);
    form.querySelector('#recover-review-staged').onclick=()=>{
      const ids=[...form.querySelectorAll('.recover-staged-select:checked')].map(box=>box.value);
      const selected=ids.map(id=>result.jobs.find(j=>j.job===id));
      if(!selected.length){form.querySelector('.error').textContent='Select at least one staged build.';return;}
      if(new Set(selected.map(j=>j.device)).size!==selected.length){
        form.querySelector('.error').textContent='Select only one build per device.';return;
      }
      if(selected.some(j=>!/^[a-f0-9]{64}$/.test(j.digest || ''))){
        form.querySelector('.error').textContent='A staged build digest is missing. Refresh and review again.';return;
      }
      popup.close();reviewBulkOTA({devices:selected.map(j=>byId.get(j.device)),entries:selected.map(j=>({device:j.device,target:j.target,digest:j.digest}))});
    };
    form.querySelector('#recover-delete-selected').onclick=()=>{
      const ids=[...form.querySelectorAll('.recover-delete-select:checked')].map(box=>box.value);
      const selected=ids.map(id=>result.jobs.find(j=>j.job===id)).filter(j=>j && ['ready','failed'].includes(j.status));
      if(!selected.length){form.querySelector('.error').textContent='Select ready or failed builds in the Delete column first.';return;}
      openPanel('Delete selected builds', `<p>Delete ${selected.length} selected build(s)? This removes ready images from the build queue. It cannot be undone.</p>
        <ul>${selected.map(j=>`<li>${esc(j.device)} · ${esc(j.target)} · ${esc(j.status)} · <small>${esc(j.job)}</small></li>`).join('')}</ul>
        <p>Staged releases, installed firmware, uploaded sketches and backups are not deleted. Space may not be returned immediately.</p>
        <label>Type DELETE to confirm<input id="delete-build-confirm" autocomplete="off"></label>
        <p id="delete-build-status" role="status" aria-live="polite"></p>
        <button type="button" class="button button--danger" id="delete-build-run">Delete selected builds</button>
        <button type="button" class="button button--secondary" id="delete-build-return">Return to Recover builds</button>`);
      const confirm=popup.querySelector('#delete-build-confirm'), status=popup.querySelector('#delete-build-status'), run=popup.querySelector('#delete-build-run');
      popup.querySelector('#delete-build-return').onclick=()=>{popup.close();recoverDurableBuilds(fleet,cursor);};
      run.onclick=async()=>{
        if(confirm.value!=='DELETE'){status.textContent='Type DELETE to confirm.';return;}
        run.disabled=true;let done=0, skipped=0;
        for(const job of selected){
          if(!status.isConnected || !popup.open)return;
          status.textContent=`Deleting ${done+skipped+1} of ${selected.length}…`;
          try { const outcome=await fleetCall('build_discard',{job:job.job}); if(outcome.discarded)done++;else skipped++; }
          catch(error){if(status.isConnected)status.textContent=`${done} deleted; ${skipped} changed or unavailable. The last result is unknown: ${error.message}. Refresh before retrying.`;return;}
        }
        if(status.isConnected)status.textContent=`${done} deleted; ${skipped} already staged or unavailable. Refresh Recover builds to see current status.`;
      };
    };
    form.querySelector('#recover-refresh').onclick=()=>recoverDurableBuilds(fleet);
    const next=form.querySelector('#recover-next');
    if(next)next.onclick=()=>recoverDurableBuilds(fleet,result.next_cursor);
    form.querySelectorAll('.recover-discard').forEach(button=>button.addEventListener('click',()=>{
      const job=result.jobs.find(j=>j.job===button.dataset.job);
      if(!job)return;
      fleetForm('Delete build',`<p>Delete build for <strong>${esc(job.device)}</strong>, version ${esc(job.target)}?</p>
        <p>A queued job will not start; an active job’s result will be rejected. A ready encrypted image will be removed. This does not cancel an OTA already staged or installed.</p>
        <label>Type DISCARD to confirm<input name="confirm" autocomplete="off"></label>`, 'Delete build',async params=>{
        if(params.confirm!=='DISCARD')throw Error('Type DISCARD to confirm.');
        const outcome=await fleetCall('build_discard',{job:job.job});
        if(outcome.discarded!==true)throw Error('The build was already staged or discarded. Refresh recovery before retrying.');
        return {};
      },true);
    }));
  } catch(error) {if(loading.isConnected)loading.textContent=error.message || 'Could not load builds.';}
}

// Experimental Core-only bootstrap personalization. Input stays in browser;
// personalized signed firmware sent to private storage contains these secrets.
function prepareMigrationOTA(fleet, devices) {
  if (preview || !fleet.ota_ready || !fleet.shared_ota_experimental)
    return openPanel("Migration unavailable", "<p>The experimental migration workflow is disabled until hardware and recovery tests are complete.</p>");
  if (!devices.length || devices.some(d=>d.model!=="UNO R4 WiFi"))
    return openPanel("Migration unavailable", "<p>Only UNO R4 WiFi devices are supported by this experiment.</p>");
  fleetForm("Experimental identity migration", `
    <p><strong>Do not install on production boards.</strong> Hardware recovery and data-flash preservation have not been qualified.</p>
    <p>Select one bootstrap template and a private JSON list containing <code>device</code>, <code>token</code>, <code>ssid</code>, and <code>password</code> for each selected device. Core check-in only. Existing credential hashes cannot recover lost tokens.</p>
    <p>Manifest is read locally, but personalized firmware containing these secrets is sent to private release storage. Protect that storage and do not share the manifest.</p>
    ${inputField("target","Version compiled into the bootstrap template",'maxlength="32" placeholder="3.0.5"')}
    ${inputField("template","One experimental bootstrap application BIN",'type="file" accept=".bin"')}
    ${inputField("manifest","Private device manifest JSON",'type="file" accept=".json,application/json"')}
    <label>Signing PEM (only if not already saved on this browser)<input name="pem" type="file" accept=".pem"></label>
    <label><input name="confirmMigration" type="checkbox" required> I understand this is experimental and each firmware package will contain that board’s credentials.</label>
    <p>Signing key ID: <code>${esc(fleet.ota_key_id || "not configured")}</code>. Staged files do not install until explicitly confirmed. Failed staging may leave partial results.</p>
    <p id="migration-state" role="status" aria-live="polite"></p>`, "Prepare migration batch", async params => {
      const form=$("#fleet-form"), status=$("#migration-state");
      if(!params.confirmMigration || !params.template.size || params.template.size>245760 ||
         !/\.bin$/i.test(params.template.name) || !params.manifest.size || params.manifest.size>4000000)
        throw Error("Choose a bootstrap BIN and a private JSON manifest within the size limits.");
      const show=async text=>{if(status)status.textContent=text;await new Promise(r=>setTimeout(r,0));};
      await show("Validating private manifest and template…");
      let manifest;
      try {manifest=JSON.parse(await params.manifest.text());} catch {throw Error("The private manifest is not valid JSON.");}
      if(!Array.isArray(manifest) || manifest.length!==devices.length) throw Error("Manifest must contain exactly one entry per selected device.");
      const byId=new Map();
      for(const entry of manifest) {
        AstraOta.identityRecord(entry); // validation only; do not print values
        if(byId.has(entry.device) || !devices.some(d=>d.id===entry.device)) throw Error("Manifest has an unknown or duplicate device ID.");
        byId.set(entry.device,entry);
      }
      const patch=await AstraOta.prepareBootstrap(new Uint8Array(await params.template.arrayBuffer()));
      await show("Checking signing key…");
      const key=params.pem && params.pem.size ? await AstraOta.importPem(params.pem,fleet.ota_key_id) : await AstraOta.getKey(fleet.ota_key_id);
      // Check every token against the existing enrollment before any uploads.
      for(let i=0;i<devices.length;i++) {
        const d=devices[i], entry=byId.get(d.id);
        await show(`Checking enrollment ${i+1}/${devices.length}: ${d.id}…`);
        if(!form.isConnected || !popup.open) throw Error("Cancelled before upload.");
        const info=await fleetCall("setup_check",{device:d.id});
        if(info.ping_host) throw Error(`Firebase check-in is not supported by this experiment: ${d.id}.`);
        if((await AstraOta.setupFingerprint(d.id,entry.token))!==info.fingerprint) throw Error(`Enrollment token mismatch for ${d.id}.`);
      }
      let staged=0;
      try {
        for(const d of devices) {
          await show(`Personalizing and staging ${staged+1}/${devices.length}: ${d.id}…`);
          if(!form.isConnected || !popup.open) throw Error("Cancelled before the next upload.");
          const image=AstraOta.packageImage("UNO R4 WiFi","bootstrap.bin",patch(byId.get(d.id)));
          const signed=await AstraOta.sign(key,d.id,d.model,params.target,image);
          const response=await fetch("/api/admin/ota-upload",{method:"POST",redirect:"error",headers:{
            "X-Admin-Token":session.getItem(TOKEN_KEY),"X-Device-ID":d.id,"X-Firmware-Version":params.target,
            "X-Release-Signature":AstraOta.hex(signed.signature),"Content-Type":"application/octet-stream"
          },body:image});
          const result=await response.json().catch(()=>({}));
          if(!response.ok || result.digest!==signed.digest) throw Error(result.error || `Upload failed (${response.status}).`);
          staged++;
        }
        return {bulkStaged:true,devices,target:params.target};
      } catch(error) {throw Error(`${error.message} ${staged}/${devices.length} confirmed staged; last upload may be unknown. Nothing was queued.`);}
    });
}

// Disabled on the server unless explicitly enabled for an isolated experiment.
// One application is signed for each authenticated, migrated device; the
// current backend still stores a copy per device and limits each queue to 500.
function prepareSharedOTA(fleet, devices) {
  if (preview || !fleet.ota_ready || !fleet.shared_ota_experimental)
    return openPanel("Common-image rollout unavailable", "<p>This experimental workflow is disabled until migration and hardware recovery are verified. No board was updated.</p>");
  const missing = devices.filter(d => d.model !== "UNO R4 WiFi" || d.vitals?.identity_ready !== true);
  if (missing.length) return openPanel("Migration required", `<p>All selected devices need a verified common-identity readiness report before a shared image can be staged.</p><p>${missing.map(d=>esc(d.id)).join(", ")}</p>`);
  fleetForm("Experimental common-image rollout", `
    <p><strong>Experimental only:</strong> migration, recovery and hardware preservation are not yet qualified. Do not enable for production devices.</p>
    <p>${devices.length} selected. One tagged common UNO image will be signed and staged independently for each device. The backend rechecks readiness.</p>
    ${inputField("target", "Version compiled into the image", 'maxlength="32" placeholder="3.0.5"')}
    ${inputField("image", "Common UNO firmware (.bin or .ota)", 'type="file" accept=".bin,.ota"')}
    <label>Signing PEM (only if not already saved on this browser)<input name="pem" type="file" accept=".pem"></label>
    <label><input name="confirmCommon" type="checkbox" required> I understand a format marker is not attestation, and have verified this image does not contain a board’s credentials.</label>
    <p>Key ID <code>${esc(fleet.ota_key_id || "not configured")}</code>; saved in this browser and origin. Back it up securely. Storage currently duplicates the image per device.</p>
    <p>Staging is sequential. Failure leaves any earlier releases staged, not queued. Installation will require a separate confirmation.</p>
    <p id="shared-ota-state" role="status" aria-live="polite"></p>`, "Stage common image", async (params) => {
      const form=$("#fleet-form"), status=$("#shared-ota-state");
      if (!params.confirmCommon || !params.image.size || params.image.size>300000) throw Error("Select a valid common application image.");
      const show=async text=>{if(status)status.textContent=text;await new Promise(r=>setTimeout(r,0));};
      await show("Checking key and image…");
      const key=params.pem && params.pem.size ? await AstraOta.importPem(params.pem,fleet.ota_key_id) : await AstraOta.getKey(fleet.ota_key_id);
      const bytes=new Uint8Array(await params.image.arrayBuffer());
      const image=AstraOta.packageImage("UNO R4 WiFi",params.image.name,bytes);
      AstraOta.checkSharedUno(params.image.name,bytes);
      let staged=0, digest="";
      try {
        for(const device of devices) {
          await show(`Signing and staging ${staged+1}/${devices.length}: ${device.id}…`);
          if (!form.isConnected || !popup.open) throw Error("Cancelled before the next upload.");
          const signed=await AstraOta.sign(key,device.id,device.model,params.target,image);
          if (digest && signed.digest!==digest) throw Error("Common image digest changed.");
          digest=signed.digest;
          const response=await fetch("/api/admin/ota-upload",{method:"POST",redirect:"error",headers:{
            "X-Admin-Token":session.getItem(TOKEN_KEY), "X-Device-ID":device.id, "X-OTA-Mode":"shared",
            "X-Firmware-Version":params.target, "X-Release-Signature":AstraOta.hex(signed.signature),
            "Content-Type":"application/octet-stream"
          },body:image});
          const result=await response.json().catch(()=>({}));
          if(!response.ok || result.digest!==digest) throw Error(result.error || `Upload failed (${response.status}).`);
          staged++;
        }
        return {sharedStaged:true,devices,target:params.target,digest};
      } catch(error) { throw Error(`${error.message} ${staged}/${devices.length} confirmed staged; the last outcome may be unknown. Nothing was queued.`); }
    });
}
const reportDeadlineField = `<label>Generate report after all devices finish or after
  <select name="report_after_seconds"><option value="3600">1 hour</option><option value="21600">6 hours</option><option value="86400" selected>24 hours</option><option value="259200">3 days</option><option value="604800">7 days</option></select>, whichever comes first.</label>`;
async function showOtaReport(batch) {
  openPanel("OTA batch report", "<p>Loading report…</p>");
  try {
    const result=await fleetCall("ota_report", {batch});
    if(!result.ready) return openPanel("Report pending", `<p>Available when all devices reach a final state, or after ${esc(when(result.deadline))}, whichever comes first.</p>`);
    const r=result.report, counts={};
    for(const d of r.devices) counts[d.status]=(counts[d.status]||0)+1;
    const online=stage=>r.devices.filter(d=>d[stage].presence==="Online").length;
    const completeTransfers = r.devices.map(d=>d.transfer || {}).filter(t=>t.phase==='install' && Number.isInteger(t.size) && t.size>0 && t.bytes===t.size && Number.isInteger(t.elapsed_ms) && t.elapsed_ms>=0 && t.elapsed_ms<=3600000).map(t=>t.elapsed_ms/1000);
    const acknowledgements = r.devices.filter(d=>d.status==='Applied' && Number.isInteger(r.created) && Number.isInteger(r.finished) && Number.isInteger(d.updated) && d.updated>=r.created && d.updated<=r.finished).map(d=>d.updated-r.created);
    const average = items => items.length ? `${(items.reduce((a,b)=>a+b,0)/items.length).toFixed(1)} s` : 'Not reported';
    openPanel("OTA batch report", `<p>Batch ${esc(r.batch)} · ${esc(r.target)} · snapshot ${esc(when(r.finished))} (${esc(r.reason)})</p>
      <p>Verified online: ${online("before")} before → ${online("after")} after, out of ${r.devices.length}. ${esc(Object.entries(counts).map(([s,n])=>`${s}: ${n}`).join(" · "))}</p>
      <p>Average preflight to download: ${esc(average(completeTransfers))} (${completeTransfers.length} complete transfer reports). Average queue to target-version check-in: ${esc(average(acknowledgements))} (${acknowledgements.length} applied records). Per-device timings are in the PDF.</p>
      <p>Download timing is device-reported and excludes verification, installation and reboot. Queue-to-check-in includes waiting and is not an installation timer.</p>
      ${r.target === 'Multiple versions' ? `<details><summary>Versions by device</summary><ul>${r.devices.map(d=>`<li>${esc(d.device)} · ${esc(d.target || 'Not recorded')} · ${esc(d.status)}</li>`).join('')}</ul></details>` : ''}
      <p>Report history uses the configured fleet database. Separate queue chunks produce separate reports.</p>
      <button id="download-ota-report" type="button" class="button button--primary">Download PDF</button>
      <button id="notify-ota-report" type="button" class="button button--secondary">Retry affected-account notices</button>
      <p id="report-progress" role="status" aria-live="polite"></p><p id="report-error" role="alert"></p><div id="report-download-link"></div>`);
    $("#notify-ota-report").onclick=()=>fleetForm("Notify affected accounts?", `<p>Priority in-app messages and opted-in push alerts are queued automatically for accounts whose devices were marked Failed when this report completed. Retry missing notices now. Retired or reassigned devices are excluded. Repeating this action will not send duplicates.</p><p>Push alerts are queued for accounts that enabled them on a device; queued does not mean delivered. Push requires server configuration.</p>${inputField("confirm","Type SEND to confirm",'pattern="SEND"')}`, "Send notices", async ({confirm})=>{
      const result=await fleetCall("ota_report_notify",{batch,confirm});
      setTimeout(()=>openPanel("In-app notifications", `<p>${result.sent} account(s) notified; ${result.already_sent} already notified. ${result.push_queued || 0} push alert(s) queued, not confirmed delivered.</p>`),0);
      return {};
    });
    $("#download-ota-report").onclick=async()=>{
      const button=$("#download-ota-report"), progress=$("#report-progress"), errorText=$("#report-error"), linkHolder=$("#report-download-link");
      const controller=new AbortController();
      const slow=setTimeout(()=>{ if(progress.isConnected) progress.textContent='Still preparing the report. The server or database may be slow…'; },8000);
      const timeout=setTimeout(()=>controller.abort(),90000);
      button.disabled=true; progress.textContent='Preparing your PDF…'; errorText.textContent=''; linkHolder.replaceChildren();
      try {
        const response=await fetch('/api/admin/ota-report-pdf',{method:'POST',redirect:'error',signal:controller.signal,headers:{'Content-Type':'application/json','X-Admin-Token':session.getItem(TOKEN_KEY)},body:JSON.stringify({batch})});
        if(!response.ok) throw Error((await response.json().catch(()=>({}))).error || `Report download failed (HTTP ${response.status}).`);
        if(!response.headers.get('content-type')?.toLowerCase().includes('application/pdf')) throw Error('The server did not return a PDF. Check the deployment and retry.');
        const blob=await response.blob();
        if(!blob.size) throw Error('The server returned an empty PDF. Please retry.');
        if(!linkHolder.isConnected) return;
        const url=URL.createObjectURL(blob), a=document.createElement('a');
        a.href=url; a.download=`astra-ota-${batch}.pdf`; a.textContent='Download prepared PDF';
        linkHolder.replaceChildren(a); progress.textContent='PDF is ready. If the download did not start, use the link below.';
        a.click();
        // Keep a manual, user-gesture download link for browsers that block
        // automatic downloads after an asynchronous fetch.
        setTimeout(()=>{URL.revokeObjectURL(url);if(a.isConnected){a.remove();if(progress.isConnected)progress.textContent='Prepared link expired. Select Download PDF to prepare it again.';}},300000);
      } catch(error) {
        if(errorText.isConnected) errorText.textContent=error.name==='AbortError' ? 'PDF preparation timed out after 90 seconds. Check Render and retry.' : error.message || 'PDF download failed. Please retry.';
        if(progress.isConnected) progress.textContent='';
      } finally {
        clearTimeout(slow); clearTimeout(timeout); if(button.isConnected) button.disabled=false;
      }
    };
  } catch(error) {openPanel("Report unavailable", `<p>${esc(error.message)}</p>`);}
}
function reviewSharedOTA({devices,target,digest}) {
  return reviewBatchOTA({devices,target,digest,shared:true});
}
function reviewBatchOTA({devices,target,digest,shared,entries}) {
  const mixed=Array.isArray(entries);
  const units=mixed ? entries : devices;
  const chunks=[];
  for(let i=0;i<units.length;i+=500) chunks.push(units.slice(i,i+500));
  openPanel(shared ? "Queue experimental common rollout?" : "Queue device-specific rollout?", `<form id="shared-queue-form">
    <p>${units.length} targets, ${chunks.length} separate batch transaction(s)${mixed ? ', with the device-specific versions listed below' : `, version ${esc(target)}`}.</p>
    ${mixed ? `<div class="data-table-wrap"><table class="data-table"><thead><tr><th>Device</th><th>Version</th><th>Reviewed SHA-256</th></tr></thead><tbody>${entries.map(e=>`<tr><td>${esc(e.device)}</td><td>${esc(e.target)}</td><td><small>${esc(e.digest)}</small></td></tr>`).join('')}</tbody></table></div><p>Only one release per device is allowed. Each version and digest will be revalidated when queued.</p>` : ''}
    ${shared ? `<pre>SHA-256\n${esc(digest)}</pre>` : ""}
    <p>Each batch is atomic, but batches are not atomic together. A failure can leave earlier batches queued or the last batch outcome unknown. Inspect update history before retrying.</p>
    ${reportDeadlineField}${inputField("confirm","Type INSTALL to authorize",'pattern="INSTALL"')}
    <p id="shared-queue-state" role="status" aria-live="polite"></p><p class="error" role="alert"></p>
    <button type="button" id="cancel-shared" class="button button--secondary">Cancel</button><button type="submit" class="button button--danger">Queue batches</button></form>`);
  const form=$("#shared-queue-form");
  form.querySelector("#cancel-shared").onclick=()=>popup.close();
  form.onsubmit=async event=>{
    event.preventDefault();
    const button=form.querySelector('[type="submit"]'); if(button.disabled)return; button.disabled=true;
    let done=0;
    try {
      for(const chunk of chunks) {
        if(!form.isConnected || !popup.open) return;
        $("#shared-queue-state").textContent=`Queuing batch ${done+1}/${chunks.length}…`;
        await fleetCallWithWifiApproval("update",{kind:"OTA",...(mixed ? {entries:chunk} : {...(shared ? {shared:true,digest} : {}),devices:chunk.map(d=>d.id),target}),confirm:"INSTALL",report_after_seconds:Number(new FormData(form).get("report_after_seconds"))});
        done++;
      }
      if(form.isConnected && popup.open) openPanel(shared ? "Common rollout queued" : "Rollout queued", `<p>${done} batches queued for ${devices.length} devices. Monitor individual results in Update history.</p>`);
      refresh();
    } catch(error) {
      if(form.isConnected) form.querySelector(".error").textContent=`${error.message} ${done}/${chunks.length} batches confirmed queued; the last outcome may be unknown. Inspect history before retrying.`;
      // Do not enable automatic retry: the last transaction may have succeeded.
      refresh();
    }
  };
}

function reviewOTA({ staged, board }) {
  const info = `<p>${esc(board.id)} · ${esc(board.model)} · ${esc(board.firmware || "Unknown")} → ${esc(staged.target)}</p><p>Verified and staged · ${staged.size.toLocaleString()} bytes</p><pre>SHA-256\n${esc(staged.digest)}</pre>`;
  if (!board.vitals?.ota)
    return openPanel(
      "Release staged",
      info +
        "<p>Not queued. A full check-in advertising OTA support is required. Check Vitals and the running firmware before deciding whether USB setup is needed.</p>",
    );
  fleetForm(
    "Queue Wi-Fi installation?",
    info +
      `<p>The board will download the image on its next eligible poll and restart. Only proceed after bench testing with equipment safely isolated.</p>${reportDeadlineField}${inputField("confirm", "Type INSTALL to authorize", 'pattern="INSTALL"')}`,
    "Queue installation",
    ({ confirm, report_after_seconds }) =>
      fleetCallWithWifiApproval("update", {
        devices: [board.id],
        target: staged.target,
        kind: "OTA",
        confirm,
        digest: staged.digest,
        report_after_seconds:Number(report_after_seconds),
      }),
    true,
  );
}

function rollout(devices) {
  if (!devices.length) return;
  const firebase = devices.some((d) => d.firebase);
  const unsupported = devices.filter((d) => !d.vitals?.ota);
  fleetForm(
    "Push update",
    `<p>${devices.length} selected · ${[...new Set(devices.map((d) => esc(d.model)))].join(", ")}</p><details><summary>Review targets</summary>${devices.map((d) => esc(d.id)).join(", ")}</details>
 <label>Update type<select name="kind">${firebase ? "" : '<option>Diagnostics</option><option value="Firmware">Firmware · USB manifest</option>'}<option value="OTA">Signed OTA · install</option><option value="Restore">Restore known-good · new version</option></select></label><div id="update-fields"></div>
 <p>Offline devices receive the update on their next check-in. A batch is rejected if any target has a pending update.</p>`,
    "Queue update",
    (p) => (p.kind === "OTA" || p.kind === "Restore" ? fleetCallWithWifiApproval : fleetCall)("update", { ...p, kind: p.kind === "Restore" ? "OTA" : p.kind, devices: devices.map((d) => d.id) }),
  );
  const type = $("#fleet-form select");
  type.onchange = () => {
    const isOta = type.value === "OTA" || type.value === "Restore";
    const blocked = isOta && unsupported.length;
    $("#fleet-form [type=submit]").disabled = !!blocked;
    if (blocked) {
      $("#update-fields").innerHTML =
        `<div class="notice notice--warning">${unsupported.map((d) => esc(d.id)).join(", ")}: OTA not advertised. Flash an OTA-enabled build with a trusted Core CA over USB first. For Firebase boards, update the collector as well.</div>`;
      return;
    }
    $("#update-fields").innerHTML =
      isOta
        ? `${type.value === "Restore" ? '<div class="notice notice--warning">Restore requires a known-good source revision rebuilt with a NEWER version and the correct identity for each board. This is not a direct downgrade. Stage each board’s image before queuing.</div>' : ''}<div class="notice">${preview ? "Simulation only. " : ""}Uses a previously staged release. Installs a signed, device-specific release and restarts each OTA-enabled board. UNO boards wait for relay off and BLE disconnect. Confirm the release was tested and the hardware is safe to restart.</div><button type="button" id="prepare-ota" class="button button--secondary">${devices.length === 1 ? "Prepare from firmware" : "Prepare device-specific batch"}</button><button type="button" id="prepare-managed" class="button button--secondary">Build from sketch (experimental)</button>${devices.length > 1 ? '<button type="button" id="prepare-shared" class="button button--secondary">Common image (experimental)</button><button type="button" id="prepare-migration" class="button button--secondary">Migrate identities (experimental)</button>' : ''}${inputField("target", "Staged version", 'placeholder="2.0.1" maxlength="32"')}${inputField("confirm", "Type INSTALL to authorize", 'pattern="INSTALL"')}`
        : type.value === "Diagnostics"
          ? `<label>Reporting level<select name="target"><option>Extended</option><option>Standard</option></select></label><p>Extended adds buffer counts on UNO or free heap on ESP32. This does not change pump control.</p>`
          : `<div class="notice">Firmware delivery sends a release manifest to the board’s serial monitor. A technician must verify the digest and flash via USB. No unattended flashing.</div>${inputField("target", "Release version", 'maxlength="32" placeholder="1.2.0"')}${inputField("url", "HTTPS release URL", 'type="url" pattern="https://.+" maxlength="220"')}${inputField("digest", "SHA-256 digest", 'pattern="[a-fA-F0-9]{64}"')}`;
    const managed=$("#prepare-managed");
    if(managed) managed.onclick=async()=>{
      managed.disabled=true;
      try {
        const fleet=await fleetCall("snapshot",{});
        if(managed.isConnected && popup.open) {
          const fresh=new Map(fleet.devices.map(d=>[d.id,d]));
          if(devices.some(d=>!fresh.has(d.id))) throw Error("Device selection changed. Refresh and retry.");
          prepareManagedOTA(fleet,devices.map(d=>fresh.get(d.id)));
        }
      } catch(e) {if(managed.isConnected){$("#fleet-form .error").textContent=e.message;managed.disabled=false;}}
    };
    const migration=$("#prepare-migration");
    if(migration) migration.onclick=async()=>{
      migration.disabled=true;
      try {
        const fleet=await fleetCall("snapshot",{});
        if(migration.isConnected && popup.open) prepareMigrationOTA(fleet,devices);
      } catch(e) {
        if(migration.isConnected) {$("#fleet-form .error").textContent=e.message;migration.disabled=false;}
      }
    };
    const common = $("#prepare-shared");
    if (common) common.onclick = async () => {
      common.disabled=true;
      try {
        const fleet=await fleetCall("snapshot",{});
        if (common.isConnected && popup.open) prepareSharedOTA(fleet,devices);
      } catch(e) {
        if (common.isConnected) {$("#fleet-form .error").textContent=e.message;common.disabled=false;}
      }
    };
    const prepare = $("#prepare-ota");
    if (prepare) prepare.onclick = async () => {
      prepare.disabled = true;
      try {
        const fleet = await fleetCall("snapshot", {});
        if (prepare.isConnected && popup.open) {
          if (devices.length === 1) uploadOTA(fleet, devices[0]);
          else prepareBulkOTA(fleet, devices);
        }
      } catch (e) {
        if (prepare.isConnected) { $("#fleet-form .error").textContent = e.message; prepare.disabled = false; }
      }
    };
  };
  type.onchange();
}
function fleetTable(
  panel,
  {
    title,
    description,
    tools = "",
    columns,
    rows,
    render,
    status,
    filters = [],
    search,
    operate,
    bulk = false,
    rowFilter = () => true,
  },
) {
  const selected = new Set();
  let current = 0,
    visible = [];
  const size = 25;
  const eligibleDevice = (d) =>
    !d.revoked && !d.pending && (!d.firebase || d.vitals?.ota);
  const oldQuery = panel.querySelector("input[type=search]")?.value || "";
  const oldFilter = panel.querySelector("select")?.value || "";
  panel.innerHTML = `<div class="card registry"><div class="line"><h2>${title}</h2><div class="cluster">${tools}</div></div><p>${description}</p>
 <div class="cluster filters"><input type="search" aria-label="Search ${title}" placeholder="Search ${title.toLowerCase()}">${filters.length ? `<select aria-label="Filter status"><option value="">All statuses</option>${filters.map((x) => `<option>${x}</option>`).join("")}</select>` : ""}${bulk ? '<button id="bulk" class="button button--primary button--sm" disabled>Push update</button>' : ""}</div>
 <div class="data-table-wrap"><table class="data-table" aria-label="${title}"><thead><tr>${bulk ? '<th><input type="checkbox" aria-label="Select all filtered devices"></th>' : ""}${columns.map((c) => `<th>${c}</th>`).join("")}</tr></thead><tbody></tbody></table></div><div class="line pager"><button class="smallbtn" data-op="prev">Previous</button><span class="meta"></span><button class="smallbtn" data-op="next">Next</button></div></div>`;
  const query = panel.querySelector("input[type=search]"),
    filter = panel.querySelector("select"),
    all = panel.querySelector("th input");
  query.value = oldQuery;
  if (filter) filter.value = oldFilter;
  const cellList = panel.querySelector("tbody");
  function paint() {
    const q = query.value.trim().toLowerCase();
    visible = rows.filter(
      (r) =>
        rowFilter(r) &&
        (!filter?.value || status(r) === filter.value) &&
        search(r).toLowerCase().includes(q),
    );
    const start = current * size;
    cellList.innerHTML =
      visible
        .slice(start, start + size)
        .map(
          (r, i) =>
            `<tr data-row="${start + i}">${bulk ? `<td><input type="checkbox" aria-label="Select ${esc(r.id)}" ${eligibleDevice(r) ? "" : "disabled"} ${selected.has(r) ? "checked" : ""}></td>` : ""}${render(
              r,
            )
              .map((c, k) => `<td data-label="${columns[k]}">${c}</td>`)
              .join("")}</tr>`,
        )
        .join("") ||
      `<tr><td colspan="${columns.length + (bulk ? 1 : 0)}">No matching records.</td></tr>`;
    panel.querySelector(".pager span").textContent =
      `${visible.length ? start + 1 : 0}–${Math.min(start + size, visible.length)} of ${visible.length}`;
    panel.querySelector("[data-op=prev]").disabled = current === 0;
    panel.querySelector("[data-op=next]").disabled =
      start + size >= visible.length;
    if (bulk) {
      const eligible = visible.filter(eligibleDevice);
      all.disabled = !eligible.length;
      all.checked = !!eligible.length && eligible.every((r) => selected.has(r));
      all.indeterminate = !all.checked && eligible.some((r) => selected.has(r));
      $("#bulk").disabled = !selected.size;
      $("#bulk").textContent = `Push update (${selected.size})`;
    }
  }
  query.oninput = () => {
    current = 0;
    selected.clear();
    paint();
  };
  if (filter) filter.onchange = query.oninput;
  panel.addEventListener("advisory-filter-change", query.oninput, { signal: request.signal });
  if (bulk) {
    all.onchange = () => {
      for (const r of visible)
        if (eligibleDevice(r))
          all.checked ? selected.add(r) : selected.delete(r);
      paint();
    };
    cellList.onchange = (e) => {
      const row = visible[e.target.closest("tr").dataset.row];
      e.target.checked ? selected.add(row) : selected.delete(row);
      paint();
    };
    $("#bulk").onclick = () => rollout([...selected]);
  }
  panel.onclick = (e) => {
    const op = e.target.closest("button")?.dataset.op;
    if (!op) return;
    if (op === "prev" || op === "next") {
      current += op === "prev" ? -1 : 1;
      paint();
      query.focus();
      return;
    }
    operate(op, visible[e.target.closest("tr")?.dataset.row]);
  };
  paint();
}
// The header, Wi-Fi password and token never leave the browser. Fetch the
// enrollment fingerprint before allowing the operator to select a local file.
async function checkSetup(d) {
  openPanel(`Check setup · ${esc(d.id)}`, `<p>Reading enrollment…</p>`);
  const pending = popup.querySelector("p");
  try {
    const info = await fleetCall("setup_check", { device: d.id });
    if (!pending.isConnected || !popup.open) return;
    if (!crypto.subtle)
      throw Error("Open Admin over HTTPS to compare your header locally.");
    pending.textContent =
      "Select the arduino_secrets.h beside the sketch you flashed. This comparison runs locally. No file, password or device token is uploaded. It cannot read the board itself.";
    pending.insertAdjacentHTML(
      "afterend",
      '<label>Arduino header<input type="file" accept=".h" id="setup-header"></label><p role="status" id="setup-result"></p>',
    );
    const input = popup.querySelector("#setup-header"),
      result = popup.querySelector("#setup-result");
    input.onchange = async () => {
      const file = input.files[0];
      if (!file) return;
      input.disabled = true;
      result.textContent = "Checking…";
      try {
        if (file.size > 65536)
          throw Error("Select a header smaller than 64 KiB.");
        const header = await file.text();
        const defs = new Map();
        for (const line of header.split(/\r?\n/)) {
          const m = line.match(
            /^\s*#\s*define\s+(ASTRA_DEVICE_ID|ASTRA_DEVICE_TOKEN|ASTRA_FIREBASE_PING_HOST)\b(.*)$/,
          );
          if (!m) continue;
          const value = m[2].match(/^\s*"([^"\\]*)"\s*(?:\/\/.*)?$/);
          if (!value || defs.has(m[1]))
            throw Error(`Use one quoted definition of ${m[1]} in the header.`);
          defs.set(m[1], value[1]);
        }
        if (defs.get("ASTRA_DEVICE_ID") !== d.id)
          throw Error(
            `Device ID mismatch. Set ASTRA_DEVICE_ID to ${d.id} and use its own enrollment token.`,
          );
        const token = defs.get("ASTRA_DEVICE_TOKEN") || "";
        if (/^[a-f0-9]{64}$/i.test(token))
          throw Error(
            "This looks like a database hash. Use the original one-time token instead.",
          );
        if (!/^[A-Za-z0-9_-]{43}$/.test(token))
          throw Error(
            "Missing or malformed token. Use the original 43-character token without spaces.",
          );
        const sha = async (text) =>
          Array.from(
            new Uint8Array(
              await crypto.subtle.digest(
                "SHA-256",
                new TextEncoder().encode(text),
              ),
            ),
            (b) => b.toString(16).padStart(2, "0"),
          ).join("");
        if (
          (await sha(`astra-setup-v1:${d.id}:${await sha(token)}`)) !==
          info.fingerprint
        )
          throw Error(
            "Token mismatch. Use the token issued for this exact ID, not another enrollment.",
          );
        if ((defs.get("ASTRA_FIREBASE_PING_HOST") ?? null) !== info.ping_host)
          throw Error(
            info.ping_host
              ? `Token matches. Set ASTRA_FIREBASE_PING_HOST to ${info.ping_host}.`
              : "Token matches. Remove ASTRA_FIREBASE_PING_HOST entirely for this Core enrollment.",
          );
        result.textContent =
          "ID, token and channel match. If the board still cannot check in, check the flashed sketch and Serial Monitor for " +
          (info.ping_host
            ? "[FIREBASE] Fleet ping"
            : "[WIFI] Snapshot response") +
          ".";
      } catch (error) {
        result.textContent = error.message;
      } finally {
        input.value = "";
        input.disabled = false;
      }
    };
  } catch (error) {
    pending.textContent = error.message;
  }
}
async function loadPlatform() {
  const name = active,
    signal = request.signal;
  const [f, users, overview] = await Promise.all([
    fleetCall("snapshot", {
      connectivity: ["overview", "devices", "farms", "telemetry"].includes(
        name,
      ),
    }),
    directory().catch((e) => ({ error: e.message })),
    name === "overview" ? api("/api/admin/overview") : null,
  ]);
  if (signal.aborted) return;
  f.directoryError = users.error;
  f.users = users.error ? [] : users;
  const accounts = new Map(
      f.users.map((u) => [u.id, u.email || u.phone || u.id]),
    ),
    farms = new Map(f.farms.map((r) => [r.id, r]));
  const owner = (id) => accounts.get(id) || id;
  const accountChoices = () => choices("owner", "Account", [...accounts]);
  const farmFor = (d) =>
    farms.get(d.farm) || { name: d.farm, owner: "Unknown" };
  const subtitle = (a, b) => `${esc(a)}<div class="identifier">${esc(b)}</div>`;
  const panel = $("#tab-" + name);
  const table = (options) => fleetTable(panel, options);
  const status = (d) => deviceStatus(d, f.now);
  const assist = (user, ticket) =>
    fleetForm(
      "Help & support",
      `${user ? `<p>${esc(owner(user))}</p>` : accountChoices()}${ticket ? `<p>${esc(ticket.topic)}</p>` : inputField("topic", "Topic", 'maxlength="240"')}<label>Instructions<textarea name="message" rows="5" required maxlength="1000"></textarea></label><p>Delivered to the user’s Help & support inbox. Do not ask for passwords or device tokens.</p>`,
      "Send guidance",
      (p) =>
        fleetCall("assist", {
          ...p,
          owner: user || p.owner,
          ticket: ticket?.id,
        }),
    );
  const showFarm = (r) =>
    openPanel(
      esc(r.name),
      `<p>${esc(owner(r.owner))} · ${esc(r.district)} · ${esc(r.crop)}</p><h3>Devices</h3>${
        f.devices
          .filter((d) => d.farm === r.id)
          .map(
            (d) =>
              `<div class="list-row">${esc(d.id)} ${badge(status(d))} ${source(d, f.now)}</div>`,
          )
          .join("") || "<p>No devices.</p>"
      }<h3>Advisories</h3>${
        f.advice
          .filter((a) => a.farm === r.id)
          .map(
            (a) =>
              `<div class="list-row">${esc(a.message)} ${badge(a.response || "Pending")}</div>`,
          )
          .join("") || "<p>No advisories.</p>"
      }`,
    );
  const enroll = (farm) =>
    f.enrollment_storage === null
      ? openPanel(
          "Persistent storage required",
          "<p>To keep devices after Render restarts, configure the private Firebase fleet database or mount a persistent disk and set ASTRA_FLEET_DB. No token was created.</p>",
        )
      : fleetForm(
          "Enroll device",
          `${f.firebase_ping ? '<label>Check-in channel<select name="channel"><option value="firebase">Firebase · telemetry + optional Core OTA</option><option value="core">Core · Render check-ins and remote updates</option></select></label>' : "<p>Core check-ins only.</p>"}${
            farm
              ? `<p>${esc(farm.name)}</p>`
              : choices(
                  "farm",
                  "Farm",
                  f.farms.map((r) => [r.id, `${r.name} · ${owner(r.owner)}`]),
                )
          }${inputField("device", "Unique device ID", 'maxlength="64" pattern="[A-Za-z0-9_\\-]+" placeholder="ASTRA-R4-0128"')}<label>Board<select name="model"><option>UNO R4 WiFi</option><option>ESP32</option></select></label><p>Registry: ${esc(f.enrollment_storage || "Preview")}. Enrollment starts immediately and does not expire when offline.</p>`,
          "Enroll device",
          (p) => fleetCall("enroll", { ...p, farm: farm?.id || p.farm }),
        );
  if (name === "overview") {
    platformIntro(f);
    notifications(overview, f);
    const online = f.devices.filter((d) => status(d) === "Online").length,
      enrolled = f.devices.filter((d) => !d.revoked).length;
    panel.innerHTML = `<div class="stats">${metric("Accounts", users.error ? "—" : f.users.length)}${metric("Farms", f.farms.length)}${metric("Online devices", `${online} / ${enrolled}`)}${metric("Crop advisories", f.advice.length)}</div>
 <div class="grid-2"><article class="tile"><div class="label">01 / Connectivity</div><div class="line"><h2>Device fleet</h2><button class="link" data-tab="devices">Manage devices ↗</button></div>
 <div class="donut-layout"><div class="donut-wrap"><div class="donut" style="--pct:${enrolled ? (online / enrolled) * 100 : 0}%"></div><div class="donut-center"><strong>${online}</strong><small>ONLINE</small></div></div><div class="key">${["Online", "Offline", "Awaiting check-in"].map((s) => `<div class="key-row"><i></i>${s}<b>${f.devices.filter((d) => status(d) === s).length}</b></div>`).join("")}</div></div></article>
 <article class="tile"><div class="label">02 / Crop insights</div><div class="line"><h2>Crop advisories</h2><button class="link" data-tab="advisories">Review advisories ↗</button></div><p>${f.advice.length} advisories recorded by Core.</p></article></div>
 <div class="card"><h2>Fleet audit log</h2><p>Latest 500 events · enrollment, updates and assistance</p><div class="data-table-wrap"><table class="data-table"><thead><tr><th>Event</th><th>Subject</th><th>Details</th><th>Time</th></tr></thead><tbody>${f.audit.map((r) => `<tr><td>${esc(r.event)}</td><td>${esc(r.subject)}</td><td>${esc(r.detail)}</td><td>${when(r.ts)}</td></tr>`).join("") || '<tr><td colspan="4">No fleet events recorded.</td></tr>'}</tbody></table></div></div>`;
  }
  if (name === "users")
    table({
      title: "Accounts",
      description: "Search all synced accounts by email, phone or user ID.",
      columns: [
        "Account",
        "Last sign-in",
        "Created",
        "Email",
        "Access",
        "Actions",
      ],
      filters: ["Active", "Banned", "Unverified"],
      rows: f.users,
      search: (u) => `${u.email} ${u.id} ${u.phone}`,
      status: (u) =>
        banned(u) ? "Banned" : u.email_confirmed_at ? "Active" : "Unverified",
      render: (u) => [
        subtitle(owner(u.id), u.id),
        fmtDate(u.last_sign_in_at),
        fmtDate(u.created_at),
        badge(u.email_confirmed_at ? "Verified" : "Unverified"),
        badge(banned(u) ? "Banned" : "Active"),
        actionButton("details", "Details") +
          actionButton("assist", "Assist") +
          actionButton("edit", "Edit"),
      ],
      operate: (op, u) => {
        if (op === "assist") return assist(u.id);
        if (op === "edit") return userAction(u, "edit");
        openPanel(
          esc(owner(u.id)),
          `<p>${esc(u.id)}</p><h3>Farms</h3>${
            f.farms
              .filter((r) => r.owner === u.id)
              .map(
                (r) =>
                  `<div class="list-row">${esc(r.name)} · ${f.devices.filter((d) => d.farm === r.id && !d.revoked).length} devices</div>`,
              )
              .join("") || "<p>No farms.</p>"
          }<div class="cluster">${actionButton("reset", "Send recovery email")}${actionButton("delete", "Delete account", "danger")}</div>`,
        );
        popup.querySelectorAll("[data-op]").forEach(
          (b) =>
            (b.onclick = () => {
              popup.close();
              userAction(u, b.dataset.op);
            }),
        );
      },
    });
  if (name === "farms")
    table({
      title: "Farm directory",
      description:
        "Registered farms and account-linked Core workflows. Import existing synced workflows once; new sign-ins sync automatically.",
      tools:
        actionButton("import", "Import workflows") +
        actionButton("farm", "Register farm", "primary"),
      columns: [
        "Farm",
        "Account",
        "District",
        "Area (ha)",
        "Crop",
        "Devices",
        "Actions",
      ],
      rows: f.farms,
      search: (r) =>
        `${r.name} ${r.id} ${owner(r.owner)} ${r.district} ${r.crop}`,
      render: (r) => [
        subtitle(r.name, r.id),
        esc(owner(r.owner)),
        esc(r.district),
        esc(r.area),
        esc(r.crop),
        f.devices.filter((d) => d.farm === r.id && !d.revoked).length,
        actionButton("details", "Details") +
          actionButton("enroll", "Enroll device") +
          actionButton("remove-farm", "Remove farm", "danger"),
      ],
      operate: (op, r) => {
        if (op === "details") return showFarm(r);
        if (op === "enroll") return enroll(r);
        if (op === "remove-farm") {
          const count = f.devices.filter(
            (d) => d.farm === r.id && !d.revoked,
          ).length;
          return fleetForm(
            "Remove entire farm?",
            `<p><strong>${esc(r.name)}</strong> · ${esc(owner(r.owner))}<br>${esc(r.id)}</p>
             <p>This removes the farm from active views, revokes all <strong>${count}</strong> enrolled devices and cancels pending updates. It does not stop equipment already running.</p>
             <p>The farmer’s account, support tickets and historical records are retained. Automatic sync will not recreate this farm. This cannot be undone in the portal.</p>
             <label>Type <strong>${esc(r.name)}</strong> to confirm<input name="confirm" required autocomplete="off" maxlength="100"></label>`,
            "Remove farm",
            async ({ confirm }) => {
              const result = await fleetCall("remove_farm", {
                farm: r.id,
                count,
                confirm,
              });
              if ($("#research-farm")?.value === r.id)
                $("#research-farm").value = "";
              return result;
            },
            true,
          );
        }
        if (op === "import")
          return fleetForm(
            "Import workflows",
            "<p>Create missing primary farms from Supabase soilsense_workflows. Existing farms will not be overwritten.</p>",
            "Import",
            () => fleetCall("import"),
          );
        fleetForm(
          "Register farm",
          accountChoices() +
            inputField("name", "Farm name") +
            inputField("district", "District") +
            inputField("crop", "Crop") +
            inputField("area", "Area (ha)", 'type="number" min="0" step="any"'),
          "Register farm",
          (p) => fleetCall("farm", p),
        );
      },
    });
  if (name === "telemetry") telemetry(panel, f, farmFor, owner);
  if (name === "devices") {
    const pending = new Set(
      f.jobs
        .filter((j) => pendingStates.includes(j.status))
        .map((j) => j.device),
    );
    f.devices.forEach((d) => (d.pending = pending.has(d.id)));
    table({
      title: "Device fleet",
      description: `Registration lasts until de-enrollment or farm removal. After 12 minutes without a report, only the status changes to Offline. Registry: ${esc(f.enrollment_storage || (preview ? "Preview" : "Persistent storage required"))}.`,
      tools:
        actionButton("all-devices", "Show all") +
        actionButton("bulk-build", "Bulk firmware update", "primary") +
        actionButton("enroll", "Enroll device", "primary"),
      columns: [
        "Device",
        "Farm / owner",
        "Connectivity",
        "Enrolled",
        "Mode",
        "Firmware",
        "Last seen",
        "Actions",
      ],
      bulk: true,
      rows: f.devices,
      filters: ["Online", "Offline", "Awaiting check-in", "De-enrolled"],
      status,
      search: (d) =>
        `${d.id} ${d.model} ${d.mode} ${d.firmware} ${farmFor(d).name} ${owner(farmFor(d).owner)}`,
      render: (d) => [
        subtitle(d.id, `${d.model} · ${d.firebase ? "Firebase" : "Core"}`),
        subtitle(farmFor(d).name, owner(farmFor(d).owner)),
        badge(status(d)) +
          (d.revoked ? "" : connectionDetail(d, f.archive_available, f.now)),
        subtitle(
          when(d.enrolled),
          d.backed_up ? "Firebase registered" : "Local registry",
        ),
        esc(d.mode),
        subtitle(d.firmware || "—", "OTA: " + otaStatus(d)) +
          (!d.revoked ? `<br><small>Credentials: ${d.wifi_sync_revision && d.wifi_sync_key_present ? `stored · revision ${esc(d.wifi_sync_revision)}` : "not synced"}${f.wifi_sync_enabled ? "" : " · vault not configured"}</small>` : ""),
        when(lastActivity(d)),
        actionButton("vitals", "Vitals") +
          (!preview && !d.revoked
            ? actionButton("setup-check", "Check setup") + actionButton("show-token", "View token")
            : "") +
          (!d.revoked
            ? (d.pending
                ? actionButton("pending", "Pending")
                : actionButton("update", "Update")) +
              (!d.pending ? actionButton("upload-ota", "Upload OTA") + (d.model === "UNO R4 WiFi" ? actionButton("build-ota", "Build from sketch") : "") : "") +
              actionButton("revoke", "De-enroll", "danger")
            : ""),
      ],
      operate: (op, d) => {
        if (op === "all-devices") {
          const query = panel.querySelector("input[type=search]");
          panel.querySelector("select").value = query.value = "";
          query.oninput();
          return;
        }
        if (op === "bulk-build") return prepareManagedOTA(f, f.devices.filter(d=>!d.revoked && d.model==="UNO R4 WiFi"), {selectAll:false});
        if (op === "enroll")
          return f.farms.length
            ? enroll()
            : openPanel(
                "Register a farm first",
                '<button class="link" data-tab="farms" onclick="this.closest(\'dialog\').close()">Open farm directory ↗</button>',
              );
        if (op === "setup-check") return checkSetup(d);
        if (op === "show-token") return revealDeviceToken(d);
        if (op === "vitals") {
          openPanel(
            esc(d.id),
            (!d.revoked ? actionButton("board", "Open telemetry ↗") : "") +
              deviceVitals(d, f.now) +
              actionButton("history", "Recent check-ins"),
          );
          if (!d.revoked)
            popup.querySelector("[data-op=board]").onclick = () => {
              $("#tab-telemetry").replaceChildren();
              selectedNode = d.id;
              popup.close();
              go("telemetry");
            };
          const button = popup.querySelector("[data-op=history]");
          button.onclick = async () => {
            button.disabled = true;
            try {
              const { samples } = await fleetCall("history", { device: d.id });
              if (!button.isConnected || !popup.open) return;
              const keys = sampleKeys;
              openPanel(
                esc(d.id) + " · Check-ins",
                `<p>${samples.length} of up to 288 retained readings. Export includes sensor validity flags.</p>${samples.length ? actionButton("csv", "Download vitals CSV") : ""}<div class="data-table-wrap"><table class="data-table"><thead><tr><th>Time</th><th>Mode</th><th>Moisture %</th><th>Wi-Fi dBm</th></tr></thead><tbody>${samples.map((r) => `<tr><td>${when(r.seen)}</td><td>${esc(r.mode)}</td><td>${esc(r.moisture_pct)}</td><td>${esc(r.rssi)}</td></tr>`).join("")}</tbody></table></div>`,
              );
              if (samples.length)
                popup.querySelector("[data-op=csv]").onclick = () =>
                  download(d.id, samples, keys);
            } catch (error) {
              button.textContent = error.message;
              button.disabled = false;
            }
          };
          return;
        }
        if (op === "pending") {
          const job = f.jobs.find(
            (j) => j.device === d.id && pendingStates.includes(j.status),
          );
          return openPanel(
            esc(d.id),
            `<p>${esc(job.kind)} → ${esc(job.target)} · ${esc(job.status)}</p><p>Batch ${esc(job.batch)} · ${when(job.updated)}</p>`,
          );
        }
        if (op === "upload-ota") return uploadOTA(f, d);
        if (op === "build-ota") return prepareManagedOTA(f, [d]);
        if (op === "update") return rollout([d]);
        fleetForm(
          "De-enroll device",
          `<p>Revoke the fleet credential and cancel pending updates for ${esc(d.id)}. This does not stop local operation or erase history.</p>${inputField("reason", "Reason", 'maxlength="240"')}${inputField("confirm", "Type " + esc(d.id) + " to confirm")}`,
          "De-enroll",
          (p) => {
            if (p.confirm !== d.id) throw Error("Device ID does not match.");
            return fleetCall("revoke", { device: d.id, reason: p.reason });
          },
          true,
        );
      },
    });
  }
  if (name === "updates")
    table({
      title: "Update history",
      description:
        "OTA: Queued waits for a Wi-Fi poll. Paused prevents new offers until resumed. Offered means a download ticket was issued. Received means the download was requested. Applied requires the board to report the target version.",
      tools:
        actionButton("upload-ota", "Prepare OTA", "primary") +
        actionButton("bulk-build", "Bulk firmware update", "primary") +
        (f.managed_builder_mode === 'durable' ? actionButton("recover-builds", "Recover builds") : "") +
        actionButton("devices", "Select devices"),
      columns: [
        "Device",
        "Batch",
        "Type",
        "Target",
        "Delivery",
        "Updated",
        "Actions",
      ],
      rows: f.jobs,
      filters: [...pendingStates, "Applied", "Failed", "Cancelled"],
      status: (j) => j.status,
      search: (j) =>
        `${j.batch} ${j.device} ${j.target} ${j.kind} ${j.ota_error || ""}`,
      render: (j) => [
        esc(j.device),
        esc(j.batch),
        esc(j.kind),
        esc(j.target),
        badge(j.status) +
          (j.ota_error ? `<br><small>${esc(j.ota_error)}</small>` : ""),
        when(j.updated),
        actionButton("detail", "Details") +
          (j.kind === "OTA" && j.status === "Queued" ? actionButton("pause-ota", "Pause") : "") +
          (j.kind === "OTA" && j.status === "Paused" ? actionButton("resume-ota", "Resume") : "") +
          (j.kind === "OTA" ? actionButton("ota-report", "Report") : "") +
          (j.kind === "OTA" && j.status === "Failed"
            ? actionButton("retry-ota", "Reattempt")
            : "") +
          (j.status === "Queued" ||
          (j.kind === "OTA" && ["Paused", "Offered"].includes(j.status)) ||
          (j.kind === "Firmware" && pendingStates.includes(j.status))
            ? actionButton("cancel", "Cancel", "danger")
            : ""),
      ],
      operate: (op, j) => {
        if (op === "studio") return openOTAStudio(f);
        if (op === "upload-ota") return uploadOTA(f);
        if (op === "bulk-build") return prepareManagedOTA(f, f.devices.filter(d=>!d.revoked && d.model==="UNO R4 WiFi"), {selectAll:false});
        if (op === "recover-builds") return recoverDurableBuilds(f);
        if (op === "devices") return go("devices");
        if (op === "pause-ota" || op === "resume-ota") {
          const pausing = op === "pause-ota";
          return fleetForm(pausing ? "Pause OTA delivery?" : "Resume OTA delivery?",
            `<p>${pausing ? 'Pausing prevents a queued update from being offered. It cannot stop an update that has already been offered or downloaded.' : 'The update may be offered at the next eligible device check-in.'}</p><p>${esc(j.device)} · ${esc(j.target)}</p>`,
            pausing ? "Pause delivery" : "Resume delivery",
            () => fleetCall(pausing ? "pause_ota" : "resume_ota", {job: j.id}));
        }
        if (op === "ota-report") return showOtaReport(j.batch);
        if (op === "retry-ota")
          return fleetForm(
            "Reattempt OTA?",
            `<p>Reattempt ${esc(j.target)} on ${esc(j.device)} using the same verified release. Confirm the board is not flashing, check its actual running version, and keep USB recovery available. This creates a new delivery in the same batch; it does not resume the old one. A previously frozen report remains unchanged.</p>${inputField("confirm", "Type INSTALL to authorize", 'pattern="INSTALL"')}`,
            "Authorize reattempt",
            ({ confirm }) => fleetCallWithWifiApproval("retry_ota", { job: j.id, confirm }),
            true,
          );
        if (op === "detail") return showDeliveryDetails(j);
        fleetForm(
          "Cancel update",
          `<p>Cancel ${esc(j.target)} for ${esc(j.device)} only? This stops further offers; it cannot recall a manifest already delivered or undo an installation.</p>`,
          "Cancel update",
          () => fleetCall("cancel", { job: j.id }),
          true,
        );
      },
    });
  if (name === "advisories") {
    let selectedFarm = "", selectedDevice = "";
    table({
      title: "Crop advisories",
      description:
        "Advice recorded by the signed-in Core app is farm-level; individual devices are not recorded with these advisories.",
      columns: [
        "Farm / owner",
        "Crop",
        "Advice given",
        "Issued",
      ],
      rows: f.advice,
      rowFilter: (r) => !selectedFarm || r.farm === selectedFarm,
      search: (r) =>
        `${r.message} ${r.crop} ${farmFor(r).name} ${owner(farmFor(r).owner)}`,
      render: (r) => [
        subtitle(farmFor(r).name, owner(farmFor(r).owner)),
        esc(r.crop),
        `<div class="message">${esc(r.message)}</div>`,
        when(r.issued),
      ],
    });
    panel.insertAdjacentHTML("afterbegin", `<section class="card" id="advisory-selection">
      <h2>Choose farm and device</h2>
      <div class="cluster filters"><label>Farm <select data-advice-farm><option value="">All farms</option>${f.farms.map(r => `<option value="${esc(r.id)}">${esc(r.name)} · ${esc(owner(r.owner))}</option>`).join("")}</select></label>
      <label>Device <select data-advice-device><option value="">All devices</option></select></label>
      <button type="button" class="smallbtn" data-advice-download>Download advisories PDF</button></div>
      <p data-advice-error role="alert" class="error"></p>
      <p>Device selection filters the currently loaded Firebase history page by reported node ID. Core advisories are recorded per farm, not per device; selecting a device does not filter or attribute those advisories. Older entries without a node ID remain unassigned.</p>
    </section>`);
    const farmSelect = panel.querySelector('[data-advice-farm]');
    const deviceSelect = panel.querySelector('[data-advice-device]');
    function updateDevices() {
      const devices = f.devices.filter(d => !d.revoked && (!selectedFarm || d.farm === selectedFarm));
      deviceSelect.innerHTML = '<option value="">All devices</option>' + devices.map(d => `<option value="${esc(d.id)}">${esc(d.id)}</option>`).join('');
      selectedDevice = '';
    }
    farmSelect.onchange = () => {
      selectedFarm = farmSelect.value;
      updateDevices();
      panel.dispatchEvent(new Event('advisory-filter-change'));
    };
    deviceSelect.onchange = () => {
      selectedDevice = deviceSelect.value;
      panel.dispatchEvent(new Event('advisory-filter-change'));
    };
    updateDevices();
    panel.querySelector('[data-advice-download]').onclick = async (event) => {
      const button = event.currentTarget, error = panel.querySelector('[data-advice-error]');
      button.disabled = true; error.textContent = '';
      try {
        const response = await fetch('/api/admin/advisory-report-pdf', {
          method: 'POST', redirect: 'error',
          headers: {'Content-Type': 'application/json', 'X-Admin-Token': session.getItem(TOKEN_KEY)},
          body: JSON.stringify({farm: selectedFarm, device: selectedDevice})
        });
        if (!response.ok) throw Error((await response.json().catch(() => ({}))).error || 'Report download failed.');
        const url = URL.createObjectURL(await response.blob()), a = document.createElement('a');
        a.href = url; a.download = 'astra-crop-advisories.pdf'; a.click();
        setTimeout(() => URL.revokeObjectURL(url), 10000);
      } catch (e) { error.textContent = e.message; }
      finally { button.disabled = false; }
    };
    panel.insertAdjacentHTML("beforeend", `<section class="card" id="firebase-decisions-card">
      <div class="line"><h2>Firebase decision history</h2><div class="cluster"><button type="button" class="smallbtn" data-archive-newest>Newest</button><button type="button" class="smallbtn" data-archive-older>Older</button></div></div>
      <p>Read directly from the UNO and Core decision log. Reported device IDs and actions are unverified. Farm filtering uses current device assignments, not historical proof; these records are not authenticated crop-advisory responses. Filters apply to the loaded page only.</p>
      <div class="data-table-wrap" data-archive-rows aria-live="polite">Checking Firebase decisions…</div></section>`);
    void mountFirebaseDecisions(panel.querySelector('#firebase-decisions-card'), signal, { panel, devices: f.devices, selection: () => ({ farm: selectedFarm, device: selectedDevice }) });
  }
  if (name === "support")
    table({
      title: "Help & support",
      description:
        "Reply to users and track each request. Closing a ticket does not remove an account or de-enroll a device.",
      tools: actionButton("assist", "Send guidance", "primary"),
      columns: [
        "Ticket / account",
        "Category",
        "Farm / device",
        "Request",
        "Status",
        "Updated",
        "Conversation",
      ],
      rows: f.support,
      filters: [
        "Open",
        "In progress",
        "Resolved",
        "Closed",
        "Requested",
        "Sent",
        "Acknowledged",
      ],
      status: (t) => t.status,
      search: (t) =>
        `${t.id} ${owner(t.owner)} ${t.category} ${farms.get(t.farm)?.name} ${t.device} ${t.topic} ${t.message}`,
      render: (t) => [
        subtitle(owner(t.owner), t.id),
        esc(t.category || "Setup assistance"),
        subtitle(farms.get(t.farm)?.name || "—", t.device || ""),
        `<div class="message">${esc(t.topic)}</div>`,
        badge(t.status),
        when(t.updated),
        actionButton(
          "reply",
          t.status === "Closed" ? "History" : "View & reply",
        ),
      ],
      operate: (op, t) => {
        if (op === "assist") return assist();
        const thread = `<p>${esc(owner(t.owner))} · ${esc(t.id)}</p><p>${esc(t.category || "Setup assistance")} · ${esc(t.device || t.farm || "Account")}</p><h3>${esc(t.topic)}</h3><div class="ticket-history">${(t.history || []).map((r) => `<article><strong>${esc(r.author)} · ${esc(r.status)}</strong><div class="meta">${when(r.ts)}</div><p>${esc(r.body)}</p></article>`).join("") || esc(t.message || "")}</div>`;
        if (t.status === "Closed") return openPanel("Ticket history", thread);
        fleetForm(
          "Support ticket",
          thread +
            `<label>Reply or resolution note<textarea name="message" rows="4" required maxlength="1500"></textarea></label><label>Next status<select name="status"><option>In progress</option><option>Resolved</option><option>Closed</option><option>Open</option></select></label><p>This sends a message only. Never request credentials.</p>`,
          "Send reply",
          (p) => fleetCall("ticket", { ...p, ticket: t.id }),
        );
      },
    });
  if (["overview", "devices"].includes(name))
    panel.insertAdjacentHTML(
      "afterbegin",
      activitySummary(f.devices, f.archive_available, f.now, f.archive_error),
    );
  if (f.firebase && ["devices", "overview", "telemetry"].includes(name))
    panel.insertAdjacentHTML("afterbegin", pingSummary(f.firebase));
  if (users.error)
    panel.insertAdjacentHTML(
      "afterbegin",
      `<div class="notice notice--warning">Account directory unavailable: ${esc(users.error)}</div>`,
    );
}

// Firmware reporting is independent of the shared analysis session. Missing
// channels stay empty, including the fallback constants sent by 09.ino.
const nodeChannels = [
  ["moisture_pct", "Soil moisture", "% VWC", "EKF"],
  ["soil_temp_c", "Soil temperature", "°C", "DS18B20", "soil_ok"],
  ["air_temp_c", "Air temperature", "°C", "DHT", "air_ok"],
  ["humidity_pct", "Humidity", "% RH", "DHT", "humidity_ok"],
  ["ec_uscm", "Conductivity", "µS/cm", "EC probe"],
  ["light_lux", "Illuminance", "lux", "BH1750", "light_ok"],
];
const nodeFields = [
  "ec_adc",
  "ec_v",
  "adc_raw",
  "adc_dry",
  "adc_wet",
  "snapshot_ms",
  "ble_ms",
  "ble_ready",
  "ble_connected",
  "humidity_ok",
  "relay_elapsed_s",
  "relay_limit_s",
  "buffer_max",
  "crop_id",
  "vwc_low",
  "vwc_high",
  "ec_limit",
  "temp_low",
  "temp_high",
];
const sampleKeys = [
  "seen",
  "firmware",
  "mode",
  "moisture_pct",
  "soil_temp_c",
  "air_temp_c",
  "humidity_pct",
  "ec_uscm",
  "light_lux",
  "rssi",
  "uptime_s",
  "profile",
  "relay",
  "soil_ok",
  "air_ok",
  "light_ok",
  "diagnostics",
  "buffer",
  "free_heap",
  "battery_pct",
  ...nodeFields,
];
const channelOk = (v, k) =>
  !k || (k === "humidity_ok" ? (v.humidity_ok ?? v.air_ok) : v[k]) !== false;
let selectedNode = "";
function sensorCards(samples, vitals) {
  return nodeChannels
    .map(([key, label, unit, source, flag]) => {
      const valid = (v) => channelOk(v, flag) && Number.isFinite(v[key]);
      const low = Math.min(...samples.filter(valid).map((v) => v[key]));
      const high = Math.max(...samples.filter(valid).map((v) => v[key]));
      const latest = samples.at(-1)?.seen,
        span = latest - samples[0]?.seen;
      let stroke = "",
        previous = null;
      for (const v of samples) {
        if (!valid(v) || !span) {
          previous = null;
          continue;
        }
        const x = 2 + 236 * (1 - (latest - v.seen) / span),
          y = high === low ? 30 : 53 - (46 * (v[key] - low)) / (high - low);
        stroke += `${previous && v.seen - previous <= (vitals.snapshot_ms || 300000) * 0.002 ? "L" : "M"}${x.toFixed(2)} ${y.toFixed(2)} `;
        previous = v.seen;
      }
      const value = valid(vitals)
        ? `${vitals[key].toLocaleString(undefined, { maximumFractionDigits: 2 })} <small>${unit}</small>`
        : channelOk(vitals, flag)
          ? "—"
          : "Fallback";
      return `<article class="card channel"><div class="line"><span>${label}</span><span class="eyebrow">${source}</span></div><div class="reading-number">${value}</div>${stroke.includes("L") ? `<svg viewBox="0 0 240 60" preserveAspectRatio="none" role="img" aria-label="${label} range ${low} to ${high} ${unit}"><path d="M0 30H240" stroke="var(--border)" stroke-dasharray="3 4"/><path d="${stroke}" fill="none" stroke="var(--accent)" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg><div class="line meta"><span>Min ${low}</span><span>Max ${high}</span></div>` : `<p>${channelOk(vitals, flag) ? "Not enough check-ins for a trend." : "Sensor unavailable · substitute excluded."}</p>`}</article>`;
    })
    .join("");
}
function firmwareDetails(v) {
  const show = (x, u = "") => (x == null ? "—" : `${esc(x)}${u}`);
  const pair = (a, b, u) => (a == null || b == null ? "—" : `${a} – ${b} ${u}`);
  const state = (b) => (b == null ? "—" : b ? "On" : "Off");
  const section = (title, rows) =>
    `<article class="card"><h2>${title}</h2>${rows.map(([label, value]) => `<div class="line board-row"><span>${label}</span><strong>${value}</strong></div>`).join("")}</article>`;
  const pct =
    v.adc_dry > v.adc_wet && v.adc_raw != null
      ? Math.max(
          0,
          Math.min(
            100,
            (100 * (v.adc_dry - v.adc_raw)) / (v.adc_dry - v.adc_wet),
          ),
        ).toFixed(2)
      : null;
  return `<div class="board-details">${section("Probe calibration", [
    ["Moisture ADC", show(v.adc_raw)],
    ["Dry reference", show(v.adc_dry)],
    ["Wet reference", show(v.adc_wet)],
    ["Before filtering", show(pct, " %")],
    ["EKF moisture", show(v.moisture_pct, " %")],
    ["EC probe ADC", show(v.ec_adc)],
    ["EC voltage", show(v.ec_v?.toFixed(4), " V")],
  ])}
 ${section("Crop profile", [
   [
     "EEPROM",
     v.profile == null
       ? "—"
       : v.profile
         ? "Profile " + show(v.crop_id)
         : "Not synced",
   ],
   ["Moisture band", pair(v.vwc_low, v.vwc_high, "%")],
   ["Soil temperature", pair(v.temp_low, v.temp_high, "°C")],
   ["EC ceiling", show(v.ec_limit, " µS/cm")],
   ["Pump relay", state(v.relay)],
   [
     "Run / limit",
     v.relay_limit_s
       ? `${show(v.relay_elapsed_s)} / ${v.relay_limit_s} s`
       : "—",
   ],
 ])}
 ${section("Connections", [
   [
     "BLE",
     v.ble_connected
       ? "Phone linked"
       : v.ble_ready
         ? "Advertising"
         : state(v.ble_ready),
   ],
   ["BLE interval", show(v.ble_ms, " ms")],
   ["Wi-Fi signal", show(v.rssi, " dBm")],
   ["Snapshot interval", v.snapshot_ms ? `${v.snapshot_ms / 1000} s` : "—"],
   [
     "Buffer",
     v.buffer != null ? `${v.buffer} / ${show(v.buffer_max)}` : "Not reported",
   ],
   ["Uptime", show(v.uptime_s, " s")],
 ])}</div>`;
}
function telemetry(panel, f, farmFor, owner) {
  const previousGroup = panel.querySelector("[data-group][aria-pressed=true]")
    ?.dataset.group;
  const previousWindow = panel.querySelector("#sample-window")?.value;
  const nodes = f.devices.filter((d) => !d.revoked);
  const count = (fn) => nodes.filter(fn).length;
  const online = (d) => deviceStatus(d, f.now) === "Online";
  const faulty = (d) => nodeChannels.some((c) => !channelOk(d.vitals, c[4]));
  const groups = [
    ["Enrolled", () => true],
    ["Online", online],
    ["Offline", (d) => deviceStatus(d, f.now) === "Offline"],
    ["Sensor fallback", faulty],
    ["Autonomous", (d) => d.mode === "Autonomous"],
    ["BLE connected", (d) => d.mode === "BLE connected"],
    ["Profile missing", (d) => d.vitals.profile === false],
    ["Relay on", (d) => d.vitals.relay === true],
  ];
  panel.innerHTML = `<div class="cluster node-groups">${groups.map(([label, fn], i) => `<button class="smallbtn" aria-pressed="${!i}" data-group="${i}">${label} <b>${count(fn)}</b></button>`).join("")}</div>
 <div class="line node-pick"><label>Device<select id="board-picker"></select></label><label>History<select id="sample-window"><option value="24">24 check-ins</option><option value="72">72 check-ins</option><option value="288">288 check-ins</option></select></label><button class="button button--secondary" data-tab="devices">Manage devices ↗</button></div><div id="board-data" aria-live="polite"></div>`;
  const select = $("#board-picker"),
    limit = $("#sample-window"),
    output = $("#board-data");
  let generation = 0;
  function filter(i) {
    const list = nodes.filter(groups[i][1]);
    panel
      .querySelectorAll("[data-group]")
      .forEach((b) =>
        b.setAttribute("aria-pressed", Number(b.dataset.group) === i),
      );
    select.innerHTML = list
      .map(
        (d) =>
          `<option value="${esc(d.id)}">${esc(d.id)} · ${esc(farmFor(d).name)}</option>`,
      )
      .join("");
    if (list.some((d) => d.id === selectedNode)) select.value = selectedNode;
    select.disabled = limit.disabled = !list.length;
    draw();
  }
  async function draw() {
    const ticket = ++generation,
      d = nodes.find((d) => d.id === select.value);
    if (!d) {
      output.innerHTML = '<p class="notice">No devices in this group.</p>';
      return;
    }
    selectedNode = d.id;
    const farm = farmFor(d),
      v = d.vitals;
    output.innerHTML = `<div class="line"><h2>${esc(d.id)} ${badge(deviceStatus(d, f.now))}</h2><span class="meta">${esc(d.model)} · ${esc(d.firmware)} · ${esc(d.mode)}</span></div><p>${esc(farm.name)} · ${esc(owner(farm.owner))} · ${esc(farm.crop)}</p><p class="meta">${d.seen ? "Last report " + when(d.seen) : "No check-in yet"} · ${source(d, f.now) || "Not live"}${faulty(d) ? " · Sensor fallback detected" : ""}</p><div class="sensor-deck">${sensorCards([], v)}</div>${firmwareDetails(v)}<p class="meta">${v.ec_adc != null ? "Node 09 uses a provisional EC conversion. Check the raw ADC and voltage before relying on conductivity. " : ""}Device reports only. BLE timing is local to the phone; the server receives Wi-Fi snapshots. Relay state is not proof of water flow.</p>`;
    if (!d.seen) return;
    try {
      const { samples } = await fleetCall("history", { device: d.id });
      if (ticket !== generation || !panel.contains(output)) return;
      output.querySelector(".sensor-deck").innerHTML = sensorCards(
        samples.slice(0, Number(limit.value)).reverse(),
        v,
      );
    } catch (e) {
      if (ticket === generation)
        output.insertAdjacentHTML(
          "afterbegin",
          `<p class="error">${esc(e.message)}</p>`,
        );
    }
  }
  panel
    .querySelectorAll("[data-group]")
    .forEach((b) => (b.onclick = () => filter(Number(b.dataset.group))));
  select.onchange = limit.onchange = draw;
  if (previousWindow) limit.value = previousWindow;
  filter(Number(previousGroup || 0));
}

// The RTDB decision stream is separate from the authenticated advice table.
// Never promote an unverified Firebase node ID or a log action into a farm,
// user identity, delivery confirmation or a farmer's recorded response.
async function mountFirebaseDecisions(card, signal, { panel, devices, selection }) {
  const view=card.querySelector('[data-archive-rows]');
  const newest=card.querySelector('[data-archive-newest]');
  const older=card.querySelector('[data-archive-older]');
  let cursor=null, rows=[];
  function draw() {
    const { farm, device } = selection();
    const allowed = new Set(devices.filter(d => !farm || d.farm === farm).map(d => d.id));
    const filtered = rows.filter(r => (!device || r.node_id === device) && (!farm || (r.node_id && allowed.has(r.node_id))));
    view.innerHTML=`<table class="data-table" aria-label="Firebase decision history"><thead><tr><th>Reported node</th><th>Time</th><th>Source</th><th>Crop</th><th>Action</th><th>Reason</th></tr></thead><tbody>${filtered.map(r=>`<tr><td>${esc(r.node_id||'Unassigned')}</td><td>${fmtDate(r.timestamp)}</td><td>${esc(r.source||'Not reported')}</td><td>${esc(r.crop_name || (r.crop_id != null ? `Crop ID ${r.crop_id}` : 'Not reported'))}</td><td>${esc(r.action||'Not reported')}</td><td>${esc(r.reason||'Not reported')}</td></tr>`).join('') || '<tr><td colspan="6">No matching records on this page.</td></tr>'}</tbody></table>`;
  }
  panel.addEventListener("advisory-filter-change", draw, { signal });
  async function load(before='') {
    newest.disabled=older.disabled=true;
    view.textContent='Checking Firebase decisions…';
    try {
      const page=await fleetCall('research',{stream:'decisions',before});
      if(signal.aborted || !card.isConnected) return;
      cursor=page.before;
      rows=page.rows;
      draw();
    } catch(error) {
      if (!signal.aborted && card.isConnected) view.textContent=error.message || 'Firebase decisions unavailable.';
      cursor=null;
    } finally {
      if(card.isConnected) { newest.disabled=false;older.disabled=!cursor; }
    }
  }
  newest.onclick=()=>load();
  older.onclick=()=>{if(cursor)load(cursor)};
  await load();
}

async function loadConnections() {
  const signal = request.signal,
    panel = $("#tab-connections");
  const c = await fleetCall("connections");
  if (signal.aborted) return;
  const check = (title, ok) =>
    `<div class="line board-row"><span>${title}</span>${pill(ok ? "success" : "warning", preview ? "Simulated" : ok ? "Reachable" : "Check configuration")}</div>`;
  panel.innerHTML = `<div class="grid-2"><article class="tile"><div class="label">01 / ${preview ? "Simulation only" : "Server checks"}</div><h2>Integration status</h2><p>Read checks only. Write access has not been tested.</p>${check("Supabase · accounts", c.directory)}${check("Supabase · workflows", c.workflow_access)}${check("Firebase · readings", c.readings)}${check("Firebase · decisions", c.decisions)}<p>${c.nodes} authenticated check-ins within 12 minutes (distinct active nodes).</p></article>
 <article class="tile"><div class="label">02 / Core OS &amp; Android</div><h2>Account synchronization</h2><p>${preview ? "Demo data. No connection to production." : c.persistent_path ? "Fleet database path configured. Verify a persistent volume is mounted." : "Local fleet database. Configure a persistent volume before deployment."}</p><p>Last import: ${when(c.workflows.last_success)}. New workflows import every 15 minutes when enabled. Signed-in clients sync directly.</p><p class="error">${esc(c.workflows.error || "")}</p><button class="button button--secondary" id="sync-now">Import missing farms</button></article></div>
 <div class="card"><div class="line"><h2>Research archive</h2><div class="cluster"><select aria-label="Firebase stream" id="stream"><option value="readings">Firebase readings</option><option value="decisions">Firebase decisions</option><option value="serial_log">Firebase profile / autonomy logs</option></select><button class="smallbtn" id="newest">Newest</button><button class="smallbtn" id="older">Older</button></div></div><p>Reported IDs are not authenticated device identities. Recent matching uploads count toward online presence only, never control access.</p><div id="archive" class="data-table-wrap" aria-live="polite"></div></div>
 <div class="card"><h2>Account analysis sessions</h2><div class="data-table-wrap"><table class="data-table"><thead><tr><th>Owner ID</th><th>Session</th><th>Started</th><th>Samples</th></tr></thead><tbody>${c.sessions.map((r) => `<tr><td>${esc(r.owner)}</td><td>${esc(r.id)}</td><td>${when(r.started)}</td><td>${r.collected} / ${25 * r.days}</td></tr>`).join("") || '<tr><td colspan="4">No signed-in analyses recorded yet.</td></tr>'}</tbody></table></div></div>`;
  $("#sync-now").onclick = () =>
    fleetForm(
      "Import workflows",
      "<p>Add missing primary farms without overwriting current data.</p>",
      "Import",
      () => fleetCall("import"),
    );
  const stream = $("#stream"),
    older = $("#older"),
    latest = $("#newest"),
    archive = $("#archive");
  let cursor;
  async function load(before = "") {
    older.disabled = latest.disabled = stream.disabled = true;
    archive.textContent = "Checking archive…";
    try {
      const page = await fleetCall("research", {
        stream: stream.value,
        before,
      });
      if (signal.aborted) return;
      cursor = page.before;
      const fields = stream.value === "decisions"
        ? ["source", "action", "reason", "crop_name", "crop_id", "moisture_pct", "moisture_threshold_low", "moisture_threshold_high"]
        : stream.value === "serial_log" ? ["tag", "line"] : [
            "moisture_pct",
            "soil_temp_c",
            "air_temp_c",
            "humidity_pct",
            "ec_uscm",
            "light_lux",
          ];
      archive.innerHTML = `<table class="data-table"><thead><tr><th>Reported node</th><th>Timestamp</th>${fields.map((k) => `<th>${k.replaceAll("_", " ")}</th>`).join("")}</tr></thead><tbody>${page.rows.map((r) => `<tr><td>${esc(r.node_id || "Unassigned")}</td><td>${fmtDate(r.timestamp)}</td>${fields.map((k) => `<td>${esc(r[k])}</td>`).join("")}</tr>`).join("") || `<tr><td colspan="${fields.length + 2}">No records.</td></tr>`}</tbody></table>`;
    } catch (err) {
      archive.textContent = err.message;
      cursor = null;
    } finally {
      latest.disabled = stream.disabled = false;
      older.disabled = !cursor;
    }
  }
  older.onclick = () => load(cursor);
  stream.onchange = latest.onclick = () => load();
  await load();
}
// Authenticated snapshots only. Unattributed archive readings must never be
// counted as a farm, a check-in or an online device.
function fleetTrend(series, unit, step) {
  const valid = series.filter((p) => p.mean != null);
  if (!valid.length)
    return '<p class="notice">No valid reports in this window.</p>';
  const low = Math.min(...valid.map((p) => p.mean)),
    high = Math.max(...valid.map((p) => p.mean));
  const pad = Math.max((high - low) * 0.15, Math.abs(high) * 0.015, 0.5),
    min = low - pad,
    max = high + pad;
  const x = (i) => 50 + (i * 574) / (series.length - 1),
    y = (n) => 20 + (181 * (max - n)) / (max - min);
  const clock = (t) =>
    new Date(t * 1000).toLocaleTimeString([], {
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    });
  let lines = "",
    dots = "",
    area = "",
    group = [];
  function finish() {
    if (!group.length) return;
    const path = "M" + group.map((p) => p.join(" ")).join(" L");
    lines += path;
    area += path + ` V201 H${group[0][0]} Z`;
    group = [];
  }
  series.forEach((p, i) => {
    if (p.mean == null) {
      finish();
      return;
    }
    group.push([x(i), y(p.mean)]);
    dots += `<circle cx="${x(i)}" cy="${y(p.mean)}" r="3" fill="var(--accent)" stroke="var(--surface)"><title>${clock(p.time)} · ${p.mean} ${unit} · ${p.count} samples</title></circle>`;
  });
  finish();
  const grid = Array.from(
    { length: 5 },
    (_, i) =>
      `<text x="42" y="${24 + i * 45.25}" text-anchor="end">${+(max - ((max - min) * i) / 4).toFixed(2)}</text><line x1="50" x2="624" y1="${20 + i * 45.25}" y2="${20 + i * 45.25}" stroke="var(--border)"/>`,
  ).join("");
  const ticks = series
    .map((p, i) =>
      i % Math.ceil(series.length / 5) === 0 || i === series.length - 1
        ? `<text x="${x(i)}" y="224" text-anchor="middle">${clock(p.time)}</text>`
        : "",
    )
    .join("");
  return `<svg class="research-plot" viewBox="0 0 650 235" role="img" aria-label="Time series of sensor means from ${low} to ${high} ${unit}"><defs><linearGradient id="wash" x2="0" y2="1"><stop stop-color="var(--accent)" stop-opacity=".22"/><stop offset="1" stop-color="var(--accent)" stop-opacity=".015"/></linearGradient></defs>${grid}${ticks}<path d="${area}" fill="url(#wash)"/><path d="${lines}" stroke="var(--accent)" stroke-width="2.4" stroke-linejoin="round" fill="none"/>${dots}</svg><div class="line meta"><span>${step / 60}-minute means · local time</span><span>Low ${low} · High ${high} ${unit}</span></div>`;
}
function pingSummary(cloud) {
  if (!cloud) return "";
  return `<p class="${cloud.state === "Synced" ? "meta" : "notice notice--warning"}">Firebase fleet · ${esc(cloud.state)}${cloud.reason ? ` · ${esc(cloud.reason)}` : ""}${cloud.updated ? ` · Last sync ${when(cloud.updated)}` : ""}</p>`;
}
async function loadResearch() {
  const signal = request.signal,
    panel = $("#tab-research");
  const sensor = $("#research-sensor")?.value || "moisture_pct",
    hours = Number($("#research-hours")?.value || 24),
    farm = $("#research-farm")?.value || "";
  const {
    farms,
    nodes,
    series,
    step,
    now,
    firebase,
    archive_available,
    archive_error,
  } = await fleetCall("analytics", {
    connectivity: true,
    sensor,
    hours,
    farm,
  });
  if (signal.aborted) return;
  const [, label, unit] = nodeChannels.find((c) => c[0] === sensor);
  const names = new Map(farms.map((r) => [r.id, r.name]));
  const status = (n) => deviceStatus(n, now),
    online = nodes.filter((n) => status(n) === "Online");
  const current = online.filter(
    (n) => recent(n.seen, now) && n[sensor] != null,
  );
  const avg = (rows) =>
    rows.length
      ? +(rows.reduce((sum, n) => sum + n[sensor], 0) / rows.length).toFixed(2)
      : null;
  const selected = farms.filter((r) => !farm || farm === r.id);
  const byFarm = selected
    .map((r) => ({ ...r, mean: avg(current.filter((n) => n.farm === r.id)) }))
    .sort((a, b) => (b.mean ?? -Infinity) - (a.mean ?? -Infinity));
  const max = Math.max(1, ...byFarm.map((r) => Math.abs(r.mean || 0)));
  const counts = [
    online.length,
    nodes.filter((n) => status(n) === "Offline").length,
    nodes.filter((n) => status(n) === "Awaiting check-in").length,
  ];
  const pct = (n) => (100 * n) / (nodes.length || 1),
    colors = ["var(--accent)", "#d6a65c", "#9a9990"];
  const options = (opts, sel) =>
    opts
      .map(
        ([k, l]) =>
          `<option value="${esc(k)}" ${k === sel ? "selected" : ""}>${esc(l)}</option>`,
      )
      .join("");
  const samples = series.reduce((s, p) => s + p.count, 0);
  panel.innerHTML = `${pingSummary(firebase)}${activitySummary(nodes, archive_available, now, archive_error)}<div class="line research-controls"><label>Farm<select id="research-farm">${options([["", "All farms"], ...farms.map((r) => [r.id, `${r.name} · ${r.district || r.id}`])], farm)}</select></label><label>Sensor<select id="research-sensor">${options(
    nodeChannels.map(([k, l]) => [k, l]),
    sensor,
  )}</select></label><label>Time window<select id="research-hours">${options(
    [
      [1, "Last hour"],
      [6, "6 hours"],
      [24, "24 hours"],
    ],
    hours,
  )}</select></label><button class="button button--secondary" data-tab="telemetry">Node telemetry ↗</button></div>
 <div class="line research-note"><span>${preview ? "Simulated reports" : "Auto-refresh · 60 s"} · Wi-Fi snapshots every 5 min · Online within 12 min</span><button class="link" data-tab="connections">Firebase archive ↗</button></div>
 <div class="stats">${metric("Farms", selected.length)}${metric("Online devices", `${online.length} / ${nodes.length}`)}${metric("Current mean · " + unit, avg(current) ?? "—")}${metric("Valid samples", samples.toLocaleString())}</div>
 <div class="research-grid"><article class="tile"><div class="line"><h2>${label}</h2><span class="meta">${unit}</span></div><p>Mean of valid reports · gaps indicate missing data</p>${fleetTrend(series, unit, step)}</article>
 <article class="tile"><h2>Device connectivity</h2><p>Recent check-in or sensor upload</p><div class="research-pie" style="background:${nodes.length ? `conic-gradient(${colors[0]} 0 ${pct(counts[0])}%, ${colors[1]} 0 ${pct(counts[0] + counts[1])}%, ${colors[2]} 0)` : "var(--border)"}" role="img" aria-label="${counts[0]} online, ${counts[1]} offline, ${counts[2]} awaiting check-in"></div>${["Online", "Offline", "Not yet seen"].map((l, i) => `<div class="line pie-key"><span><i style="background:${colors[i]}"></i>${l}</span><strong>${counts[i]} · ${pct(counts[i]).toFixed(1)}%</strong></div>`).join("")}</article></div>
 <article class="tile"><div class="line"><h2>Compare farms</h2><span class="meta">${label} · ${unit}</span></div><p>Latest valid reading per recently authenticated node, averaged by farm. Select a bar to inspect that farm.</p><div class="farm-bars">${byFarm.map((r) => `<button data-farm="${esc(r.id)}"><span>${esc(r.name)}</span><span class="farm-track"><i style="width:${(100 * Math.abs(r.mean || 0)) / max}%"></i></span><strong>${r.mean ?? "—"}</strong></button>`).join("") || "<p>No farms registered.</p>"}</div></article>
 <article class="tile"><div class="line"><h2>Sensor reports</h2><button id="research-csv" class="smallbtn" ${nodes.length ? "" : "disabled"}>Download reports ↓</button></div><p>Latest values, including offline nodes. Missing and fallback readings are shown as —.</p><div class="data-table-wrap research-rows"><table class="data-table"><thead><tr><th>Farm / node</th><th>Status</th>${nodeChannels.map(([, l, u]) => `<th>${l}<br>${u}</th>`).join("")}<th>Last seen</th></tr></thead><tbody>${nodes.map((n) => `<tr><td>${esc(names.get(n.farm))}<br><button class="link" data-node="${esc(n.id)}">${esc(n.id)} ↗</button></td><td>${badge(status(n))}${connectionDetail(n, archive_available, now)}</td>${nodeChannels.map(([k]) => `<td>${n[k] == null ? "—" : +n[k].toFixed(2)}</td>`).join("")}<td>${when(lastActivity(n))}</td></tr>`).join("") || '<tr><td colspan="9">No enrolled devices.</td></tr>'}</tbody></table></div></article>`;
  panel.querySelectorAll("select").forEach((s) => (s.onchange = refresh));
  panel.querySelectorAll("[data-farm]").forEach(
    (b) =>
      (b.onclick = () => {
        $("#research-farm").value = b.dataset.farm;
        refresh();
      }),
  );
  panel.querySelectorAll("[data-node]").forEach(
    (b) =>
      (b.onclick = () => {
        selectedNode = b.dataset.node;
        $("#tab-telemetry").replaceChildren();
        go("telemetry");
      }),
  );
  panel.insertAdjacentHTML('beforeend', `<section class="card" id="research-workbench">
    <div class="line"><div><div class="label">RESEARCH / 01</div><h2>Research workbench</h2></div></div>
    <p>Explore authenticated fleet snapshots separately from the dashboard above. These are observational data, not validated experiments. Select a farm, device and period to inspect the retained records.</p>
    <div class="cluster filters"><label>Farm<select data-rw-farm><option value="">All farms</option>${farms.map(f => `<option value="${esc(f.id)}">${esc(f.name)} · ${esc(f.id)}</option>`).join('')}</select></label>
    <label>Device<select data-rw-device><option value="">All devices</option></select></label>
    <label>Period<select data-rw-days><option value="1">Last 24 hours</option><option value="7" selected>Last 7 days</option><option value="30">Last 30 days</option></select></label>
    <button type="button" class="smallbtn" data-rw-run>Run analysis</button><button type="button" class="smallbtn" data-rw-export disabled>Export raw data CSV</button></div>
    <p class="meta">Snapshots are retained up to 288 per device; older samples may have been deleted. Current farm assignment is used, not historical ownership. Firebase archive, yield, prices and watering decision history are not included here. Unknown or invalid sensor values are missing, not zero.</p>
    <div data-rw-output aria-live="polite">Select a scope and run analysis.</div>
  </section>`);
  mountResearchWorkbench(panel.querySelector('#research-workbench'), farms, nodes, signal);
  panel.insertAdjacentHTML('beforeend', `<section class="card" id="research-decisions">
    <div class="label">RESEARCH / 02</div><h2>Watering decision archive</h2>
    <p>Read-only Firebase decision records. Reported node IDs and actions are unverified; an action or relay status does not prove water was delivered. Filters and counts cover the loaded page only. Older records without node IDs cannot be assigned reliably.</p>
    <div class="cluster filters"><label>Reported device ID <input data-rd-node placeholder="All reported devices"></label><button class="smallbtn" type="button" data-rd-newest>Newest</button><button class="smallbtn" type="button" data-rd-older disabled>Older</button><button class="smallbtn" type="button" data-rd-export disabled>Export this page</button></div>
    <div data-rd-output aria-live="polite">Load the newest decision page to begin.</div></section>
    <section class="card" id="research-model-data"><div class="label">RESEARCH / 03</div><h2>Yield and price training data</h2>
    <p><strong>Yield data is generated</strong>, not measured: the yield model is illustrative and must not be presented as validated. <strong>Price data is recorded mandi prices</strong> from data.gov.in, reduced to one all-India weekly figure per crop.</p>
    <div class="cluster filters"><label>Crop <select data-rm-crop>${['wheat','rice','cotton','tomato','sugarcane','maize','potato','mustard','gram','groundnut','soybean','onion','garlic','chilli','sunflower','bajra','jowar'].map(c=>`<option value="${c}">${c}</option>`).join('')}</select></label><label>Dataset <select data-rm-kind><option value="yield">Yield</option><option value="price">Price</option></select></label><button type="button" class="smallbtn" data-rm-run>Inspect dataset</button></div>
    <div data-rm-output aria-live="polite">Choose a crop and dataset.</div></section>`);
  mountDecisionResearch(panel.querySelector('#research-decisions'), signal);
  mountModelResearch(panel.querySelector('#research-model-data'), signal);
  panel.insertAdjacentHTML('beforeend', `<section class="card" id="research-local-data">
    <div class="label">RESEARCH / 04</div><h2>Analyze your own observations</h2>
    <p>Analyze a CSV of measured yield, market prices or other observations locally in your browser. Files are not uploaded or retained by ASTRA; source claims and measurements are not independently verified.</p>
    <div class="cluster filters"><label>Observation CSV <input type="file" accept=".csv,text/csv" data-ro-file></label><label>Numeric column <select data-ro-column disabled><option>Select a file first</option></select></label><label>Source / method <input data-ro-source maxlength="200" placeholder="e.g. mandi survey, field harvest"></label><button type="button" class="smallbtn" data-ro-run disabled>Analyze</button><button type="button" class="smallbtn" data-ro-save disabled>Download analysis JSON</button></div>
    <p class="meta">Up to 5 MB and 50,000 rows. Analysis excludes blank, non-decimal, non-finite and values beyond ±10¹⁵; no unit conversion or outlier correction is performed.</p>
    <div data-ro-output aria-live="polite">Choose a CSV to begin.</div></section>`);
  mountLocalResearch(panel.querySelector('#research-local-data'), signal);
  panel.dataset.researchWorking = '';
  const pauseResearchRefresh = e => {
    if (e.target.closest('#research-workbench, #research-decisions, #research-model-data, #research-local-data')) {
      panel.dataset.researchWorking = '1';
      const note = panel.querySelector('.research-note span');
      if (note) note.textContent = 'Auto-refresh paused while researching · use Refresh to resume';
    }
  };
  panel.addEventListener('click', pauseResearchRefresh, {signal});
  panel.addEventListener('focusin', pauseResearchRefresh, {signal});
  $("#research-csv").onclick = () =>
    download(
      "research",
      nodes.map((n) => ({
        ...n,
        name: names.get(n.farm),
        status: status(n),
        online_source: source(n, now),
        last_activity: lastActivity(n) || null,
      })),
      [
        "name",
        "farm",
        "id",
        "status",
        "online_source",
        "last_activity",
        "mode",
        "seen",
        ...nodeChannels.map((c) => c[0]),
      ],
    );
}

// Research output uses retained authenticated snapshots, not Firebase-reported IDs.
function mountResearchWorkbench(card, farms, initialNodes, signal) {
  const farm = card.querySelector('[data-rw-farm]'), device = card.querySelector('[data-rw-device]');
  const days = card.querySelector('[data-rw-days]'), run = card.querySelector('[data-rw-run]');
  const output = card.querySelector('[data-rw-output]'), exportButton = card.querySelector('[data-rw-export]');
  let records = null, allNodes = initialNodes;
  function clear() { records = null; exportButton.disabled = true; output.textContent = 'Selection changed. Run analysis to update results.'; }
  function devices() {
    device.innerHTML = '<option value="">All devices</option>' + allNodes.filter(d => !farm.value || d.farm === farm.value).map(d => `<option value="${esc(d.id)}">${esc(d.id)}</option>`).join('');
    clear();
  }
  farm.onchange = devices; device.onchange = days.onchange = clear;
  devices();
  run.disabled = true;
  // The dashboard may itself be farm-filtered; fetch the full device list separately.
  fleetCall('research_workbench', {farm: '', device: '', days: 1, list_only: true}).then(result => {
    if (signal.aborted || !card.isConnected) return;
    const previous = device.value; allNodes = result.devices; devices();
    if ([...device.options].some(option => option.value === previous)) device.value = previous;
  }).catch(() => { if (!signal.aborted && card.isConnected) output.textContent = 'Full device list unavailable; refresh to retry.'; }).finally(() => { if (card.isConnected) run.disabled = false; });
  run.onclick = async () => {
    run.disabled = true; records = null; exportButton.disabled = true; output.textContent = 'Loading retained snapshots…';
    const scope = {farm: farm.value, device: device.value, days: Number(days.value)};
    try {
      const result = await fleetCall('research_workbench', scope);
      if (signal.aborted || !card.isConnected) return;
      if (farm.value !== scope.farm || device.value !== scope.device || Number(days.value) !== scope.days) return;
      records = result.rows; exportButton.disabled = !records.length;
      const stats = nodeChannels.map(([key, label, unit]) => {
        const values = records.map(r => r[key]).filter(Number.isFinite).sort((a,b) => a-b);
        const n = values.length, mid = Math.floor(n/2);
        const display = v => v == null ? '—' : Number(v.toFixed(2)).toLocaleString();
        const mean = n ? values.reduce((a,b) => a+b,0)/n : null;
        const median = n ? (n%2 ? values[mid] : (values[mid-1]+values[mid])/2) : null;
        return `<tr><td>${esc(label)} (${esc(unit)})</td><td>${n}</td><td>${records.length-n}</td><td>${display(mean)}</td><td>${display(median)}</td><td>${display(n ? values[0] : null)}</td><td>${display(n ? values[n-1] : null)}</td></tr>`;
      }).join('');
      output.innerHTML = `<p>${records.length} retained snapshots · ${new Set(records.map(r=>r.device)).size} devices · ${esc(new Date(result.start*1000).toISOString())} to ${esc(new Date(result.end*1000).toISOString())} UTC${result.truncated ? ' · <strong>Truncated to newest 5,000 records</strong>' : ''}</p>
        <div class="data-table-wrap"><table class="data-table"><thead><tr><th>Measure</th><th>Valid</th><th>Missing</th><th>Mean</th><th>Median</th><th>Min</th><th>Max</th></tr></thead><tbody>${stats}</tbody></table></div>
        <p class="meta">Sample-weighted summaries; repeated measurements are not independent. A valid number is not necessarily calibrated or physically correct. Relay state is reported state, not measured irrigation.</p>`;
    } catch (error) { if (!signal.aborted && card.isConnected) output.textContent = error.message || 'Research data unavailable.'; }
    finally { if (card.isConnected) run.disabled = false; }
  };
  exportButton.onclick = () => {
    if (!records) return;
    const safe = value => { let s = String(value ?? ''); if (/^[\s\x00-\x1f]*[=+@-]/.test(s)) s = "'" + s; return '"'+s.replaceAll('"','""')+'"'; };
    const keys = ['farm','device','seen_utc','mode','firmware',...nodeChannels.map(c=>c[0]),'relay'];
    const lines = [keys, ...records.map(r => keys.map(k => k === 'seen_utc' ? new Date(r.seen*1000).toISOString() : r[k]))];
    const url = URL.createObjectURL(new Blob(['\ufeff',lines.map(r=>r.map(safe).join(',')).join('\r\n')],{type:'text/csv;charset=utf-8'}));
    const a = document.createElement('a'); a.href=url; a.download='astra-research-snapshots.csv'; a.click(); setTimeout(()=>URL.revokeObjectURL(url),10000);
  };
}

function mountDecisionResearch(card, signal) {
  const node = card.querySelector('[data-rd-node]'), output = card.querySelector('[data-rd-output]');
  const newest = card.querySelector('[data-rd-newest]'), older = card.querySelector('[data-rd-older]'), exportButton = card.querySelector('[data-rd-export]');
  let rows = [], shown = [], cursor = null;
  function draw() {
    const id = node.value.trim(); shown = rows.filter(r => !id || r.node_id === id);
    const counts = {};
    for (const row of shown) { const action = row.action || 'Not reported'; counts[action] = (counts[action] || 0) + 1; }
    exportButton.disabled = !shown.length;
    output.innerHTML = `<p>${shown.length} records on this page · ${esc(Object.entries(counts).map(([k,v]) => `${k}: ${v}`).join(' · ') || 'No actions')}</p><div class="data-table-wrap"><table class="data-table"><thead><tr><th>Time</th><th>Reported node</th><th>Source</th><th>Action</th><th>Reason</th></tr></thead><tbody>${shown.map(r=>`<tr><td>${fmtDate(r.timestamp)}</td><td>${esc(r.node_id || 'Unassigned')}</td><td>${esc(r.source || 'Not reported')}</td><td>${esc(r.action || 'Not reported')}</td><td>${esc(r.reason || 'Not reported')}</td></tr>`).join('') || '<tr><td colspan="5">No matching records on this page.</td></tr>'}</tbody></table></div>`;
  }
  async function load(before='') {
    newest.disabled = older.disabled = true; output.textContent = 'Loading Firebase decision page…';
    try { const page = await fleetCall('research', {stream:'decisions',before});
      if (signal.aborted || !card.isConnected) return;
      rows=page.rows; cursor=page.before; draw();
    } catch (error) { rows=[]; cursor=null; exportButton.disabled=true; if (!signal.aborted && card.isConnected) output.textContent=error.message || 'Archive unavailable.'; }
    finally { if (card.isConnected) {newest.disabled=false; older.disabled=!cursor;} }
  }
  node.oninput=draw; newest.onclick=()=>load(); older.onclick=()=>{if(cursor)load(cursor);};
  exportButton.onclick=()=>download('unverified-firebase-decisions-page', shown, ['key','timestamp','node_id','source','action','reason','crop_name','moisture_pct','moisture_threshold_low','moisture_threshold_high']);
}
function mountModelResearch(card, signal) {
  const crop=card.querySelector('[data-rm-crop]'), kind=card.querySelector('[data-rm-kind]');
  const button=card.querySelector('[data-rm-run]'), output=card.querySelector('[data-rm-output]');
  crop.onchange=kind.onchange=()=>{output.textContent='Selection changed; inspect the dataset again.';};
  button.onclick=async()=>{
    const requestedCrop=crop.value, requestedKind=kind.value; button.disabled=true; output.textContent='Inspecting dataset…';
    try {
      const result=await fleetCall('synthetic_research',{crop:requestedCrop,kind:requestedKind});
      if(signal.aborted || !card.isConnected || crop.value!==requestedCrop || kind.value!==requestedKind) return;
      if(!result.available) {output.textContent='Dataset not present on the server.';return;}
      const num=v=>v == null ? '—' : Number(v.toFixed(2)).toLocaleString();
      output.innerHTML=`<p><strong>${esc(result.kind)} · ${esc(result.crop)}</strong> · ${esc(result.source)} · ${result.valid} numeric rows / ${result.rows} total · ${result.missing} missing</p><p>Mean ${num(result.mean)} · median ${num(result.median)} · min ${num(result.min)} · max ${num(result.max)}</p><p class="meta">${result.first_date ? `Dates ${esc(result.first_date)} to ${esc(result.last_date)} · ` : ''}SHA-256 ${esc(result.sha256)}</p>`;
    } catch(error) {if(!signal.aborted && card.isConnected) output.textContent=error.message || 'Dataset unavailable.';}
    finally {if(card.isConnected)button.disabled=false;}
  };
}

// Parse quoted CSV including newlines; reject malformed or unbounded input.
function parseResearchCsv(text) {
  const rows = [], row = []; let value = '', quoted = false, afterQuote = false;
  function endField() { row.push(value); value = ''; afterQuote = false; }
  function endRow() { endField(); rows.push(row.slice()); row.length = 0; if (rows.length > 50001) throw Error('CSV exceeds 50,000 data rows.'); }
  for (let i=0; i<text.length; i++) {
    const c=text[i];
    if (quoted) {
      if (c==='"') { if (text[i+1]==='"') {value+='"'; i++;} else {quoted=false; afterQuote=true;} }
      else value+=c;
    } else if (c===',' ) endField();
    else if (c==='\n' || c==='\r') { if(c==='\r' && text[i+1]==='\n') i++; endRow(); }
    else if (c==='"' && value==='' && !afterQuote) quoted=true;
    else { if (afterQuote || c==='"') throw Error('Malformed CSV quoting.'); value+=c; }
  }
  if (quoted) throw Error('Unclosed CSV quoted field.');
  if (value!=='' || row.length || afterQuote) endRow();
  if (rows.length<1 || !rows[0].some(x=>x.trim())) throw Error('CSV needs a header row.');
  const width=rows[0].length;
  if (rows.some(r=>r.length!==width)) throw Error('Each CSV row must match the header column count.');
  return rows;
}
function mountLocalResearch(card, signal) {
  const file=card.querySelector('[data-ro-file]'), column=card.querySelector('[data-ro-column]');
  const source=card.querySelector('[data-ro-source]'), run=card.querySelector('[data-ro-run]');
  const save=card.querySelector('[data-ro-save]'), output=card.querySelector('[data-ro-output]');
  let data=null, result=null, generation=0;
  function invalidate() {result=null;save.disabled=true;}
  source.oninput=column.onchange=invalidate;
  file.onchange=async()=>{
    const current=++generation, selected=file.files[0]; data=null; invalidate(); column.disabled=run.disabled=true;
    if(!selected) {output.textContent='Choose a CSV to begin.';return;}
    if(selected.size>5*1024*1024) {output.textContent='File exceeds the 5 MB limit.';return;}
    try {
      const buffer=await selected.arrayBuffer();
      if(signal.aborted || current!==generation || !card.isConnected) return;
      const text=new TextDecoder('utf-8', {fatal:true}).decode(buffer).replace(/^\uFEFF/,'');
      const rows=parseResearchCsv(text); const digest=await crypto.subtle.digest('SHA-256',buffer);
      if(signal.aborted || current!==generation || !card.isConnected) return;
      const sha=[...new Uint8Array(digest)].map(b=>b.toString(16).padStart(2,'0')).join('');
      data={rows, sha, file:selected.name};
      column.innerHTML=rows[0].map((h,i)=>`<option value="${i}">${esc(h || `Column ${i+1}`)} · column ${i+1}</option>`).join('');
      column.disabled=run.disabled=false;
      output.textContent=`Loaded ${rows.length-1} rows locally. Select the numeric column and record its source.`;
    } catch(error) {if(!signal.aborted && current===generation && card.isConnected) output.textContent=error.message || 'Could not read CSV.';}
  };
  run.onclick=()=>{
    if(!data) return;
    const index=Number(column.value), rows=data.rows.slice(1), values=[];
    for(const row of rows) {const raw=row[index].trim(); if(!raw) continue; if (!/^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?$/.test(raw)) continue; const value=Number(raw); if(Number.isFinite(value) && Math.abs(value)<=1e15) values.push(value);}
    values.sort((a,b)=>a-b); const n=values.length;
    const mean=n ? values.reduce((a,b)=>a+b,0)/n : null;
    const median=n ? (values[Math.floor((n-1)/2)]+values[Math.floor(n/2)])/2 : null;
    result={file:data.file,sha256:data.sha,source:source.value.trim() || 'Not provided',column:data.rows[0][index],column_index:index,rows:rows.length,valid:n,excluded:rows.length-n,mean,median,min:n?values[0]:null,max:n?values[n-1]:null,method:'Descriptive statistics of decimal numeric cells within ±1e15; no calibration, unit conversion, deduplication or outlier correction.', generated_utc:new Date().toISOString()};
    const fmt=v=>v==null?'—':Number(v.toPrecision(8)).toLocaleString();
    output.innerHTML=`<p><strong>Locally supplied observations</strong> · ${n} valid / ${rows.length} rows · ${rows.length-n} excluded</p><p>Mean ${fmt(mean)} · median ${fmt(median)} · min ${fmt(result.min)} · max ${fmt(result.max)}</p><p class="meta">Source: ${esc(result.source)} · Column: ${esc(result.column)} · SHA-256 ${esc(result.sha256)}. Source and values are not verified by ASTRA.</p>`;
    save.disabled=false;
  };
  save.onclick=()=>{if(!result)return;const url=URL.createObjectURL(new Blob([JSON.stringify(result,null,2)],{type:'application/json'}));const a=document.createElement('a');a.href=url;a.download='astra-observation-analysis.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),10000);};
}
