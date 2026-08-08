import json
import re

html_path = "Core_UI.html"
json_path = "lang/en.json"

with open(html_path, "r", encoding="utf-8") as f:
    html = f.read()

with open(json_path, "r", encoding="utf-8") as f:
    en_data = json.load(f)

# 1. Add translations for Static HTML headers without data-i18n
# Let's target some missing static strings.
missing_static = {
    "setup.device.conn": "Device connection",
    "setup.analysis.config": "Analysis configuration",
    "setup.supabase.conn": "Supabase connection",
    "setup.supabase.cloud": "Supabase Cloud DB",
    "setup.workflow.sync": "Workflow sync status",
    "region.calibration": "Regional Calibration",
    "region.setdata": "Set Region Data",
    "help.quick": "Quick help",
    "help.q1": "What does SoilSense do?",
    "help.q2": "When should I reset?",
    "help.q3": "Why is crop selection after analysis?",
    "help.q4": "How does Water Plan work?",
    "help.support": "Support",
    "help.s1": "Email support",
    "help.s2": "What to include",
    "help.s3": "Response use",
    "help.manual": "Proper visual manual",
    "help.m1": "Step 1 — Setup",
    "help.m2": "Step 2 — Soil analysis",
    "help.m3": "Step 3 — Confirm crop",
    "help.m4": "Step 4 — Daily use",
    "modal.info": "Info",
    "btn.fetch_live": "Fetch Live Prices",
}

# Update HTML for these static keys
replacements = [
    ("<h3>Device connection</h3>", '<h3 data-i18n="setup.device.conn">Device connection</h3>'),
    ("<h3>Analysis configuration</h3>", '<h3 data-i18n="setup.analysis.config">Analysis configuration</h3>'),
    ("<h3>Supabase connection</h3>", '<h3 data-i18n="setup.supabase.conn">Supabase connection</h3>'),
    ("<h4>Supabase Cloud DB</h4>", '<h4 data-i18n="setup.supabase.cloud">Supabase Cloud DB</h4>'),
    ("<h4>Workflow sync status</h4>", '<h4 data-i18n="setup.workflow.sync">Workflow sync status</h4>'),
    ("<h2>Regional Calibration</h2>", '<h2 data-i18n="region.calibration">Regional Calibration</h2>'),
    ('<h3 style="margin-bottom:16px;">Set Region Data</h3>', '<h3 style="margin-bottom:16px;" data-i18n="region.setdata">Set Region Data</h3>'),
    ("<h3>Quick help</h3>", '<h3 data-i18n="help.quick">Quick help</h3>'),
    ("<h4>What does SoilSense do?</h4>", '<h4 data-i18n="help.q1">What does SoilSense do?</h4>'),
    ("<h4>When should I reset?</h4>", '<h4 data-i18n="help.q2">When should I reset?</h4>'),
    ("<h4>Why is crop selection after analysis?</h4>", '<h4 data-i18n="help.q3">Why is crop selection after analysis?</h4>'),
    ("<h4>How does Water Plan work?</h4>", '<h4 data-i18n="help.q4">How does Water Plan work?</h4>'),
    ("<h3>Support</h3>", '<h3 data-i18n="help.support">Support</h3>'),
    ("<h4>Email support</h4>", '<h4 data-i18n="help.s1">Email support</h4>'),
    ("<h4>What to include</h4>", '<h4 data-i18n="help.s2">What to include</h4>'),
    ("<h4>Response use</h4>", '<h4 data-i18n="help.s3">Response use</h4>'),
    ("<h3>Proper visual manual</h3>", '<h3 data-i18n="help.manual">Proper visual manual</h3>'),
    ("<h4>Step 1 — Setup</h4>", '<h4 data-i18n="help.m1">Step 1 — Setup</h4>'),
    ("<h4>Step 2 — Soil analysis</h4>", '<h4 data-i18n="help.m2">Step 2 — Soil analysis</h4>'),
    ("<h4>Step 3 — Confirm crop</h4>", '<h4 data-i18n="help.m3">Step 3 — Confirm crop</h4>'),
    ("<h4>Step 4 — Daily use</h4>", '<h4 data-i18n="help.m4">Step 4 — Daily use</h4>'),
    ('<h3 id="modalTitle">Info</h3>', '<h3 id="modalTitle" data-i18n="modal.info">Info</h3>'),
    ('Fetch Live Prices', 'Fetch Live Prices'), # we will use data-i18n on the button in html if missing
]

for old, new in replacements:
    html = html.replace(old, new)

