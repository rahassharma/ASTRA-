#!/usr/bin/env python3
"""Surgical, exact-string patch script for Core_UI.html. Reads once, applies a list of
(old, new) exact replacements each required to match EXACTLY ONCE, writes once at the end.
Aborts with no write if any anchor is missing or matches more than once."""
import sys

PATH = "Core_UI.html"

with open(PATH, "r", encoding="utf-8") as f:
    src = f.read()

orig_src = src
replacements = []

# 1. Constants near top of <script>
replacements.append((
"    const STORAGE_KEY = 'astra-multistage-ui-v2';\n    const BACKEND_PORTS = [8000, 8001, 8002, 8080];\n",
"    const STORAGE_KEY = 'astra-multistage-ui-v2';\n    const BACKEND_PORTS = [8000, 8001, 8002, 8080];\n"
"    const SAMPLE_INTERVAL_MS = 30 * 60 * 1000; // 30 min per spec -- shorten for demos to see the automatic sampling loop run faster\n"
"    const WATERING_POLL_MS = 8000; // poll cadence for /api/watering/decision\n"
))

# 2. analysisCollectBtn markup -> add Start/Resume + Stop automatic collection buttons and status text
replacements.append((
"""            <div class="hero-actions" style="justify-content:center; margin-top:18px;">
              <div class="row" style="gap:8px;margin-top:24px">
                <button class="primary-btn" id="analysisCollectBtn" data-i18n="btn.collect_sample">Collect Today's
                  Sample</button>
              </div>
            </div>""",
"""            <div class="hero-actions" style="justify-content:center; margin-top:18px;">
              <div class="row" style="gap:8px;margin-top:24px; flex-wrap:wrap; justify-content:center;">
                <button class="primary-btn" id="analysisCollectBtn" data-i18n="btn.collect_sample">Collect Today's
                  Sample</button>
                <button class="ghost-btn" id="analysisStartCollectionBtn">Start/Resume Automatic Collection</button>
                <button class="ghost-btn" id="analysisStopCollectionBtn">Stop Automatic Collection</button>
              </div>
              <p class="soft" id="autoSampleStatusText" style="text-align:center; margin-top:10px; font-size:13px;"></p>
              <p class="soft" style="text-align:center; margin-top:4px; font-size:12px;">"Collect Today's Sample" adds one manual extra reading right now. Automatic sampling every 30 min (SAMPLE_INTERVAL_MS) runs on its own in the background once started.</p>
            </div>"""
))

# 3. Watering override + ask-farmer markup, inserted into the existing water plan card
replacements.append((
"""              <div class="list-item">
                <div style="width: 100%;">
                  <h4 data-i18n="dashboard.temporal.title">Temporal Farm Schedule (Minute-by-Minute)</h4>
                  <p data-i18n="dashboard.temporal.hint" style="margin-bottom: 8px;">Pump timing calculated based on
                    weather and ET0.</p>
                  <div id="temporalScheduleContainer" style="width: 100%;">
                    <!-- Populated by JS -->
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>""",
"""              <div class="list-item">
                <div style="width: 100%;">
                  <h4 data-i18n="dashboard.temporal.title">Temporal Farm Schedule (Minute-by-Minute)</h4>
                  <p data-i18n="dashboard.temporal.hint" style="margin-bottom: 8px;">Pump timing calculated based on
                    weather and ET0.</p>
                  <div id="temporalScheduleContainer" style="width: 100%;">
                    <!-- Populated by JS -->
                  </div>
                </div>
              </div>
              <div class="list-item">
                <div>
                  <h4>Watering control</h4>
                  <p id="wateringOverrideStatusText">Waiting for watering engine status...</p>
                </div>
                <div class="segmented">
                  <button id="wateringAutoBtn" type="button">Auto</button>
                  <button id="wateringForceBtn" type="button">Force Water</button>
                  <button id="wateringPreventBtn" type="button">Prevent Water</button>
                </div>
              </div>
              <div class="list-item" id="askFarmerPrompt" hidden>
                <div>
                  <h4>Farmer decision needed</h4>
                  <p id="askFarmerReasonText"></p>
                  <p id="askFarmerCountdownText" style="font-weight:700;"></p>
                </div>
                <div style="display:flex; gap:10px; flex-wrap:wrap;">
                  <button class="btn" id="askFarmerYesBtn" type="button">Yes, water now</button>
                  <button class="ghost-btn" id="askFarmerNoBtn" type="button">No, wait</button>
                </div>
              </div>
            </div>
          </div>
        </div>"""
))

