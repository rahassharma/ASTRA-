import json, os
with open("lang/en.json", "r") as f: data = json.load(f)
data.update({
  "badge.startup_page": "Startup Page",
  "badge.workflow_summary": "Workflow Summary",
  "badge.reset_supported": "Reset supported",
  "badge.soil_analysis_mode": "Soil analysis mode",
  "badge.crop_maturity_ring": "Crop maturity ring",
  "badge.price_intelligence": "Price intelligence",
  "nav.startup": "Startup",
  "nav.setup": "Setup",
  "nav.placement": "Placement",
  "nav.calibration": "Calibration",
  "nav.initial": "Initial Mode",
  "nav.cropselect": "Crop Selection",
  "nav.dashboard": "Dashboard",
  "nav.waterplan": "Water Plan",
  "nav.help": "Help",
  "startup.stage.crop": "Current stage: {stage}. Active crop: {crop}.",
  "startup.stage.nocrop": "Current stage: {stage}. No crop selected yet.",
  "btn.continue_saved": "Continue Saved Workflow",
  "btn.continue_stage": "Continue: {stage}"
})
with open("lang/en.json", "w") as f: json.dump(data, f, indent=2, ensure_ascii=False)
