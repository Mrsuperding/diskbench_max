# -*- coding: utf-8 -*-
"""
流水线节点运行实例数据模型
"""
from .database import get_db_connection


class PipelineNodeRunModel:

    @staticmethod
    def get_by_run(run_id):
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            sql = (
                "SELECT nr.*, n.name AS node_name, n.task_type, n.task_config, "
                "n.timeout_seconds, n.retry_count, n.failure_strategy, "
                "nr.script_execution_id "
                "FROM pipeline_node_runs nr "
                "LEFT JOIN pipeline_nodes n ON n.id = nr.node_id "
                "WHERE nr.run_id = ? ORDER BY nr.id"
            )
            cursor.execute(sql, (run_id,))
            return [dict(r) for r in cursor.fetchall()]
        finally:
            conn.close()

    @staticmethod
    def get_by_id(node_run_id):
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM pipeline_node_runs WHERE id = ?",
                (node_run_id,),
            )
            row = cursor.fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    @staticmethod
    def create(run_id, node_id):
        conn = get_db_connection()
        try:
            cursor = conn.execute(
                "INSERT INTO pipeline_node_runs (run_id, node_id, status) VALUES (?, ?, 'pending')",
                (run_id, node_id),
            )
            conn.commit()
            return cursor.lastrowid
        finally:
            conn.close()

    @staticmethod
    def batch_create(run_id, node_ids):
        conn = get_db_connection()
        try:
            for nid in node_ids:
                conn.execute(
                    "INSERT INTO pipeline_node_runs (run_id, node_id, status) VALUES (?, ?, 'pending')",
                    (run_id, nid),
                )
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def update_status(node_run_id, status, error_msg=None):
        conn = get_db_connection()
        try:
            if status == 'running':
                conn.execute(
                    "UPDATE pipeline_node_runs SET status = ?, started_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (status, node_run_id),
                )
            elif status in ('success', 'failed', 'skipped', 'cancelled', 'force_stopped', 'paused'):
                conn.execute(
                    "UPDATE pipeline_node_runs SET status = ?, finished_at = CURRENT_TIMESTAMP, error_msg = COALESCE(?, error_msg) WHERE id = ?",
                    (status, error_msg, node_run_id),
                )
            else:
                conn.execute(
                    "UPDATE pipeline_node_runs SET status = ? WHERE id = ?",
                    (status, node_run_id),
                )
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def cancel_parallel_group(run_id, node_ids, exclude_node_id):
        """批量取消同组其余节点（race 模式），仅取消 running/pending，返回取消数量"""
        cancel_ids = [nid for nid in node_ids if nid != exclude_node_id]
        if not cancel_ids:
            return 0
        conn = get_db_connection()
        try:
            placeholders = ','.join('?' for _ in cancel_ids)
            cursor = conn.execute(
                f"UPDATE pipeline_node_runs SET status = 'cancelled', "
                f"error_msg = 'parallel_race_cancelled', "
                f"finished_at = CURRENT_TIMESTAMP "
                f"WHERE run_id = ? AND node_id IN ({placeholders}) "
                f"AND status IN ('running', 'pending')",
                (run_id, *cancel_ids),
            )
            conn.commit()
            return cursor.rowcount
        finally:
            conn.close()

    @staticmethod
    def increment_retry(node_run_id):
        conn = get_db_connection()
        try:
            conn.execute(
                "UPDATE pipeline_node_runs SET retry_used = retry_used + 1 WHERE id = ?",
                (node_run_id,),
            )
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def get_ready_nodes(run_id):
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            # serial 边解锁条件：上游 success/skipped，或 race-cancelled
            # （并行组内其他节点先成功，本节点被 race cancel 停掉——视为
            # "等效完成"，否则汇合处的 serial 下游会被 cancelled 上游
            # 永久阻塞，流水线死锁。race cancel 语义见 engine._handle_race_cancel）
            # parallel+race 边【不参与解锁阻塞】：race 边语义是"上游 success 时
            # 取消下游"（_handle_race_cancel），不是启动依赖。下游的启动由其
            # 他 serial 边（如 初始化写→背景卷）解锁；若 race 边也阻塞解锁，
            # 背景卷要等快照链全部跑完才启动，失去并行观测语义。
            sql = (
                "SELECT nr.id AS node_run_id, nr.node_id, n.name, n.task_type, n.task_config, "
                "n.timeout_seconds, n.retry_count, n.failure_strategy "
                "FROM pipeline_node_runs nr "
                "LEFT JOIN pipeline_nodes n ON n.id = nr.node_id "
                "WHERE nr.run_id = ? AND nr.status = 'pending' "
                "AND NOT EXISTS ("
                "  SELECT 1 FROM pipeline_edges e "
                "  JOIN pipeline_node_runs nr2 ON nr2.node_id = e.from_node_id AND nr2.run_id = ? "
                "  WHERE e.to_node_id = nr.node_id "
                "  AND ("
                "    (e.edge_type = 'serial' OR e.edge_type IS NULL) AND nr2.status NOT IN ('success', 'skipped') "
                "    AND NOT (nr2.status = 'cancelled' AND nr2.error_msg = 'parallel_race_cancelled')"
                "    OR"
                "    e.edge_type = 'parallel' AND e.parallel_mode != 'race' "
                "    AND nr2.status NOT IN ('running', 'success', 'skipped')"
                "  )"
                ")"
            )
            cursor.execute(sql, (run_id, run_id))
            return [dict(r) for r in cursor.fetchall()]
        finally:
            conn.close()

    @staticmethod
    def mark_downstream_skipped(run_id, node_id, pipeline_id):
        conn = get_db_connection()
        try:
            downstream = conn.execute(
                "SELECT DISTINCT e.to_node_id FROM pipeline_edges e WHERE e.from_node_id = ? AND e.pipeline_id = ?",
                (node_id, pipeline_id),
            ).fetchall()
            visited = set()
            queue = [r['to_node_id'] for r in downstream]
            while queue:
                current = queue.pop(0)
                if current in visited:
                    continue
                visited.add(current)
                conn.execute(
                    "UPDATE pipeline_node_runs SET status = 'skipped', error_msg = 'aborted_upstream', finished_at = CURRENT_TIMESTAMP WHERE run_id = ? AND node_id = ? AND status = 'pending'",
                    (run_id, current),
                )
                next_down = conn.execute(
                    "SELECT DISTINCT to_node_id FROM pipeline_edges WHERE from_node_id = ? AND pipeline_id = ?",
                    (current, pipeline_id),
                ).fetchall()
                queue.extend(r['to_node_id'] for r in next_down)
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def has_pending_or_running(run_id):
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT COUNT(*) AS cnt FROM pipeline_node_runs WHERE run_id = ? AND status IN ('pending', 'running')",
                (run_id,),
            )
            row = cursor.fetchone()
            return row['cnt'] > 0 if row else False
        finally:
            conn.close()

    @staticmethod
    def get_run_summary(run_id):
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT status, COUNT(*) AS cnt FROM pipeline_node_runs WHERE run_id = ? GROUP BY status",
                (run_id,),
            )
            return {r['status']: r['cnt'] for r in cursor.fetchall()}
        finally:
            conn.close()

    @staticmethod
    def update_script_execution_id(node_run_id, execution_id):
        """关联脚本执行记录到流水线节点运行实例"""
        conn = get_db_connection()
        try:
            conn.execute(
                "UPDATE pipeline_node_runs SET script_execution_id = ? WHERE id = ?",
                (execution_id, node_run_id),
            )
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def update_actual_task_id(node_run_id, actual_task_id):
        """记录实际运行任务ID到流水线节点运行实例（克隆场景下与配置task_id不同）"""
        conn = get_db_connection()
        try:
            conn.execute(
                "UPDATE pipeline_node_runs SET actual_task_id = ? WHERE id = ?",
                (actual_task_id, node_run_id),
            )
            conn.commit()
        finally:
            conn.close()