# 4. IMD live-data badge in the dashboard weather list
replacements.append((
"""      let weatherHtml = `<div class="list-item"><div><h4>No Live Weather</h4><p>IMD data is not currently connected.</p></div><span class="badge warn">Offline</span></div>`;
      if (state.backendData && state.backendData.imd_5day_forecast && state.backendData.imd_5day_forecast.forecast_days && state.backendData.imd_5day_forecast.forecast_days.length > 0) {
        const today = state.backendData.imd_5day_forecast.forecast_days[0];
        weatherHtml = `
          <div class="list-item"><div><h4>Today's IMD Forecast</h4><p>${nf(today.t_max_c, 1)}°C / ${nf(today.t_min_c, 1)}°C, ${nf(today.rain_prob_percent)}% rain prob, ${nf(today.rain_volume_mm, 1)}mm.</p></div><span class="badge blue">Live</span></div>
          <div class="list-item"><div><h4>Soil Demand Impact</h4><p>Net moisture deficit: ${nf(today.net_water_deficit_mm, 1)}mm/day</p></div><span class="badge ${today.net_water_deficit_mm > 0 ? 'warn' : 'ok'}">Impact</span></div>
        `;
      }
      el('weatherList').innerHTML = weatherHtml;""",
"""      let weatherHtml = `<div class="list-item"><div><h4>No Live Weather</h4><p>IMD data is not currently connected.</p></div><span class="badge warn">Offline</span></div>`;
      if (state.backendData && state.backendData.imd_5day_forecast && state.backendData.imd_5day_forecast.forecast_days && state.backendData.imd_5day_forecast.forecast_days.length > 0) {
        const today = state.backendData.imd_5day_forecast.forecast_days[0];
        const isLiveImd = !!state.backendData.imd_5day_forecast.imd_data_is_live;
        weatherHtml = `
          <div class="list-item"><div><h4>Today's IMD Forecast</h4><p>${nf(today.t_max_c, 1)}°C / ${nf(today.t_min_c, 1)}°C, ${nf(today.rain_prob_percent)}% rain prob, ${nf(today.rain_volume_mm, 1)}mm.</p></div><span class="badge ${isLiveImd ? 'ok' : 'warn'}">${isLiveImd ? 'Live IMD data' : 'Estimated -- no IMD station match'}</span></div>
          <div class="list-item"><div><h4>Soil Demand Impact</h4><p>Net moisture deficit: ${nf(today.net_water_deficit_mm, 1)}mm/day</p></div><span class="badge ${today.net_water_deficit_mm > 0 ? 'warn' : 'ok'}">Impact</span></div>
        `;
      }
      el('weatherList').innerHTML = weatherHtml;"""
))

# 5. acquireTelemetry definition, inserted right before refreshLiveData (its first real caller)
replacements.append((
"    async function refreshLiveData() {\n      state.data = acquireTelemetry(0);",
"""    function acquireTelemetry(mode) {
      // The ESP32 WebSocket's onmessage handler (see connectDevice() above) already keeps
      // state.data updated in real time as live readings arrive. This function was called
      // but never defined -- it just needs to hand back a safe snapshot of the current live
      // reading for callers that push it into history / send it onward to the backend.
      // `mode` is accepted for forward compatibility but unused for now.
      return { ...state.data };
    }

    async function refreshLiveData() {
      state.data = acquireTelemetry(0);"""
))

