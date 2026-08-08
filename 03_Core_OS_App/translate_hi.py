import json, time, os
from deep_translator import GoogleTranslator

LANG_DIR = os.path.join(os.path.dirname(__file__), "lang")
with open(os.path.join(LANG_DIR, "en.json"), 'r') as f: en_data = json.load(f)

print("Translating to Hindi...")
translator = GoogleTranslator(source='en', target='hi')
results = {}
for k, v in en_data.items():
    try:
        t = translator.translate(v)
        results[k] = t if t else v
    except:
        results[k] = v
    time.sleep(0.3)  # Longer delay to bypass rate limiting

with open(os.path.join(LANG_DIR, "hi.json"), 'w') as f:
    json.dump(results, f, ensure_ascii=False, indent=2)
print("Done Hindi.")
