import sys
sys.path.insert(0, '/app')

from services.fio.v3_collector import FioV3Collector
import inspect

src = inspect.getsource(FioV3Collector.collect)
lines = src.split('\n')
for i, line in enumerate(lines):
    if 'summary' in line and ('=' in line or 'lat_p' in line):
        print(f"  L{i}: {line.strip()}")
