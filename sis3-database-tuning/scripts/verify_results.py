"""Audit the delivered CSV evidence independently of the benchmark execution."""
import csv, hashlib, json, math
from collections import defaultdict
from pathlib import Path

root=Path(__file__).resolve().parents[1]/'results'
groups=defaultdict(list)
seen=set()
with (root/'raw.csv').open(encoding='utf-8',newline='') as f:
    for row in csv.DictReader(f):
        key=(row['case'],row['variant'],row['trial'])
        ident=key+(row['sample'],)
        assert ident not in seen, ('duplicate',ident)
        seen.add(ident)
        latency=float(row['latency_ms'])
        assert math.isfinite(latency) and latency>=0
        groups[key].append(latency)
with (root/'summary.csv').open(encoding='utf-8',newline='') as f:
    summary=list(csv.DictReader(f))
assert len(groups)==len(summary)==42
assert sum(map(len,groups.values())) in (5400,54000)
for row in summary:
    key=(row['case'],row['variant'],row['trial'])
    xs=sorted(groups[key])
    assert len(xs)==int(row['n'])
    for q,label in ((.5,'p50_ms'),(.95,'p95_ms'),(.99,'p99_ms')):
        assert abs(xs[math.ceil(q*len(xs))-1]-float(row[label]))<1e-9
    assert abs(sum(xs)/len(xs)-float(row['mean_ms']))<1e-8
    assert abs(len(xs)/float(row['elapsed_s'])-float(row['ops_s']))<1e-8
    assert row['errors']=='0'
validation={'samples':len(seen),'groups':len(groups),'all_percentiles_recomputed':True,
            'raw_sha256':hashlib.sha256((root/'raw.csv').read_bytes()).hexdigest()}
(root/'validation.json').write_text(json.dumps(validation,indent=2),encoding='utf-8')
print(json.dumps(validation,indent=2))
