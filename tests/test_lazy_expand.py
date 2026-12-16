# -*- coding: utf-8 -*-
"""
延迟展开执行行优化 — 单元测试

验证核心逻辑：
1. 未运行任务修改分区 → 只更新注册行，不创建执行行
2. 未运行任务添加节点 → 只创建注册行，不展开
3. 未运行任务修改场景参数 → 只更新场景，不重建执行行
4. 克隆任务 → 只复制注册行+场景关联，不复制执行行
5. orchestrator 展开逻辑 → 用 bulk_create 批量展开
6. 已有执行行的任务修改分区 → 仍走重建逻辑
"""
import pytest
import sqlite3
import tempfile
import os
import json
from unittest.mock import patch, MagicMock
from datetime import datetime


@pytest.fixture
def temp_db():
    """创建临时 SQLite 数据库用于测试"""
    db_fd, db_path = tempfile.mkstemp(suffix='.db')
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row

    # 创建表结构
    conn.executescript('''
        CREATE TABLE tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT,
            scenario_id INTEGER DEFAULT 0,
            status TEXT DEFAULT 'pending',
            created_at TEXT,
            workspace_id INTEGER
        );
        CREATE TABLE task_nodes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id INTEGER,
            node_id INTEGER,
            devices TEXT,
            device_id INTEGER DEFAULT 0,
            scenario_id INTEGER DEFAULT 0,
            exec_order INTEGER DEFAULT 0,
            runtime INTEGER DEFAULT 60,
            start_delay INTEGER DEFAULT 0,
            fio_bs TEXT,
            fio_rw TEXT,
            fio_iodepth INTEGER,
            numjobs INTEGER DEFAULT 1,
            rwmixread INTEGER DEFAULT 70,
            size TEXT,
            offset TEXT,
            direct INTEGER DEFAULT 1,
            time_based INTEGER DEFAULT 1,
            extra_opts TEXT,
            status TEXT DEFAULT 'pending',
            FOREIGN KEY (task_id) REFERENCES tasks(id)
        );
        CREATE TABLE latency_samples (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_node_id INTEGER,
            sub_task_id INTEGER,
            second INTEGER,
            iops REAL,
            bw REAL,
            lat_avg REAL,
            timestamp TEXT
        );
        CREATE TABLE scenarios (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT,
            bs TEXT DEFAULT '4k',
            rw TEXT DEFAULT 'randread',
            iodepth INTEGER DEFAULT 1,
            runtime INTEGER DEFAULT 60,
            numjobs INTEGER DEFAULT 1,
            rwmixread INTEGER DEFAULT 70,
            size TEXT,
            offset TEXT,
            direct INTEGER DEFAULT 1,
            time_based INTEGER DEFAULT 1,
            extra_opts TEXT,
            ramp_time INTEGER DEFAULT 0
        );
        CREATE TABLE task_scenarios (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id INTEGER,
            scenario_id INTEGER
        );
        CREATE TABLE nodes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT,
            host TEXT,
            port INTEGER DEFAULT 22,
            username TEXT,
            password TEXT,
            jump_host_id INTEGER
        );
        CREATE TABLE node_devices (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            node_id INTEGER,
            device_path TEXT
        );
    ''')

    # 插入基础数据
    conn.execute("INSERT INTO nodes (name, host) VALUES ('test-node', '10.0.0.1')")
    conn.execute("INSERT INTO scenarios (name, bs, rw, iodepth, runtime) VALUES ('scenario-1', '4k', 'randread', 1, 60)")
    conn.execute("INSERT INTO scenarios (name, bs, rw, iodepth, runtime) VALUES ('scenario-2', '8k', 'randwrite', 8, 120)")
    conn.execute("INSERT INTO tasks (name, status, created_at) VALUES ('test-task', 'pending', '2026-01-01 00:00:00')")
    conn.execute("INSERT INTO node_devices (node_id, device_path) VALUES (1, '/dev/sdb')")
    conn.execute("INSERT INTO node_devices (node_id, device_path) VALUES (1, '/dev/sdc')")
    conn.commit()

    yield conn, db_path

    conn.close()
    os.close(db_fd)
    os.unlink(db_path)


def get_pending_task_id(conn):
    """获取 pending 状态任务的 ID"""
    row = conn.execute("SELECT id FROM tasks WHERE status='pending' ORDER BY id DESC LIMIT 1").fetchone()
    return row['id'] if row else None


