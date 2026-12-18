"""Read-only summary of generated synthetic model training data, never model deserialization."""
import csv
import hashlib
import math
from pathlib import Path


def summarize(directory, crops, crop, kind):
    if not isinstance(crop, str) or crop not in crops or kind not in ('price', 'yield'):
        raise ValueError('Unknown crop or dataset.')
    path = Path(directory) / (crop + '_' + kind + '_data.csv')
    if not path.is_file():
        return {'available': False, 'crop': crop, 'kind': kind}
    raw = path.read_bytes()
    if len(raw) > 2_000_000:
        raise ValueError('Synthetic dataset exceeds the analysis limit.')
    try:
        import io
        rows = list(csv.DictReader(io.StringIO(raw.decode('utf-8'))))
    except (UnicodeError, csv.Error):
        raise ValueError('Synthetic dataset could not be read.') from None
    key = kind
    values = []
    for row in rows:
        try:
            v = float(row.get(key, ''))
            if math.isfinite(v): values.append(v)
        except (ValueError, TypeError):
            pass
    values.sort()
    count = len(values)
    median = ((values[(count-1)//2] + values[count//2]) / 2) if count else None
    return {'available': True, 'crop': crop, 'kind': kind, 'source': 'synthetic training data',
            'sha256': hashlib.sha256(raw).hexdigest(), 'rows': len(rows), 'valid': count,
            'missing': len(rows)-count, 'mean': sum(values)/count if count else None,
            'median': median, 'min': values[0] if count else None, 'max': values[-1] if count else None,
            'first_date': rows[0].get('date') if rows else None, 'last_date': rows[-1].get('date') if rows else None}
