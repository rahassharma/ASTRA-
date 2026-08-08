import json

new_keys = {
    "startup.stage": "Currently on startup. No crop selected yet.",
    "chip.reset": "Reset supported",
    "chip.soil": "Soil analysis mode",
    "chip.crop": "Crop maturity ring",
    "chip.price": "Price intelligence",
    "trend.moisture_rising": "Moisture rising",
    "trend.moisture_falling": "Moisture falling",
    "trend.moisture_stable": "Moisture stable",
    "trend.tds_increasing": "TDS increasing",
    "trend.tds_easing": "TDS easing",
    "trend.tds_stable": "TDS stable",
    "trend.rain_prob": "Rain prob:",
    "trend.summary.title": "Trend summary",
    "trend.summary.tag": "Trend",
    "trend.forecast.title": "Short forecast",
    "trend.forecast.high_demand": "Water demand may increase over the next cycle.",
    "trend.forecast.mod_demand": "Water demand looks moderate over the next cycle.",
    "trend.forecast.tag": "Forecast",
    "trend.weather.title": "IMD weather impact",
    "trend.weather.max": "Forecast max",
    "trend.weather.rain": "rainfall",
    "trend.weather.hum": "humidity",
    "trend.weather.none": "No IMD weather data connected yet.",
    "trend.weather.tag": "Weather",
    "trend.auto.title": "Automation note",
    "trend.auto.trigger": "If valves are connected, trigger a split irrigation cycle.",
    "trend.auto.no_trigger": "No irrigation trigger is needed right now.",
    "trend.auto.tag": "Auto"
}

with open('/Users/rahassharma/Programming/Research/NCSC_2026-27/ASTRA/03_Core_OS_App/lang/en.json', 'r') as f:
    data = json.load(f)

data.update(new_keys)

with open('/Users/rahassharma/Programming/Research/NCSC_2026-27/ASTRA/03_Core_OS_App/lang/en.json', 'w') as f:
    json.dump(data, f, indent=2, ensure_ascii=False)