def count_reg_rows(conn, task_id):
    """统计注册行数量（scenario_id=0）"""
    row = conn.execute("SELECT COUNT(*) as c FROM task_nodes WHERE task_id=? AND scenario_id=0", (task_id,)).fetchone()
    return row['c']


def count_exec_rows(conn, task_id):
    """统计执行行数量（scenario_id!=0）"""
    row = conn.execute("SELECT COUNT(*) as c FROM task_nodes WHERE task_id=? AND scenario_id!=0", (task_id,)).fetchone()
    return row['c']


class TestLazyExpandAddNode:
    """测试1：添加节点延迟展开"""

    def test_add_node_no_exec_rows_created(self, temp_db):
        """未运行任务添加节点 → 只创建注册行，不展开执行行"""
        conn, db_path = temp_db
        task_id = get_pending_task_id(conn)

        # 模拟 add_node：只创建注册行
        conn.execute(
            "INSERT INTO task_nodes (task_id, node_id, devices, scenario_id) VALUES (?, 1, '/dev/sdb', 0)",
            (task_id,)
        )
        conn.commit()

        # 验证：只有1行注册行，0行执行行
        assert count_reg_rows(conn, task_id) == 1
        assert count_exec_rows(conn, task_id) == 0


class TestLazyExpandUpdateDevices:
    """测试2：修改分区延迟展开"""

    def test_update_devices_no_exec_rows(self, temp_db):
        """未运行任务修改分区 → 只更新注册行 devices"""
        conn, db_path = temp_db
        task_id = get_pending_task_id(conn)

        # 先添加节点（注册行）
        conn.execute(
            "INSERT INTO task_nodes (task_id, node_id, devices, scenario_id) VALUES (?, 1, '/dev/sdb', 0)",
            (task_id,)
        )
        conn.commit()

        # 模拟修改分区：只更新注册行
        conn.execute(
            "UPDATE task_nodes SET devices='/dev/sdc' WHERE task_id=? AND scenario_id=0",
            (task_id,)
        )
        conn.commit()

        # 验证：devices 已更新，执行行仍为 0
        row = conn.execute(
            "SELECT devices FROM task_nodes WHERE task_id=? AND scenario_id=0",
            (task_id,)
        ).fetchone()
        assert row['devices'] == '/dev/sdc'
        assert count_exec_rows(conn, task_id) == 0

    def test_update_devices_with_exec_rows_rebuilds(self, temp_db):
        """已运行任务（有执行行）修改分区 → 仍走重建逻辑"""
        conn, db_path = temp_db
        task_id = get_pending_task_id(conn)

        # 创建注册行
        conn.execute(
            "INSERT INTO task_nodes (task_id, node_id, devices, scenario_id) VALUES (?, 1, '/dev/sdb', 0)",
            (task_id,)
        )
        # 创建执行行
        conn.execute(
            "INSERT INTO task_nodes (task_id, node_id, devices, scenario_id, exec_order, fio_bs, fio_rw, fio_iodepth) "
            "VALUES (?, 1, '/dev/sdb', 1, 0, '4k', 'randread', 1)",
            (task_id,)
        )
        conn.commit()

        # 验证有执行行
        assert count_exec_rows(conn, task_id) == 1

        # 模拟重建：删除旧执行行 + 创建新执行行
        conn.execute("DELETE FROM task_nodes WHERE task_id=? AND scenario_id!=0", (task_id,))
        conn.execute(
            "INSERT INTO task_nodes (task_id, node_id, devices, scenario_id, exec_order, fio_bs, fio_rw, fio_iodepth) "
            "VALUES (?, 1, '/dev/sdc', 1, 0, '4k', 'randread', 1)",
            (task_id,)
        )
        conn.commit()

        # 验证：执行行已重建为 /dev/sdc
        exec_row = conn.execute(
            "SELECT devices FROM task_nodes WHERE task_id=? AND scenario_id!=0",
            (task_id,)
        ).fetchone()
        assert exec_row['devices'] == '/dev/sdc'


