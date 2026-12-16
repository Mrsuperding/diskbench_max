from models.database import get_db_connection
conn = get_db_connection()
cursor = conn.cursor()
cursor.execute('SELECT second FROM latency_samples WHERE task_id=103 ORDER BY second')
seconds = [r[0] for r in cursor.fetchall()]
print(f'原始数据的 second 值共 {len(seconds)} 条:')
print(seconds)
conn.close()
