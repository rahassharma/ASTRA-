import json, os
with open("lang/en.json", "r") as f: data = json.load(f)
data["sidebar.subtitle"] = "Setup → Analyse → Recommend → Grow"
data["btn.standard"] = "Standard"
data["btn.advanced"] = "Advanced"
data["btn.refresh_weather"] = "Refresh Weather Data"
data["badge.soil_health"] = "Soil Health Score"
data["label.suitability"] = "Suitability from soil data"
data["label.setup_score"] = "Setup analysis score:"
with open("lang/en.json", "w") as f: json.dump(data, f, indent=2, ensure_ascii=False)