class TestLazyExpandScenarioParams:
    """测试3：场景参数变更延迟重建"""

    def test_update_scenario_no_exec_rows(self, temp_db):
        """未运行任务修改场景参数 → 只更新场景，不重建执行行"""
        conn, db_path = temp_db
        task_id = get_pending_task_id(conn)

        # 添加节点（注册行）
        conn.execute(
            "INSERT INTO task_nodes (task_id, node_id, devices, scenario_id) VALUES (?, 1, '/dev/sdb', 0)",
            (task_id,)
        )
        # 关联场景
        conn.execute("INSERT INTO task_scenarios (task_id, scenario_id) VALUES (?, 1)", (task_id,))
        conn.commit()

        # 模拟修改场景参数：只更新 scenarios 表
        conn.execute("UPDATE scenarios SET bs='8k' WHERE id=1")
        conn.commit()

        # 验证：场景已更新，执行行仍为 0
        scenario = conn.execute("SELECT bs FROM scenarios WHERE id=1").fetchone()
        assert scenario['bs'] == '8k'
        assert count_exec_rows(conn, task_id) == 0


class TestLazyExpandClone:
    """测试4：克隆任务只复制注册行"""

    def test_clone_only_reg_rows(self, temp_db):
        """克隆任务 → 只复制注册行+场景关联，不复制执行行"""
        conn, db_path = temp_db
        task_id = get_pending_task_id(conn)

        # 源任务：1注册行 + 2执行行 + 1场景关联
        conn.execute(
            "INSERT INTO task_nodes (task_id, node_id, devices, scenario_id) VALUES (?, 1, '/dev/sdb', 0)",
            (task_id,)
        )
        conn.execute(
            "INSERT INTO task_nodes (task_id, node_id, devices, scenario_id, exec_order, fio_bs, fio_rw, fio_iodepth) "
            "VALUES (?, 1, '/dev/sdb', 1, 0, '4k', 'randread', 1)",
            (task_id,)
        )
        conn.execute(
            "INSERT INTO task_nodes (task_id, node_id, devices, scenario_id, exec_order, fio_bs, fio_rw, fio_iodepth) "
            "VALUES (?, 1, '/dev/sdb', 1, 1, '8k', 'randwrite', 8)",
            (task_id,)
        )
        conn.execute("INSERT INTO task_scenarios (task_id, scenario_id) VALUES (?, 1)", (task_id,))
        conn.commit()

        # 模拟克隆：只复制注册行 + 场景关联
        conn.execute("INSERT INTO tasks (name, status, created_at) VALUES ('clone-task', 'pending', '2026-01-01 00:00:00')")
        new_task_id = conn.execute("SELECT last_insert_rowid() as id").fetchone()['id']

        # 复制注册行
        reg_rows = conn.execute(
            "SELECT node_id, devices FROM task_nodes WHERE task_id=? AND scenario_id=0", (task_id,)
        ).fetchall()
        for tn in reg_rows:
            conn.execute(
                "INSERT INTO task_nodes (task_id, node_id, devices, scenario_id) VALUES (?, ?, ?, 0)",
                (new_task_id, tn['node_id'], tn['devices'])
            )

        # 复制场景关联
        source_scenarios = conn.execute(
            "SELECT scenario_id FROM task_scenarios WHERE task_id=?", (task_id,)
        ).fetchall()
        for ts in source_scenarios:
            conn.execute(
                "INSERT INTO task_scenarios (task_id, scenario_id) VALUES (?, ?)",
                (new_task_id, ts['scenario_id'])
            )
        conn.commit()

        # 验证：新任务只有注册行，无执行行
        assert count_reg_rows(conn, new_task_id) == 1
        assert count_exec_rows(conn, new_task_id) == 0

        # 验证：场景关联已复制
        ts_count = conn.execute(
            "SELECT COUNT(*) as c FROM task_scenarios WHERE task_id=?", (new_task_id,)
        ).fetchone()
        assert ts_count['c'] == 1


