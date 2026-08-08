#!/usr/bin/env python3
"""
ASTRA Translation Generator v2 - Full 80-key translation for all 22 scheduled languages.
Uses deep_translator with rate-limit protection.
"""
import json, time, os, sys

try:
    from deep_translator import GoogleTranslator
except ImportError:
    sys.exit("Run: pip install deep-translator  then retry.")

LANG_DIR = os.path.join(os.path.dirname(__file__), "lang")
EN_JSON  = os.path.join(LANG_DIR, "en.json")

# All 22 languages (code -> Google Translate target code)
LANGUAGES = {
    "as":  "as",    # Assamese
    "bn":  "bn",    # Bengali
    "brx": "en",    # Bodo - not supported, fallback to English
    "doi": "doi",   # Dogri
    "gu":  "gu",    # Gujarati
    "hi":  "hi",    # Hindi
    "kn":  "kn",    # Kannada
    "ks":  "ur",    # Kashmiri - use Urdu as proxy
    "gom": "gom",   # Konkani
    "mai": "mai",   # Maithili
    "ml":  "ml",    # Malayalam
    "mni": "mni-Mtei",  # Manipuri (Meitei)
    "mr":  "mr",    # Marathi
    "ne":  "ne",    # Nepali
    "or":  "or",    # Odia
    "pa":  "pa",    # Punjabi
    "sa":  "sa",    # Sanskrit
    "sat": "en",    # Santali - not supported, fallback
    "sd":  "sd",    # Sindhi
    "ta":  "ta",    # Tamil
    "te":  "te",    # Telugu
    "ur":  "ur",    # Urdu
}

def translate_batch(texts, target):
    """Translate a list of strings to target language."""
    translator = GoogleTranslator(source='en', target=target)
    results = []
    for text in texts:
        try:
            t = translator.translate(text)
            results.append(t if t else text)
        except Exception as e:
            print(f"    [warn] {e} — keeping English")
            results.append(text)
        time.sleep(0.08)  # 80ms between calls to avoid rate limits
    return results

with open(EN_JSON, 'r', encoding='utf-8') as f:
    en_data = json.load(f)

keys   = list(en_data.keys())
values = list(en_data.values())

print(f"Translating {len(keys)} keys to {len(LANGUAGES)} languages...")
print("=" * 60)

for lang_code, gt_code in LANGUAGES.items():
    out_path = os.path.join(LANG_DIR, f"{lang_code}.json")
    
    if gt_code == "en":
        # Unsupported — write English fallback
        with open(out_path, 'w', encoding='utf-8') as f:
            json.dump(en_data, f, ensure_ascii=False, indent=2)
        print(f"[{lang_code:4}] Fallback to English (language not supported by translator)")
        continue
    
    print(f"[{lang_code:4}] Translating via Google Translate target='{gt_code}'...", end='', flush=True)
    
    try:
        translated_values = translate_batch(values, gt_code)
        result = dict(zip(keys, translated_values))
        with open(out_path, 'w', encoding='utf-8') as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        print(f" Done ({len(result)} keys)")
    except Exception as e:
        print(f"\n  ERROR: {e} — writing English fallback")
        with open(out_path, 'w', encoding='utf-8') as f:
            json.dump(en_data, f, ensure_ascii=False, indent=2)
    
    time.sleep(0.5)  # 500ms between languages

print("=" * 60)
print("All translations complete!")
