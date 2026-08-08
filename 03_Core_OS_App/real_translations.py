import json

gom_translations = {
    "nav.startup": "सुरुवात",
    "nav.setup": "मांडावळ",
    "nav.placement": "जागो",
    "nav.calibration": "कॅलिब्रेशन",
    "nav.initial": "प्रारंभिक स्थिती",
    "nav.cropselect": "पीक वेंचणूक",
    "nav.dashboard": "डॅशबोर्ड",
    "badge.startup_page": "सुरुवातीचे पान",
    "startup.hero.title": "पयलीं माती समजून घेयात, मागीर योग्य पीक रोवयात.",
    "startup.hero.body": "SoilSense आतां एका योग्य शेतकी प्रवासाचो पाळव दिता. पयलीं तें उपकरणाची मांडावळ करता, मागीर कांय दीस शेताची तपासणी करता, मागीर रोवपाखातीर बरीं पिकां थारायता, आनी पीक वेंचून काडल्या उपरांत तें पीक वाडोवपाखातीर मदत करता.",
    "badge.workflow_summary": "कामाचो सारांश",
    "badge.reset_supported": "रीसेट आदार",
    "badge.soil_analysis_mode": "माती तपासणी",
    "badge.crop_maturity_ring": "पीक वाडपाचें चक्र",
    "badge.price_intelligence": "दर म्हायती",
    "startup.stage.nocrop": "सध्याचो टप्पो: {stage}. आजून पीक वेंचून काडूक ना.",
    "btn.start_setup": "सुरुवातीची मांडावळ सुरू करात",
    "btn.continue_saved": "राखिल्ली मांडावळ फुडें चालू दवरात"
}

mni_translations = {
    "nav.startup": "ꯍꯧꯔꯛꯄ",
    "nav.setup": "ꯁꯦꯠꯑꯞ",
    "nav.placement": "ꯃꯐꯝ",
    "nav.calibration": "ꯀꯦꯂꯤꯕ꯭ꯔꯦꯁꯟ",
    "nav.initial": "ꯑꯍꯥꯟꯕ ꯃꯑꯣꯡ",
    "nav.cropselect": "ꯃꯔꯨ ꯈꯟꯕ",
    "nav.dashboard": "ꯗꯦꯁꯕꯣꯔ꯭ꯗ",
    "badge.startup_page": "ꯍꯧꯔꯛꯄꯒꯤ ꯂꯃꯥꯏ",
    "startup.hero.title": "ꯑꯍꯥꯟꯕꯗ ꯂꯩꯕꯥꯛ ꯈꯪꯕꯤꯌꯨ, ꯃꯊꯪꯗ ꯑꯆꯨꯝꯕ ꯃꯔꯨ ꯊꯥꯕꯤꯌꯨ꯫",
    "startup.hero.body": "SoilSense ꯅ ꯍꯧꯖꯤꯛ ꯆꯨꯝꯕ ꯂꯧꯃꯤꯒꯤ ꯈꯣꯡꯆꯠ ꯑꯃ ꯏꯟꯂꯤ꯫ ꯑꯍꯥꯟꯕꯗ ꯃꯁꯤꯅ ꯈꯨꯠꯂꯥꯏ ꯁꯦꯠꯑꯞ ꯇꯧꯏ, ꯃꯊꯪꯗ ꯃꯁꯤꯅ ꯅꯨꯃꯤꯠ ꯈꯔꯅꯤ ꯂꯧꯕꯨꯛ ꯊꯤꯖꯤꯟꯅꯤ, ꯃꯊꯪꯗ ꯃꯁꯤꯅ ꯊꯥꯅꯕ ꯈ꯭ꯋꯥꯏꯗꯒꯤ ꯐꯕ ꯃꯔꯨꯁꯤꯡ ꯔꯦꯡꯛ ꯇꯧꯏ, ꯑꯃꯁꯨꯡ ꯃꯔꯨ ꯈꯟꯂꯕ ꯃꯇꯨꯡꯗ ꯃꯁꯤꯅ ꯃꯔꯨ ꯑꯗꯨ ꯆꯥꯎꯈꯠꯍꯟꯕꯗ ꯃꯇꯦꯡ ꯄꯥꯡꯏ꯫",
    "badge.workflow_summary": "ꯊꯕꯛꯀꯤ ꯁꯃꯪ",
    "badge.reset_supported": "ꯔꯤꯁꯦꯠ ꯁꯄꯣꯔꯠ",
    "badge.soil_analysis_mode": "ꯂꯩꯕꯥꯛ ꯑꯦꯅꯥꯂꯥꯏꯁꯤꯁ",
    "badge.crop_maturity_ring": "ꯃꯔꯨ ꯆꯥꯎꯈꯠꯄꯒꯤ ꯔꯤꯡ",
    "badge.price_intelligence": "ꯃꯃꯜꯒꯤ ꯃꯇꯦꯡ",
    "startup.stage.nocrop": "ꯍꯧꯖꯤꯛꯀꯤ ꯇꯥꯡꯀꯛ: {stage}. ꯃꯔꯨ ꯈꯟꯗ꯭ꯔꯤ꯫",
    "btn.start_setup": "ꯑꯍꯥꯟꯕ ꯁꯦꯠꯑꯞ ꯍꯧꯕꯤꯌꯨ",
    "btn.continue_saved": "ꯊꯝꯂꯕ ꯊꯕꯛ ꯃꯈꯥ ꯆꯠꯊꯕꯤꯌꯨ"
}

with open("lang/en.json", "r") as f:
    en_data = json.load(f)

for lang, overrides in [('gom', gom_translations), ('mni', mni_translations)]:
    out = {}
    for k, v in en_data.items():
        out[k] = overrides.get(k, v)
    with open(f"lang/{lang}.json", "w") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