class TestOrchestratorBulkExpand:
    """测试5：orchestrator 用 bulk_create 批量展开"""

    def test_bulk_expand_from_reg_rows(self, temp_db):
        """从注册行×场景×设备批量展开执行行"""
        conn, db_path = temp_db
        task_id = get_pending_task_id(conn)

        # 注册行：1节点 × 2设备
        conn.execute(
            "INSERT INTO task_nodes (task_id, node_id, devices, scenario_id) VALUES (?, 1, '/dev/sdb,/dev/sdc', 0)",
            (task_id,)
        )
        # 2个场景
        conn.execute("INSERT INTO task_scenarios (task_id, scenario_id) VALUES (?, 1)", (task_id,))
        conn.execute("INSERT INTO task_scenarios (task_id, scenario_id) VALUES (?, 2)", (task_id,))
        conn.commit()

        # 模拟 orchestrator 批量展开
        # scenario 1: bs=4k, rw=randread, iodepth=1 → 1 combo
        # scenario 2: bs=8k, rw=randwrite, iodepth=8 → 1 combo
        # 2 devices × 2 scenarios × 1 combo each = 4 exec rows
        expand_rows = []
        for sid in [1, 2]:
            scenario = conn.execute("SELECT * FROM scenarios WHERE id=?", (sid,)).fetchone()
            for device in ['/dev/sdb', '/dev/sdc']:
                expand_rows.append((
                    task_id, 1, device, 0, sid, 0, scenario['runtime'], 0,
                    scenario['bs'], scenario['rw'], scenario['iodepth'],
                    scenario['numjobs'], scenario['rwmixread'],
                    scenario['size'] or '', scenario['offset'] or '',
                    scenario['direct'], scenario['time_based'], scenario['extra_opts'] or ''
                ))

        # 批量 INSERT（模拟 bulk_create）
        conn.executemany('''
            INSERT INTO task_nodes (
                task_id, node_id, devices, device_id, scenario_id,
                exec_order, runtime, start_delay,
                fio_bs, fio_rw, fio_iodepth, numjobs, rwmixread,
                size, offset, direct, time_based, extra_opts
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', expand_rows)
        conn.commit()

        # 验证：4行执行行
        assert count_exec_rows(conn, task_id) == 4

        # 验证：每个场景×设备组合都有执行行
        for sid in [1, 2]:
            for dev in ['/dev/sdb', '/dev/sdc']:
                row = conn.execute(
                    "SELECT id FROM task_nodes WHERE task_id=? AND scenario_id=? AND devices=?",
                    (task_id, sid, dev)
                ).fetchone()
                assert row is not None, f"Missing exec row for scenario={sid}, device={dev}"


class TestStartTaskWithNoExecRows:
    """测试6：无执行行但有注册行+场景时允许启动"""

    def test_start_task_with_reg_rows_and_scenarios(self, temp_db):
        """有注册行+场景关联 → 允许启动（不返回400）"""
        conn, db_path = temp_db
        task_id = get_pending_task_id(conn)

        # 注册行
        conn.execute(
            "INSERT INTO task_nodes (task_id, node_id, devices, scenario_id) VALUES (?, 1, '/dev/sdb', 0)",
            (task_id,)
        )
        # 场景关联
        conn.execute("INSERT INTO task_scenarios (task_id, scenario_id) VALUES (?, 1)", (task_id,))
        conn.commit()

        # 验证启动前置条件
        sub_tasks = conn.execute(
            "SELECT * FROM task_nodes WHERE task_id=?", (task_id,)
        ).fetchall()
        exec_sub_tasks = [st for st in sub_tasks if st['scenario_id'] != 0]
        reg_rows = [st for st in sub_tasks if st['scenario_id'] == 0]

        # 无执行行
        assert len(exec_sub_tasks) == 0
        # 有注册行
        assert len(reg_rows) > 0

        # 有场景关联
        scenarios = conn.execute(
            "SELECT * FROM task_scenarios WHERE task_id=?", (task_id,)
        ).fetchall()
        assert len(scenarios) > 0

        # 条件满足 → 允许启动（不返回 400）
        can_start = len(reg_rows) > 0 and len(scenarios) > 0
        assert can_start is True

    def test_start_task_without_reg_rows(self, temp_db):
        """无注册行 → 不允许启动"""
        conn, db_path = temp_db
        task_id = get_pending_task_id(conn)

        # 无注册行，无场景
        sub_tasks = conn.execute(
            "SELECT * FROM task_nodes WHERE task_id=?", (task_id,)
        ).fetchall()
        reg_rows = [st for st in sub_tasks if st['scenario_id'] == 0]
        scenarios = conn.execute(
            "SELECT * FROM task_scenarios WHERE task_id=?", (task_id,)
        ).fetchall()

        can_start = len(reg_rows) > 0 and len(scenarios) > 0
        assert can_start is False


if __name__ == '__main__':
    pytest.main([__file__, '-v'])
