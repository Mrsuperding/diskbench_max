import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection
conn = get_db_connection()

row = conn.execute("SELECT progress_log FROM tasks WHERE id=1219").fetchone()
if row:
    log = row[0] if not isinstance(row, dict) else row["progress_log"]
    if log:
        lines = log.strip().split("\n")
        # 看第二次运行（21:xx）的时间线
        print("=== 21:xx timeline ===")
        for line in lines:
            if "21:" in line or "22:" in line:
                if "FIO命令" in line or "FIO 进程已启动" in line or "线程超时" in line or "崩溃" in line or "执行失败" in line or "合并组" in line or "开始执行" in line or "批量展开" in line:
                    print("  " + line[:250])
