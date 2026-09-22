#!/usr/bin/env python3
import sys
PATH = "astra_backend.py"
with open(PATH, "r", encoding="utf-8") as f:
    src = f.read()

def replace_once(src, old, new, label):
    n = src.count(old)
    if n != 1:
        print(f"[ABORT] anchor '{label}' found {n} times (expected 1)")
        sys.exit(1)
    return src.replace(old, new, 1)

# 1. Add difflib import next to the other stdlib imports.
old_imp = "import threading\nimport sys\nimport os\nimport ml_engine"
new_imp = "import threading\nimport sys\nimport os\nimport difflib\nimport ml_engine"
src = replace_once(src, old_imp, new_imp, "difflib_import")

# 2. Add state/station mapping + fuzzy resolver helpers right after get_aws_current_conditions().
old_anchor = '''    except Exception as e:
        print(f"[AWS] Failed to read aws_data.json: {e}")
        return {}

# Try parent directory first (local setup), then current directory (Render root directory setup)
_parent_captures'''
new_anchor = '''    except Exception as e:
        print(f"[AWS] Failed to read aws_data.json: {e}")
        return {}

# ----------------------------------------------------------------------------
# State -> station resolution (cityforecast_mapping.json), with fuzzy fallback.
# Lets district/station matching prefer stations that actually belong to the
# farmer's selected state instead of blind substring matching across all of India.
# ----------------------------------------------------------------------------
_STATE_STATION_CACHE = None  # {state_lower: [station_name, ...]}

def _load_state_station_mapping():
    """Load & cache cityforecast_mapping.json as {state_lower: [station names]}."""
    global _STATE_STATION_CACHE
    if _STATE_STATION_CACHE is not None:
        return _STATE_STATION_CACHE
    mapping = {}
    map_path = os.path.join(IMD_CAPTURES_DIR, 'cityforecast_mapping.json')
    try:
        if os.path.exists(map_path):
            with open(map_path, 'r') as f:
                raw = json.load(f)
            rows = raw.get('data', raw) if isinstance(raw, dict) else raw
            if isinstance(rows, list):
                for row in rows:
                    state = str(row.get('states', '')).strip().lower()
                    station = str(row.get('Station_Name', '')).strip()
                    if state and station:
                        mapping.setdefault(state, []).append(station)
    except Exception as e:
        print(f"[IMD] Failed to load cityforecast_mapping.json: {e}")
        mapping = {}
    _STATE_STATION_CACHE = mapping
    return mapping

def _resolve_target_state(region_state):
    """Fuzzy-resolve a farmer-entered state name to a key in the state->station mapping."""
    if not region_state:
        return None
    mapping = _load_state_station_mapping()
    target = region_state.strip().lower()
    if target in mapping:
        return target
    close = difflib.get_close_matches(target, list(mapping.keys()), n=1, cutoff=0.5)
    return close[0] if close else None

def resolve_station_match(target_district, region_state, all_station_names):
    """Resolve target_district to one of all_station_names, preferring stations that belong
    to region_state. Tries exact/-city match, then substring, then difflib fuzzy (cutoff 0.5).
    Falls back to all-India station names only if the state itself cannot be resolved.
    Returns (matched_station_name_or_None, is_live_bool).
    """
    target = (target_district or "").strip().lower()
    if not target:
        return None, False

    resolved_state = _resolve_target_state(region_state)
    scoped_names = None
    if resolved_state:
        state_stations = set(_load_state_station_mapping().get(resolved_state, []))
        scoped_names = [n for n in all_station_names if n in state_stations] or None

    search_pool = scoped_names if scoped_names else list(all_station_names)

    # Pass 1: exact / "-city" match
    for name in search_pool:
        n_lower = name.lower()
        if n_lower == target or n_lower == f"{target}-city":
            return name, True

    # Pass 2: substring match
    for name in search_pool:
        n_lower = name.lower()
        if target in n_lower or n_lower in target:
            return name, True

    # Pass 3: fuzzy match (cutoff 0.5), scoped to state first
    close = difflib.get_close_matches(target, [n.lower() for n in search_pool], n=1, cutoff=0.5)
    if close:
        for name in search_pool:
            if name.lower() == close[0]:
                return name, True

    # If we were scoped to a state and found nothing, retry against all-India station names.
    if scoped_names is not None:
        for name in all_station_names:
            n_lower = name.lower()
            if n_lower == target or n_lower == f"{target}-city" or target in n_lower or n_lower in target:
                return name, True
        close = difflib.get_close_matches(target, [n.lower() for n in all_station_names], n=1, cutoff=0.5)
        if close:
            for name in all_station_names:
                if name.lower() == close[0]:
                    return name, True

    return None, False

# Try parent directory first (local setup), then current directory (Render root directory setup)
_parent_captures'''
src = replace_once(src, old_anchor, new_anchor, "state_station_resolver_helpers")

with open(PATH, "w", encoding="utf-8") as f:
    f.write(src)
print("[OK] state/station fuzzy resolver helpers added.")
