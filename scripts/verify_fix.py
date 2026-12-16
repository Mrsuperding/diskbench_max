import sys, json, re
sys.path.insert(0, '/app')

with open('/app/data/fio_outputs/72902.txt', 'r') as f:
    content = f.read()
try:
    data = json.loads(content)
except:
    content = re.sub(r',\s*}', '}', content)
    content = re.sub(r',\s*]', ']', content)
    data = json.loads(content)

from services.fio.v3_parser import FioV3Parser
json_summary = FioV3Parser.parse_json_summary(json.dumps(data))
print("json_summary lat_p99:", json_summary.get('lat_p99'))
print("json_summary lat_p999:", json_summary.get('lat_p999'))
print("json_summary lat_p9999:", json_summary.get('lat_p9999'))

# Simulate v3_collector log path with no hist log
summary = {
    'iops': 54078.48,
    'lat_avg': 2358.82,
}
last_sample = {}
summary['lat_p99'] = last_sample.get('lat_p99', 0) or 0
summary['lat_p999'] = last_sample.get('lat_p999', 0) or 0
summary['lat_p9999'] = last_sample.get('lat_p9999', 0) or 0
summary['lat_max'] = 0

# Fallback to JSON
if json_summary:
    if not summary.get('lat_p99'):
        summary['lat_p99'] = json_summary.get('lat_p99', 0)
    if not summary.get('lat_p999'):
        summary['lat_p999'] = json_summary.get('lat_p999', 0)
    if not summary.get('lat_p9999'):
        summary['lat_p9999'] = json_summary.get('lat_p9999', 0)
    if not summary.get('lat_max'):
        summary['lat_max'] = json_summary.get('lat_max', 0)

print("\nAfter fallback:")
print("summary lat_p99:", summary.get('lat_p99'))
print("summary lat_p999:", summary.get('lat_p999'))
print("summary lat_p9999:", summary.get('lat_p9999'))
print("summary lat_max:", summary.get('lat_max'))