# 2. Dynamic JS Translations
# There are many strings like 'No crop selected yet.'
# We will just replace them directly in the HTML string.
js_replacements = [
    # dashboard
    ("'No crop selected yet.'", "t('dashboard.nocrop', 'No crop selected yet.')"),
    ("'Select a crop from the recommendations tab to track its maturity cycle.'", "t('dashboard.nocrop.hint', 'Select a crop from the recommendations tab to track its maturity cycle.')"),
    ("'No Crop Selected'", "t('dashboard.nocrop.title', 'No Crop Selected')"),
    ("'Go back to recommendations to select a crop and view weather impacts.'", "t('dashboard.nocrop.weather', 'Go back to recommendations to select a crop and view weather impacts.')"),
    ("'Waiting'", "t('badge.waiting', 'Waiting')"),
    ("'Live Mandi prices and revenue estimates will appear here once a crop is tracked.'", "t('dashboard.nocrop.price', 'Live Mandi prices and revenue estimates will appear here once a crop is tracked.')"),
    ("'None'", "t('badge.none', 'None')"),
    ("'You haven\\'t selected a crop yet.'", "t('dashboard.nocrop.summary', 'You haven\\'t selected a crop yet.')"),
    ("'Empty'", "t('badge.empty', 'Empty')"),
    ("'Crop: --'", "t('dashboard.nocrop.badge', 'Crop: --')"),
    ("'The field currently suits the selected crop well. Continue disciplined water and nutrient management.'", "t('dashboard.health.good', 'The field currently suits the selected crop well. Continue disciplined water and nutrient management.')"),
    ("'The crop is viable and stable, but one or two field factors still need regular correction.'", "t('dashboard.health.ok', 'The crop is viable and stable, but one or two field factors still need regular correction.')"),
    ("'The crop is under some pressure. Focus on water balance, salt control and timely intervention.'", "t('dashboard.health.bad', 'The crop is under some pressure. Focus on water balance, salt control and timely intervention.')"),
    ("'<div class=\"chip\">Selected: ${state.selectedCrop}</div>'", "'<div class=\"chip\">' + t('chip.selected', 'Selected:') + ' ${state.selectedCrop}</div>'"),
    ("'<div class=\"chip\">Days left: ${nf(maturity.daysLeft)}</div>'", "'<div class=\"chip\">' + t('chip.daysleft', 'Days left:') + ' ${nf(maturity.daysLeft)}</div>'"),
    ("'<div class=\"chip\">Latest price: ₹${nf(crop.latestPrice)}/q</div>'", "'<div class=\"chip\">' + t('chip.latestprice', 'Latest price: ₹') + '${nf(crop.latestPrice)}/q</div>'"),
    ("'<div class=\"chip\">No live price</div>'", "'<div class=\"chip\">' + t('chip.noprice', 'No live price') + '</div>'"),
    ("'days left'", "t('label.daysleft', 'days left')"),
    
    # renderRegion
    ("'Live AWS Sensor'", "t('label.live_aws', 'Live AWS Sensor')"),
    ("'Farm Location'", "t('label.farm_location', 'Farm Location')"),
    ("'IMD Forecast'", "t('label.imd_forecast', 'IMD Forecast')"),
    ("'Live Mandi'", "t('label.live_mandi', 'Live Mandi')"),
    ("'recommended crops with live prices'", "t('label.reco_prices', 'recommended crops with live prices')"),
    
    # renderAnalysis
    ("'Status'", "t('label.status', 'Status')"),
    ("'Enough data collected for sowing recommendation.'", "t('analysis.status.ready', 'Enough data collected for sowing recommendation.')"),
    ("'Still collecting baseline soil behaviour.'", "t('analysis.status.running', 'Still collecting baseline soil behaviour.')"),
    ("'Running'", "t('badge.running', 'Running')"),
    ("'Average moisture'", "t('label.avg_moisture', 'Average moisture')"),
    ("'Baseline'", "t('badge.baseline', 'Baseline')"),
    ("'Average salinity load'", "t('label.avg_tds', 'Average salinity load')"),
    ("'TDS'", "t('badge.tds', 'TDS')"),
    ("'Average root-zone temperature'", "t('label.avg_temp', 'Average root-zone temperature')"),
    ("'Soil'", "t('badge.soil', 'Soil')"),
    
    # renderDashboard prices/weather
    ("'📡 Live Mandi Price'", "t('label.live_mandi_price', '📡 Live Mandi Price')"),
    ("'📋 Govt MSP Price'", "t('label.govt_msp_price', '📋 Govt MSP Price')"),
    ("'Estimated Gross Value at Harvest'", "t('label.est_gross', 'Estimated Gross Value at Harvest')"),
    ("'Market snapshot'", "t('label.market_snap', 'Market snapshot')"),
    ("'Estimated gross value'", "t('label.est_gross_val', 'Estimated gross value')"),
    ("'No Market Data'", "t('label.no_market', 'No Market Data')"),
    ("'is not trading and has no known MSP.'", "t('label.not_trading', 'is not trading and has no known MSP.')"),
    ("'N/A'", "t('badge.na', 'N/A')"),
    ("'No Live Weather'", "t('label.no_weather', 'No Live Weather')"),
    ("'IMD data is not currently connected.'", "t('label.imd_offline', 'IMD data is not currently connected.')"),
    ("'Offline'", "t('badge.offline', 'Offline')"),
    ("'Today\\'s IMD Forecast'", "t('label.imd_today', 'Today\\'s IMD Forecast')"),
    ("'Soil Demand Impact'", "t('label.soil_impact', 'Soil Demand Impact')"),
    ("'Impact'", "t('badge.impact', 'Impact')"),
    
    # Sensor Grid tags
    ("'Heat stress'", "t('tag.heat_stress', 'Heat stress')"),
    ("'Field normal'", "t('tag.field_normal', 'Field normal')"),
    ("'Needs attention'", "t('tag.needs_attention', 'Needs attention')"),
    ("'Healthy root zone'", "t('tag.healthy_root', 'Healthy root zone')"),
    ("'High humidity'", "t('tag.high_humidity', 'High humidity')"),
    ("'Balanced'", "t('tag.balanced', 'Balanced')"),
    ("'Dry soil'", "t('tag.dry_soil', 'Dry soil')"),
    ("'Wet soil'", "t('tag.wet_soil', 'Wet soil')"),
    ("'Good water level'", "t('tag.good_water', 'Good water level')"),
    ("'High salt pressure'", "t('tag.high_salt', 'High salt pressure')"),
    ("'Low nutrients'", "t('tag.low_nutrients', 'Low nutrients')"),
    ("'Acceptable'", "t('tag.acceptable', 'Acceptable')"),
    ("'Low exposure'", "t('tag.low_exposure', 'Low exposure')"),
    ("'Good exposure'", "t('tag.good_exposure', 'Good exposure')"),
    ("'Crop load'", "t('tag.crop_load', 'Crop load')"),
    ("'Growth tracking'", "t('tag.growth_tracking', 'Growth tracking')"),
    
    # Sensor labels
    ("'Air Temperature'", "t('label.air_temp', 'Air Temperature')"),
    ("'Soil Temperature'", "t('label.soil_temp', 'Soil Temperature')"),
    ("'Humidity'", "t('label.humidity', 'Humidity')"),
    ("'Soil Moisture'", "t('label.soil_moisture', 'Soil Moisture')"),
    ("'Sunlight'", "t('label.sunlight', 'Sunlight')"),
    ("'Water Need'", "t('label.water_need', 'Water Need')"),
    ("'Maturity Progress'", "t('label.maturity_progress', 'Maturity Progress')"),
    
    # Water text
    ("'Prefer sunset or very early morning because of heat.'", "t('water.hot', 'Prefer sunset or very early morning because of heat.')"),
    ("'Early morning or evening for lower evaporation loss.'", "t('water.normal', 'Early morning or evening for lower evaporation loss.')"),
    ("'Give a moderate to strong cycle. The field is drier than the crop target.'", "t('water.dry', 'Give a moderate to strong cycle. The field is drier than the crop target.')"),
    ("'Skip irrigation for now. The field is already above the ideal moisture range.'", "t('water.wet', 'Skip irrigation for now. The field is already above the ideal moisture range.')"),
    ("'Give a moderate cycle. Moisture is close to the target range.'", "t('water.ok', 'Give a moderate cycle. Moisture is close to the target range.')"),
]

