"""Fix lat_99=0 records by re-parsing FIO JSON output."""
import sys, os, json, re, glob
sys.path.insert(0, '/app')
os.environ.setdefault('STORAGE_BACKEND', 'mysql')
os.environ.setdefault('MYSQL_HOST', 'host.docker.internal')
os.environ.setdefault('MYSQL_PORT', '3306')
os.environ.setdefault('MYSQL_USER', 'root')
os.environ.setdefault('MYSQL_PASSWORD', '123456')
os.environ.setdefault('MYSQL_DATABASE', 'fio_perf')

from models.database import get_db_connection
from services.fio.v3_parser import FioV3Parser

conn = get_db_connection()
c = conn.cursor()

# Find all lat_99=0 records in task 775
c.execute("SELECT id FROM task_nodes WHERE task_id=775 AND lat_99=0")
rows = c.fetchall()
print(f"Found {len(rows)} records with lat_99=0")

fixed = 0
skipped = 0
for row in rows:
    task_node_id = row['id'] if isinstance(row, dict) else row[0]
    
    file_path = f'/app/data/fio_outputs/{task_node_id}.txt'
    if not os.path.exists(file_path):
        skipped += 1
        continue
    try:
        with open(file_path, 'r') as f:
            content = f.read()
        data = json.loads(content)
    except json.JSONDecodeError:
        try:
            content = re.sub(r',\s*}', '}', content)
            content = re.sub(r',\s*]', ']', content)
            data = json.loads(content)
        except Exception as e:
            print(f"  TN {task_node_id}: JSON parse error: {e}")
            continue
    except Exception as e:
        print(f"  TN {task_node_id}: file read error: {e}")
        continue
    
    summary = FioV3Parser.parse_json_summary(json.dumps(data))
    
    lat_99 = summary.get('lat_p99', 0)
    lat_999 = summary.get('lat_p999', 0)
    lat_9999 = summary.get('lat_p9999', 0)
    lat_max = summary.get('lat_max', 0)
    
    if lat_99 > 0:
        c.execute(
            "UPDATE task_nodes SET lat_99=%s, lat_999=%s, lat_9999=%s, lat_max=%s WHERE id=%s",
            (lat_99, lat_999, lat_9999, lat_max, task_node_id)
        )
        conn.commit()
        fixed += 1
        if fixed % 50 == 0:
            print(f"  Fixed {fixed}/{len(rows)}")

print(f"\nDone: fixed {fixed}/{len(rows)} records")
conn.close()
