import json, sys

fpath = sys.argv[1] if len(sys.argv) > 1 else '/app/data/fio_outputs/72902.txt'

with open(fpath, 'r') as f:
    content = f.read()

text = content.strip()
json_blocks = []
depth = 0
start = None
for i, c in enumerate(text):
    if c == '{':
        if depth == 0:
            start = i
        depth += 1
    elif c == '}':
        depth -= 1
        if depth == 0 and start is not None:
            chunk = text[start:i+1]
            try:
                data = json.loads(chunk)
                if 'jobs' in data:
                    json_blocks.append(data)
            except:
                pass
            start = None

print(f"Found {len(json_blocks)} JSON blocks")
if json_blocks:
    last = json_blocks[-1]
    jobs = last.get('jobs', [])
    if jobs:
        job = jobs[0]
        read_clat = job.get('read', {}).get('clat_ns', {})
        write_clat = job.get('write', {}).get('clat_ns', {})

        print(f"\nRead clat_ns keys: {list(read_clat.keys())}")
        read_pct = read_clat.get('percentile', {})
        print(f"Read percentile keys: {list(read_pct.keys())[:5]}")
        print(f"Read P99: {read_pct.get('99.000000', 'MISSING')}")
        print(f"Read N: {read_clat.get('N', 'MISSING')}")

        print(f"\nWrite clat_ns keys: {list(write_clat.keys())}")
        write_pct = write_clat.get('percentile', {})
        print(f"Write percentile keys: {list(write_pct.keys())[:5]}")
        print(f"Write P99: {write_pct.get('99.000000', 'MISSING')}")
        print(f"Write P999: {write_pct.get('99.900000', 'MISSING')}")
        print(f"Write N: {write_clat.get('N', 'MISSING')}")

        # 关键：模拟 orchestrator 的 pctile 选择逻辑
        pctile = read_clat.get('percentile', {}) or write_clat.get('percentile', {})
        print(f"\nSelected pctile (read or write): keys={list(pctile.keys())[:5]}")
        print(f"Selected P99: {pctile.get('99.000000', 'MISSING')}")
        print(f"Selected P999: {pctile.get('99.900000', 'MISSING')}")
