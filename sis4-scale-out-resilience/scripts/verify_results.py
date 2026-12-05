"""Recompute nearest-rank percentiles and counts from the saved raw samples."""
import csv,json,math
from pathlib import Path
root=Path(__file__).resolve().parents[1]/'results'
rows=list(csv.DictReader((root/'local-raw.csv').open()))
summary=json.loads((root/'local-summary.json').read_text())
for s in summary:
 group=[r for r in rows if r['mode']==s['mode'] and int(r['repeat'])==s['repeat']]
 assert len(group)==s['requests']
 values=sorted(float(r['latency_ms']) for r in group)
 for name,q in [('p50_ms',.5),('p95_ms',.95),('p99_ms',.99)]:
  assert abs(values[math.ceil(q*len(values))-1]-s[name])<1e-8
 assert sum(r['valid']!='True' for r in group)==s['errors']
 assert abs(len(group)/s['seconds']-s['rps'])<1e-8
print(f'Verified {len(rows)} samples across {len(summary)} runs')
