from models.database import get_db_connection
conn = get_db_connection()
cursor = conn.cursor()
cursor.execute('SELECT DISTINCT sub_task_id FROM latency_samples WHERE task_id=103')
print('sub_task_ids:', [r[0] for r in cursor.fetchall()])
cursor.execute('SELECT COUNT(*) FROM latency_samples WHERE task_id=103')
print('总记录数:', cursor.fetchone()[0])
cursor.execute('SELECT sub_task_id, COUNT(*) FROM latency_samples WHERE task_id=103 GROUP BY sub_task_id')
print('各子任务记录数:')
for r in cursor.fetchall():
    print(f'  sub_task_id={r[0]}: {r[1]}条')
conn.close()