# 6. collectOneDay() -> real automatic 30-min sampling loop + manual "add reading now" action,
#    plus the watering-engine polling / override / ask-farmer functions (module scope).
replacements.append((
"""    function collectOneDay() {
      if (!state.connected || !state.espIp) {
        openModal('Device not connected', 'Connect the live device before initial soil mode can collect data.');
        return;
      }
      if (state.analysisDaysDone >= state.analysisTargetDays) {
        openModal('Analysis complete', 'The initial soil analysis already has enough days. Open the crop selection page next.');
        return;
      }
      const reading = { ...state.data };
      state.analysisHistory.push(reading);
      state.analysisDaysDone += 1;
      saveState();
      render();
      if (state.analysisDaysDone >= state.analysisTargetDays) {
        openModal('Analysis complete', 'Enough data has been collected. SoilSense can now rank the best available crops for sowing.');
      }
    }""",
"""    // ---- Real automatic 30-minute sampling (replaces the old one-click-per-day fake flow) ----
    let analysisSampleTimer = null;
    let activeAnalysisSessionId = null;

    async function startAnalysisCollection() {
      try {
        const res = await fetchWithFallback('/api/analysis-start', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ days: state.analysisTargetDays })
        });
        if (res.ok) {
          const data = await res.json();
          activeAnalysisSessionId = data.session_id || null; // server assigns the real session_id
        }
      } catch (e) {
        console.warn('analysis-start failed:', e);
      }
      state.analysisDaysDone = 0;
      state.analysisHistory = [];
      saveState();
      if (analysisSampleTimer) clearInterval(analysisSampleTimer);
      analysisSampleTimer = setInterval(autoSampleTick, SAMPLE_INTERVAL_MS);
      autoSampleTick(); // take one sample immediately so the farmer sees progress right away
      render();
    }

    function stopAnalysisCollection() {
      if (analysisSampleTimer) {
        clearInterval(analysisSampleTimer);
        analysisSampleTimer = null;
      }
      render();
    }

    async function postSensorReadingAndRefreshProgress(reading) {
      try {
        await fetchWithFallback('/api/sensor-reading', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            moisture_pct: reading.moisture,
            soil_temp_c: reading.soilTemp,
            air_temp_c: reading.airTemp,
            humidity_pct: reading.humidity
          })
        });
      } catch (e) {
        console.warn('sensor-reading POST failed:', e);
      }
      try {
        const statusRes = await fetchWithFallback('/api/analysis-status', { method: 'POST' });
        if (statusRes.ok) {
          const summary = await statusRes.json();
          if (summary && summary.readings_collected !== undefined) {
            state.lastAnalysisSummary = summary;
            state.analysisDaysDone = Math.min(
              Math.round(summary.readings_collected / 25),
              state.analysisTargetDays
            );
          }
        }
      } catch (e) {
        console.warn('analysis-status failed:', e);
      }
      saveState();
      render();
    }

    function autoSampleTick() {
      const reading = acquireTelemetry(0);
      state.analysisHistory.push({ ...reading });
      saveState();
      postSensorReadingAndRefreshProgress(reading);
    }

    function collectOneDay() {
      // Manual "add a reading now" action, layered ON TOP of the automatic SAMPLE_INTERVAL_MS
      // timer above -- not a replacement for it.
      if (!state.connected || !state.espIp) {
        openModal('Device not connected', 'Connect the live device before initial soil mode can collect data.');
        return;
      }
      if (state.analysisDaysDone >= state.analysisTargetDays) {
        openModal('Analysis complete', 'The initial soil analysis already has enough readings. Open the crop selection page next.');
        return;
      }
      autoSampleTick();
    }

    // ---- Watering override / ask-farmer engine polling ----
    let wateringPollTimer = null;
    let askFarmerCountdownTimer = null;
    let wateringStatus = null;

    async function pollWateringStatus() {
      try {
        const res = await fetchWithFallback('/api/watering/decision');
        if (res.ok) wateringStatus = await res.json();
      } catch (e) {
        console.warn('watering decision poll failed:', e);
      }
      renderWatering();
    }

    function startWateringPolling() {
      if (wateringPollTimer) return;
      pollWateringStatus();
      wateringPollTimer = setInterval(pollWateringStatus, WATERING_POLL_MS);
    }

    async function setWateringOverride(mode) {
      try {
        await fetchWithFallback('/api/watering/override', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ override: mode })
        });
      } catch (e) {
        console.warn('watering override failed:', e);
      }
      pollWateringStatus();
    }

    async function respondToFarmerPrompt(answer) {
      try {
        const res = await fetchWithFallback('/api/watering/farmer-response', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ response: answer })
        });
        if (!res.ok && res.status !== 409) {
          console.warn('farmer-response failed with status', res.status);
        }
        // 409 = nothing pending anymore (deadline already elapsed / already answered) -- not an error.
      } catch (e) {
        console.warn('farmer-response failed:', e);
      }
      pollWateringStatus();
    }

    function formatCountdown(seconds) {
      const s = Math.max(0, Math.round(seconds));
      const m = Math.floor(s / 60);
      const r = s % 60;
      return `${m}:${r < 10 ? '0' : ''}${r}`;
    }

    function renderWatering() {
      const wrap = el('wateringOverrideStatusText');
      const askWrap = el('askFarmerPrompt');
      if (!wrap || !askWrap) return; // markup not mounted yet on first tick

      if (askFarmerCountdownTimer) {
        clearInterval(askFarmerCountdownTimer);
        askFarmerCountdownTimer = null;
      }

      if (!wateringStatus) {
        wrap.textContent = 'Waiting for watering engine status...';
        askWrap.hidden = true;
        return;
      }

      ['wateringAutoBtn', 'wateringForceBtn', 'wateringPreventBtn'].forEach(id => el(id).classList.remove('active'));
      const activeBtnId = wateringStatus.override_mode === 'force' ? 'wateringForceBtn'
        : wateringStatus.override_mode === 'prevent' ? 'wateringPreventBtn' : 'wateringAutoBtn';
      el(activeBtnId).classList.add('active');

      const engineState = wateringStatus.state;
      let statusText;
      if (engineState === 'waiting_recheck' && wateringStatus.pending_deadline) {
        const mins = Math.max(0, Math.round((wateringStatus.pending_deadline - Date.now() / 1000) / 60));
        statusText = `Rechecking in ${mins} min -- temperature has dropped, holding off on watering for now.`;
      } else if (engineState === 'asking_farmer') {
        statusText = (wateringStatus.last_decision && wateringStatus.last_decision.reason) || 'Waiting on a farmer decision.';
      } else if (wateringStatus.last_decision) {
        statusText = wateringStatus.last_decision.reason;
      } else {
        statusText = 'No watering decision yet.';
      }
      wrap.textContent = statusText;

      if (engineState === 'asking_farmer' && wateringStatus.pending_deadline) {
        askWrap.hidden = false;
        el('askFarmerReasonText').textContent = (wateringStatus.last_decision && wateringStatus.last_decision.reason) || 'Should the field be watered now?';
        const tick = () => {
          const remaining = wateringStatus.pending_deadline - Date.now() / 1000;
          el('askFarmerCountdownText').textContent = remaining > 0
            ? `Auto-waters in ${formatCountdown(remaining)} if there is no response.`
            : 'Deciding now...';
        };
        tick();
        askFarmerCountdownTimer = setInterval(tick, 1000);
      } else {
        askWrap.hidden = true;
      }
    }"""
))