for old, new in js_replacements:
    html = html.replace(old, new)

# 3. Dynamic JS Translations with interpolation
# E.g. `${nf(state.selectedCrop)} care dashboard`
# For this script we'll manually replace the couple instances of these using regex to avoid breaking the file.
html = html.replace(
    "`${state.selectedCrop} care dashboard`",
    "t('dashboard.hero_title.dyn', `${state.selectedCrop} care dashboard`)"
)
html = html.replace(
    "`This crop was selected after ${nf(state.analysisDaysDone)} days of initial soil analysis. SoilSense is now tracking growth, water, risk, maturity timing and market position.`",
    "t('dashboard.hero_copy.dyn', `This crop was selected after ${nf(state.analysisDaysDone)} days of initial soil analysis. SoilSense is now tracking growth, water, risk, maturity timing and market position.`)"
)
html = html.replace(
    "`${state.selectedCrop} dynamic maturity window: ${nf(maturity.total)} days total. Crop age tracked: ${nf(state.cropAgeDays)} days. Estimated harvest date: ${maturity.harvestDate}.`",
    "t('maturity.detail.dyn', `${state.selectedCrop} dynamic maturity window: ${nf(maturity.total)} days total. Crop age tracked: ${nf(state.cropAgeDays)} days. Estimated harvest date: ${maturity.harvestDate}.`)"
)

# Merge all new keys to en.json
new_keys = {**missing_static}

# Extract keys dynamically from t('key', 'default') replacements
for old, new in js_replacements:
    # new looks like t('some.key', 'Some Text')
    m = re.search(r"t\('([^']+)', '([^']+)'\)", new)
    if m:
        new_keys[m.group(1)] = m.group(2)

new_keys["dashboard.hero_title.dyn"] = "{crop} care dashboard"
new_keys["dashboard.hero_copy.dyn"] = "This crop was selected after {days} days of initial soil analysis. SoilSense is now tracking growth, water, risk, maturity timing and market position."
new_keys["maturity.detail.dyn"] = "{crop} dynamic maturity window: {total} days total. Crop age tracked: {age} days. Estimated harvest date: {date}."

for k, v in new_keys.items():
    if k not in en_data:
        en_data[k] = v

with open(json_path, "w", encoding="utf-8") as f:
    json.dump(en_data, f, indent=2, ensure_ascii=False)

with open(html_path, "w", encoding="utf-8") as f:
    f.write(html)

print("Refactor complete.")
