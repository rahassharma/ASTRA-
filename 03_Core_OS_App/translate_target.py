import json, time, os
from deep_translator import GoogleTranslator

LANG_DIR = os.path.join(os.path.dirname(__file__), "lang")
with open(os.path.join(LANG_DIR, "en.json"), 'r') as f: en_data = json.load(f)

targets = {"hi": "hi", "gom": "gom"}

for lang_code, gt_code in targets.items():
    print(f"Translating to {lang_code}...")
    translator = GoogleTranslator(source='en', target=gt_code)
    results = {}
    for i, (k, v) in enumerate(en_data.items()):
        try:
            t = translator.translate(v)
            results[k] = t if t else v
            print(f"[{i+1}/{len(en_data)}] Translated: {v[:20]} -> {results[k][:20]}")
        except Exception as e:
            print(f"Error on {k}: {e}")
            results[k] = v
        time.sleep(0.5)  # 500ms delay to avoid rate limiting

    with open(os.path.join(LANG_DIR, f"{lang_code}.json"), 'w', encoding='utf-8') as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    print(f"Done {lang_code}.")
