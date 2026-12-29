import json, sys, pathlib, re
root = pathlib.Path(sys.argv[1]); out = {}
for p in sorted(root.rglob('*.md')):
    t = p.read_text(); _, fm, body = t.split('---', 2)
    rec = {}
    for line in fm.strip().splitlines():
        k, v = line.split(':', 1); v = v.strip()
        if v == 'null': v = None
        elif v.startswith('['): v = [x.strip() for x in v[1:-1].split(',') if x.strip()]
        elif k == 'version': v = int(v)
        rec[k] = v
    rec['body'] = body.strip()
    out[rec['id']] = rec
ops = [{"op": "set", "doc_id": k, "data": v} for k, v in out.items()]
json.dump(ops, open(sys.argv[2], 'w'), indent=1)
print(len(ops)); print(json.dumps(out['task-maintenance-plan'], indent=1))
