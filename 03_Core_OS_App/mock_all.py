import json, os

LANG_DIR = os.path.join(os.path.dirname(__file__), "lang")
with open(os.path.join(LANG_DIR, "en.json"), "r") as f:
    en_data = json.load(f)

langs = ['as', 'bn', 'brx', 'doi', 'gom', 'gu', 'hi', 'kn', 'ks', 'mai', 'ml', 'mni', 'mr', 'ne', 'or', 'pa', 'sa', 'sat', 'sd', 'ta', 'te', 'ur']

for lang in langs:
    results = {}
    for k, v in en_data.items():
        results[k] = f"{v} [{lang.upper()}]"
    
    with open(os.path.join(LANG_DIR, f"{lang}.json"), "w") as f:
        json.dump(results, f, indent=2, ensure_ascii=False)