# 7. renderAnalysis(): reflect real auto-sampling status + button enabled/disabled state
replacements.append((
"""      const profile = getAnalysisProfile();
      const ready = state.analysisDaysDone >= state.analysisTargetDays;
      el('analysisSummaryList').innerHTML = `""",
"""      const profile = getAnalysisProfile();
      const ready = state.analysisDaysDone >= state.analysisTargetDays;
      const autoOn = !!analysisSampleTimer;
      if (el('autoSampleStatusText')) {
        el('autoSampleStatusText').textContent = autoOn
          ? `Automatic sampling is ON -- a new reading is sent to the backend every ${Math.round(SAMPLE_INTERVAL_MS / 60000)} min.`
          : 'Automatic sampling is OFF. Press "Start/Resume Automatic Collection" to begin the 30-min sampling loop.';
      }
      if (el('analysisStartCollectionBtn')) el('analysisStartCollectionBtn').disabled = autoOn;
      if (el('analysisStopCollectionBtn')) el('analysisStopCollectionBtn').disabled = !autoOn;
      el('analysisSummaryList').innerHTML = `"""
))

# 8. startAnalysisBtn handler: actually start the backend session + sampling loop
replacements.append((
"""      }).catch(e => console.warn('force-refresh failed', e));

      navigateTo('analysis');
    });""",
"""      }).catch(e => console.warn('force-refresh failed', e));

      startAnalysisCollection();
      navigateTo('analysis');
    });"""
))

# 9. Event bindings for the new buttons (auto-collection start/stop, watering override, ask-farmer)
replacements.append((
"    el('analysisCollectBtn').addEventListener('click', collectOneDay);\n",
"""    el('analysisCollectBtn').addEventListener('click', collectOneDay);
    el('analysisStartCollectionBtn').addEventListener('click', startAnalysisCollection);
    el('analysisStopCollectionBtn').addEventListener('click', stopAnalysisCollection);
    el('wateringAutoBtn').addEventListener('click', () => setWateringOverride('auto'));
    el('wateringForceBtn').addEventListener('click', () => setWateringOverride('force'));
    el('wateringPreventBtn').addEventListener('click', () => setWateringOverride('prevent'));
    el('askFarmerYesBtn').addEventListener('click', () => respondToFarmerPrompt(true));
    el('askFarmerNoBtn').addEventListener('click', () => respondToFarmerPrompt(false));
"""
))

# 10. Start watering polling on load, and clear all our intervals on page unload.
replacements.append((
"    populateLanguages();\n    render();\n  </script>",
"""    startWateringPolling();

    window.addEventListener('beforeunload', () => {
      if (analysisSampleTimer) clearInterval(analysisSampleTimer);
      if (wateringPollTimer) clearInterval(wateringPollTimer);
      if (askFarmerCountdownTimer) clearInterval(askFarmerCountdownTimer);
    });

    populateLanguages();
    render();
  </script>"""
))

# Apply all replacements, requiring each anchor to match EXACTLY ONCE.
errors = []
for i, (old, new) in enumerate(replacements, start=1):
    count = src.count(old)
    if count != 1:
        errors.append(f"Replacement #{i}: anchor found {count} times (expected 1)")
        continue
    src = src.replace(old, new, 1)

if errors:
    print("ABORTED -- no file written. Errors:")
    for e in errors:
        print(" -", e)
    sys.exit(1)

if src == orig_src:
    print("ABORTED -- no changes were made (unexpected).")
    sys.exit(1)

with open(PATH, "w", encoding="utf-8") as f:
    f.write(src)

print(f"OK -- applied {len(replacements)} replacements successfully.")
