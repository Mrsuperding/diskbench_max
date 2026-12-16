import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection
conn = get_db_connection()

for tid in [1288, 1294]:
    print("=" * 80)
    print("=== Task {} ===".format(tid))
    print("=" * 80)
    
    row = conn.execute("SELECT id, name, status, error_msg, started_at, finished_at FROM tasks WHERE id=%s" % tid).fetchone()
    if row:
        d = dict(row)
        print("name:", d.get("name"))
        print("status:", d.get("status"))
        print("started_at:", d.get("started_at"))
        print("finished_at:", d.get("finished_at"))
        print()

    # 子任务按 exec_order 分组
    rows = conn.execute("""
        SELECT id, exec_order, fio_bs, fio_rw, fio_iodepth, status, node_id, devices,
               started_at, finished_at, error_msg, iops, bw, lat_avg
        FROM task_nodes WHERE task_id=%s ORDER BY exec_order, id
    """ % tid).fetchall()
    
    from collections import defaultdict
    groups = defaultdict(list)
    for r in rows:
        d = dict(r)
        key = (d.get("exec_order"), d.get("fio_bs"), d.get("fio_rw"), d.get("fio_iodepth"))
        groups[key].append(d)
    
    for key, sts in sorted(groups.items()):
        order, bs, rw, iodepth = key
        status_counts = {}
        for s in sts:
            status_counts[s["status"]] = status_counts.get(s["status"], 0) + 1
        
        print("--- exec_order={}, bs={}, rw={}, iodepth={} ---".format(order, bs, rw, iodepth))
        print("  subtasks: {}, status: {}".format(len(sts), status_counts))
        
        # 看第一个子任务的时间线
        st0 = sts[0]
        print("  first subtask: id={}, node={}, devices={}, started={}, finished={}".format(
            st0.get("id"), st0.get("node_id"), str(st0.get("devices",""))[:30],
            st0.get("started_at"), st0.get("finished_at")))
        
        # 看失败的子任务的 error_msg
        for s in sts:
            if s.get("error_msg"):
                print("  FAILED id={}, node={}, error: {}".format(
                    s["id"], s["node_id"], str(s["error_msg"])[:200]))
                break
        
        # 看所有子时间线
        started_times = sorted(set(s.get("started_at") for s in sts if s.get("started_at")))
        finished_times = sorted(set(s.get("finished_at") for s in sts if s.get("finished_at")))
        print("  started: {} ~ {}".format(started_times[0] if started_times else "N/A", 
                                          started_times[-1] if started_times else "N/A"))
        print("  finished: {} ~ {}".format(finished_times[0] if finished_times else "N/A",
                                           finished_times[-1] if finished_times else "N/A"))
        print()

    # progress_log 关键事件
    row2 = conn.execute("SELECT progress_log FROM tasks WHERE id=%s" % tid).fetchone()
    if row2:
        log = row2[0] if not isinstance(row2, dict) else row2["progress_log"]
        if log:
            lines = log.strip().split("\n")
            print("=== Key events in progress_log ({} lines) ===".format(len(lines)))
            for line in lines:
                if any(kw in line for kw in ["FIO命令", "FIO 进程已启动", "线程超时", "SSH 连接失败", 
                                               "崩溃", "执行失败", "设备锁续租失败", "任务中止",
                                               "SIGTERM", "合并组", "iostat 后台",
                                               "错误", "失败", "超时", "中止", "采集完成",
                                               "增量采集", "无新数据", "已启动", "已结束"]):
                    print("  ", line[:300])
    print()
