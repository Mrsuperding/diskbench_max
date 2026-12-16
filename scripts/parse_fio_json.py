import json, re, sys

filepath = sys.argv[1] if len(sys.argv) > 1 else '/app/data/fio_outputs/72902.txt'

with open(filepath, 'r') as f:
    content = f.read()

# FIO JSON may have trailing commas
try:
    data = json.loads(content)
except json.JSONDecodeError:
    content_fixed = re.sub(r',\s*}', '}', content)
    content_fixed = re.sub(r',\s*]', ']', content_fixed)
    data = json.loads(content_fixed)

jobs = data.get('jobs', [])
if jobs:
    job = jobs[0]
    read_clat = job.get('read', {}).get('clat_ns', {})
    write_clat = job.get('write', {}).get('clat_ns', {})
    
    print("=== READ clat_ns ===")
    pct = read_clat.get('percentile', {})
    for k in ['99.000000', '99.900000', '99.990000']:
        print(f"  P{k}: {pct.get(k)}")
    print(f"  max: {read_clat.get('max')}")
    print(f"  min: {read_clat.get('min')}")
    print(f"  mean: {read_clat.get('mean')}")
    print(f"  N: {read_clat.get('N')}")
    
    print("\n=== WRITE clat_ns ===")
    pct = write_clat.get('percentile', {})
    for k in ['99.000000', '99.900000', '99.990000']:
        print(f"  P{k}: {pct.get(k)}")
    print(f"  max: {write_clat.get('max')}")
    print(f"  min: {write_clat.get('min')}")
    print(f"  mean: {write_clat.get('mean')}")
    print(f"  N: {write_clat.get('N')}")
    
    print(f"\nJob name: {job.get('jobname')}")
    print(f"Read IOPS: {job.get('read', {}).get('iops')}")
    print(f"Write IOPS: {job.get('write', {}).get('iops')}")
