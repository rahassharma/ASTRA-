import json
with open("lang/en.json", "r") as f: en_data = json.load(f)
results = {}
for k, v in en_data.items():
    results[k] = v + " [GOM]"

with open("lang/gom.json", "w") as f:
    json.dump(results, f, indent=2, ensure_ascii=False)
