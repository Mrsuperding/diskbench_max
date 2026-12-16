import requests
r = requests.get('http://127.0.0.1:5000/api/tasks/103/latency_data?max_points=5')
data = r.json()
print(f'返回数据点: {len(data["data"])}')
print(f'original_count: {data["original_count"]}')
print(f'每个点的 second 值:')
for i, d in enumerate(data['data']):
    print(f'  {i}: {d["second"]}')
