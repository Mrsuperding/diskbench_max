# -*- coding: utf-8 -*-
"""
单元测试：iostat 数据合并到 latency_samples 行

验证：
1. _fetch_iostat_for_merge 正确查询 iostat_samples 并返回映射
2. _merge_iostat_into_rows 正确将 iostat 的 IOPS/BW 覆盖到 latency 行
3. iostat 无数据时 fallback 到 latency_samples 的原值
4. 多子任务场景下按 (sub_task_id, second) 正确合并
5. BW 单位转换 KB/s → MiB/s 正确
6. second × IOSTAT_INTERVAL 对齐正确
7. 降采样路径正确工作
"""
import pytest
import sqlite3
import tempfile
import os
from unittest.mock import patch


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def temp_db():
    """创建临时 SQLite 数据库，包含 latency_samples 和 iostat_samples 表"""
    db_fd, db_path = tempfile.mkstemp(suffix='.db')
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row

    conn.executescript('''
        CREATE TABLE latency_samples (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id INTEGER NOT NULL,
            task_node_id INTEGER,
            sub_task_id INTEGER,
            second INTEGER NOT NULL,
            timestamp TEXT,
            lat_avg REAL,
            lat_p99 REAL,
            lat_p999 REAL,
            lat_p9999 REAL,
            lat_max REAL,
            iops REAL,
            iops_read REAL,
            iops_write REAL,
            bw REAL,
            bw_read REAL,
            bw_write REAL,
            read_lat REAL,
            write_lat REAL
        );

        CREATE TABLE iostat_samples (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id INTEGER NOT NULL,
            sub_task_id INTEGER,
            task_node_id INTEGER DEFAULT 0,
            device TEXT NOT NULL,
            source_device TEXT,
            second INTEGER NOT NULL,
            timestamp TEXT,
            r_iops REAL,
            w_iops REAL,
            r_bw_kbs REAL,
            w_bw_kbs REAL,
            r_await_ms REAL,
            w_await_ms REAL,
            await_ms REAL,
            aqu_sz REAL,
            util_pct REAL,
            tps REAL,
            raw_json TEXT,
            collector_status TEXT DEFAULT 'ok',
            is_valid INTEGER DEFAULT 1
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
            status TEXT DEFAULT 'pending'
        );
    ''')

    yield conn
    conn.close()
    os.close(db_fd)
    os.unlink(db_path)


def _insert_latency(conn, task_id, sub_task_id, second, iops=100, bw=10.0,
                    lat_avg=500, iops_read=50, iops_write=50,
                    bw_read=5.0, bw_write=5.0):
    """插入一条 latency_samples 记录"""
    conn.execute(
        'INSERT INTO latency_samples (task_id, task_node_id, sub_task_id, second, timestamp, '
        'lat_avg, lat_p99, lat_p999, lat_p9999, lat_max, iops, iops_read, iops_write, '
        'bw, bw_read, bw_write, read_lat, write_lat) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (task_id, sub_task_id, sub_task_id, second, f'2024-01-01 00:00:{second:02d}',
         lat_avg, 1000, 2000, 5000, 10000, iops, iops_read, iops_write,
         bw, bw_read, bw_write, lat_avg, lat_avg))
    conn.commit()


def _insert_iostat(conn, task_id, sub_task_id, second, tps=200, r_iops=100, w_iops=100,
                   r_bw_kbs=10240, w_bw_kbs=10240, is_valid=1):
    """插入一条 iostat_samples 记录"""
    conn.execute(
        'INSERT INTO iostat_samples (task_id, sub_task_id, task_node_id, device, source_device, '
        'second, timestamp, r_iops, w_iops, r_bw_kbs, w_bw_kbs, r_await_ms, w_await_ms, '
        'await_ms, aqu_sz, util_pct, tps, raw_json, collector_status, is_valid) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (task_id, sub_task_id, sub_task_id, 'sdb', 'sdb', second,
         f'2024-01-01 00:00:{second:02d}', r_iops, w_iops, r_bw_kbs, w_bw_kbs,
         0.5, 0.5, 0.5, 1, 50, tps, '{}', 'ok', is_valid))
    conn.commit()


# ---------------------------------------------------------------------------
# Tests: _fetch_iostat_for_merge — single sub_task_id
# ---------------------------------------------------------------------------

class TestFetchIostatSingleSubTask:
    """单子任务场景的 iostat 查询"""

    def test_basic_fetch(self, temp_db):
        """基本查询：返回 {second: iostat_dict}"""
        from routes.tasks.task_charts import _fetch_iostat_for_merge
        cursor = temp_db.cursor()
        _insert_iostat(temp_db, task_id=1, sub_task_id=10, second=0)
        _insert_iostat(temp_db, task_id=1, sub_task_id=10, second=1)
        _insert_iostat(temp_db, task_id=1, sub_task_id=10, second=2)

        result = _fetch_iostat_for_merge(cursor, task_id=1, sub_task_id=10)

        assert len(result) == 3
        assert 0 in result
        assert 1 in result
        assert 2 in result
        assert result[0]['iops'] == 200  # tps
        assert result[0]['iops_read'] == 100  # r_iops
        assert result[0]['iops_write'] == 100  # w_iops

    def test_bw_conversion_kb_to_mib(self, temp_db):
        """BW 单位转换：KB/s → MiB/s"""
        from routes.tasks.task_charts import _fetch_iostat_for_merge
        cursor = temp_db.cursor()
        # r_bw_kbs=10240, w_bw_kbs=10240 → total 20480 KB/s = 20 MiB/s
        _insert_iostat(temp_db, task_id=1, sub_task_id=10, second=0,
                       r_bw_kbs=10240, w_bw_kbs=10240)

        result = _fetch_iostat_for_merge(cursor, task_id=1, sub_task_id=10)

        assert result[0]['bw'] == pytest.approx(20.0, abs=0.01)
        assert result[0]['bw_read'] == pytest.approx(10.0, abs=0.01)
        assert result[0]['bw_write'] == pytest.approx(10.0, abs=0.01)

    def test_no_iostat_data_returns_empty(self, temp_db):
        """iostat 无数据时返回空 dict"""
        from routes.tasks.task_charts import _fetch_iostat_for_merge
        cursor = temp_db.cursor()
        result = _fetch_iostat_for_merge(cursor, task_id=999, sub_task_id=999)
        assert result == {}

    def test_fallback_to_sub_task_id(self, temp_db):
        """task_node_id 无数据时 fallback 到 sub_task_id"""
        from routes.tasks.task_charts import _fetch_iostat_for_merge
        cursor = temp_db.cursor()
        # 只写 sub_task_id，不写 task_node_id (task_node_id 默认 0)
        conn = temp_db
        conn.execute(
            'INSERT INTO iostat_samples (task_id, sub_task_id, task_node_id, device, second, '
            'timestamp, tps, r_iops, w_iops, r_bw_kbs, w_bw_kbs, collector_status) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (1, 10, 0, 'sdb', 0, '2024-01-01 00:00:00', 300, 150, 150, 5120, 5120, 'ok'))
        conn.commit()

        result = _fetch_iostat_for_merge(cursor, task_id=1, sub_task_id=10)
        assert len(result) == 1
        assert result[0]['iops'] == 300

    def test_resolution_downsampling(self, temp_db):
        """降采样：resolution=5 时按 5 秒桶聚合"""
        from routes.tasks.task_charts import _fetch_iostat_for_merge
        cursor = temp_db.cursor()
        for sec in range(10):
            _insert_iostat(temp_db, task_id=1, sub_task_id=10, second=sec,
                           tps=100 + sec)

        result = _fetch_iostat_for_merge(cursor, task_id=1, sub_task_id=10, resolution=5)
        # 10 秒 / 5 = 2 个桶
        assert len(result) == 2
        # 桶 0: seconds 0-4, avg tps = (100+101+102+103+104)/5 = 102
        bucket_0 = result[0]
        assert bucket_0['iops'] == pytest.approx(102, abs=0.1)
        # 桶 5: seconds 5-9, avg tps = (105+106+107+108+109)/5 = 107
        bucket_5 = result[5]
        assert bucket_5['iops'] == pytest.approx(107, abs=0.1)

    def test_time_clause_filtering(self, temp_db):
        """time_clause 过滤：只查指定 second 范围"""
        from routes.tasks.task_charts import _fetch_iostat_for_merge
        cursor = temp_db.cursor()
        for sec in range(10):
            _insert_iostat(temp_db, task_id=1, sub_task_id=10, second=sec)

        result = _fetch_iostat_for_merge(
            cursor, task_id=1, sub_task_id=10,
            time_clause=' AND second >= ? AND second <= ?',
            time_params=[3, 5])

        assert len(result) == 3
        assert 3 in result
        assert 4 in result
        assert 5 in result
        assert 0 not in result
        assert 9 not in result


# ---------------------------------------------------------------------------
# Tests: _fetch_iostat_for_merge — multi sub_task_ids
# ---------------------------------------------------------------------------

class TestFetchIostatMultiSubTask:
    """多子任务场景的 iostat 查询"""

    def test_multi_sub_task_returns_tuple_keys(self, temp_db):
        """多子任务返回 {(sub_task_id, second): iostat_dict}"""
        from routes.tasks.task_charts import _fetch_iostat_for_merge
        cursor = temp_db.cursor()
        _insert_iostat(temp_db, task_id=1, sub_task_id=10, second=0, tps=100)
        _insert_iostat(temp_db, task_id=1, sub_task_id=10, second=1, tps=110)
        _insert_iostat(temp_db, task_id=1, sub_task_id=20, second=0, tps=200)
        _insert_iostat(temp_db, task_id=1, sub_task_id=20, second=1, tps=210)

        result = _fetch_iostat_for_merge(
            cursor, task_id=1, sub_task_ids=[10, 20])

        assert len(result) == 4
        assert (10, 0) in result
        assert (10, 1) in result
        assert (20, 0) in result
        assert (20, 1) in result
        assert result[(10, 0)]['iops'] == 100
        assert result[(20, 1)]['iops'] == 210

    def test_multi_sub_task_no_data(self, temp_db):
        """多子任务 iostat 无数据时返回空 dict"""
        from routes.tasks.task_charts import _fetch_iostat_for_merge
        cursor = temp_db.cursor()
        result = _fetch_iostat_for_merge(
            cursor, task_id=999, sub_task_ids=[10, 20])
        assert result == {}

    def test_multi_sub_task_resolution(self, temp_db):
        """多子任务 + 降采样：按 (sub_task_id, bucket) 分组"""
        from routes.tasks.task_charts import _fetch_iostat_for_merge
        cursor = temp_db.cursor()
        for sec in range(6):
            _insert_iostat(temp_db, task_id=1, sub_task_id=10, second=sec, tps=100+sec)
            _insert_iostat(temp_db, task_id=1, sub_task_id=20, second=sec, tps=200+sec)

        result = _fetch_iostat_for_merge(
            cursor, task_id=1, sub_task_ids=[10, 20], resolution=3)

        # 6 seconds / 3 = 2 buckets per sub_task → 4 total
        assert len(result) == 4
        # bucket 0 for sub_task 10: avg(100,101,102) = 101
        assert result[(10, 0)]['iops'] == pytest.approx(101, abs=0.1)
        # bucket 3 for sub_task 10: avg(103,104,105) = 104
        assert result[(10, 3)]['iops'] == pytest.approx(104, abs=0.1)
        # bucket 0 for sub_task 20: avg(200,201,202) = 201
        assert result[(20, 0)]['iops'] == pytest.approx(201, abs=0.1)


# ---------------------------------------------------------------------------
# Tests: _merge_iostat_into_rows
# ---------------------------------------------------------------------------

class TestMergeIostatIntoRows:
    """合并 iostat 数据到 latency 行"""

    def test_merge_overwrites_iops_bw(self):
        """iostat 数据覆盖 latency 行的 iops/bw（iostat 优先）"""
        from routes.tasks.task_charts import _merge_iostat_into_rows
        rows = [
            {'second': 0, 'iops': 100, 'bw': 10.0, 'iops_read': 50, 'iops_write': 50,
             'bw_read': 5.0, 'bw_write': 5.0, 'lat_avg': 500},
            {'second': 1, 'iops': None, 'bw': None, 'iops_read': None, 'iops_write': None,
             'bw_read': None, 'bw_write': None, 'lat_avg': 510},
        ]
        iostat_map = {
            0: {'iops': 200, 'iops_read': 100, 'iops_write': 100,
                'bw': 20.0, 'bw_read': 10.0, 'bw_write': 10.0, 'is_valid': True},
            1: {'iops': 220, 'iops_read': 110, 'iops_write': 110,
                'bw': 22.0, 'bw_read': 11.0, 'bw_write': 11.0, 'is_valid': True},
        }

        result = _merge_iostat_into_rows(rows, iostat_map)

        # second 0: iostat 有非零值 → 覆盖
        assert result[0]['iops'] == 200
        assert result[0]['bw'] == 20.0
        assert result[0]['iops_read'] == 100
        assert result[0]['bw_write'] == 10.0
        # latency 字段不变
        assert result[0]['lat_avg'] == 500
        # second 1: iostat 有非零值 → 覆盖 NULL
        assert result[1]['iops'] == 220
        assert result[1]['bw'] == 22.0

    def test_merge_preserves_latency_fields(self):
        """合并后时延字段不变"""
        from routes.tasks.task_charts import _merge_iostat_into_rows
        rows = [
            {'second': 0, 'iops': 100, 'bw': 10.0,
             'lat_avg': 500, 'lat_p99': 1000, 'lat_p999': 2000,
             'lat_p9999': 5000, 'lat_max': 10000,
             'read_lat': 480, 'write_lat': 520},
        ]
        iostat_map = {
            0: {'iops': 200, 'iops_read': 100, 'iops_write': 100,
                'bw': 20.0, 'bw_read': 10.0, 'bw_write': 10.0},
        }

        result = _merge_iostat_into_rows(rows, iostat_map)

        assert result[0]['lat_avg'] == 500
        assert result[0]['lat_p99'] == 1000
        assert result[0]['lat_p999'] == 2000
        assert result[0]['lat_p9999'] == 5000
        assert result[0]['lat_max'] == 10000
        assert result[0]['read_lat'] == 480
        assert result[0]['write_lat'] == 520

    def test_merge_skip_zero_iops(self):
        """is_valid=False 时不覆盖（解析失败/FIO 未启动）"""
        from routes.tasks.task_charts import _merge_iostat_into_rows
        rows = [
            {'second': 0, 'iops': None, 'bw': None, 'iops_read': None, 'iops_write': None,
             'bw_read': None, 'bw_write': None},
        ]
        iostat_map = {
            0: {'iops': 0, 'iops_read': 0, 'iops_write': 0,
                'bw': 0.0, 'bw_read': 0.0, 'bw_write': 0.0, 'is_valid': False},
        }

        result = _merge_iostat_into_rows(rows, iostat_map)

        # is_valid=False → 不覆盖，保持 NULL
        assert result[0]['iops'] is None
        assert result[0]['bw'] is None

    def test_merge_empty_iostat_fallback(self):
        """iostat 无数据时保留 latency 原值"""
        from routes.tasks.task_charts import _merge_iostat_into_rows
        rows = [
            {'second': 0, 'iops': 100, 'bw': 10.0, 'iops_read': 50, 'iops_write': 50,
             'bw_read': 5.0, 'bw_write': 5.0},
        ]

        result = _merge_iostat_into_rows(rows, {})

        assert result[0]['iops'] == 100
        assert result[0]['bw'] == 10.0
        assert result[0]['iops_read'] == 50

    def test_merge_partial_match(self):
        """部分 second 有 iostat 数据：iostat 覆盖匹配行，无匹配保留原值"""
        from routes.tasks.task_charts import _merge_iostat_into_rows
        rows = [
            {'second': 0, 'iops': 100, 'bw': 10.0, 'iops_read': 50, 'iops_write': 50,
             'bw_read': 5.0, 'bw_write': 5.0},
            {'second': 1, 'iops': None, 'bw': None, 'iops_read': None, 'iops_write': None,
             'bw_read': None, 'bw_write': None},
            {'second': 2, 'iops': 120, 'bw': 12.0, 'iops_read': 60, 'iops_write': 60,
             'bw_read': 6.0, 'bw_write': 6.0},
        ]
        iostat_map = {
            1: {'iops': 220, 'iops_read': 110, 'iops_write': 110,
                'bw': 22.0, 'bw_read': 11.0, 'bw_write': 11.0, 'is_valid': True},
        }

        result = _merge_iostat_into_rows(rows, iostat_map)

        # second 0: 无 iostat → 保留原值
        assert result[0]['iops'] == 100
        assert result[0]['bw'] == 10.0
        # second 1: iostat 覆盖 NULL
        assert result[1]['iops'] == 220
        assert result[1]['bw'] == 22.0
        # second 2: 无 iostat → 保留原值
        assert result[2]['iops'] == 120
        assert result[2]['bw'] == 12.0

    def test_merge_multi_sub(self):
        """多子任务模式：iostat 覆盖所有匹配行"""
        from routes.tasks.task_charts import _merge_iostat_into_rows
        rows = [
            {'second': 0, 'sub_task_id': 10, 'iops': 100, 'bw': 10.0,
             'iops_read': 50, 'iops_write': 50, 'bw_read': 5.0, 'bw_write': 5.0},
            {'second': 0, 'sub_task_id': 20, 'iops': None, 'bw': None,
             'iops_read': None, 'iops_write': None, 'bw_read': None, 'bw_write': None},
            {'second': 1, 'sub_task_id': 10, 'iops': 110, 'bw': 11.0,
             'iops_read': 55, 'iops_write': 55, 'bw_read': 5.5, 'bw_write': 5.5},
        ]
        iostat_map = {
            (10, 0): {'iops': 300, 'iops_read': 150, 'iops_write': 150,
                      'bw': 30.0, 'bw_read': 15.0, 'bw_write': 15.0, 'is_valid': True},
            (20, 0): {'iops': 400, 'iops_read': 200, 'iops_write': 200,
                      'bw': 40.0, 'bw_read': 20.0, 'bw_write': 20.0, 'is_valid': True},
        }

        result = _merge_iostat_into_rows(rows, iostat_map, multi_sub=True)

        # (10, 0): iostat → 覆盖
        assert result[0]['iops'] == 300
        assert result[0]['bw'] == 30.0
        # (20, 0): iostat → 覆盖 NULL
        assert result[1]['iops'] == 400
        assert result[1]['bw'] == 40.0
        # (10, 1): 无 iostat → 保留原值
        assert result[2]['iops'] == 110
        assert result[2]['bw'] == 11.0

    def test_merge_multi_sub_partial_fallback(self):
        """多子任务模式：部分子任务有 iostat，iostat 覆盖匹配行"""
        from routes.tasks.task_charts import _merge_iostat_into_rows
        rows = [
            {'second': 0, 'sub_task_id': 10, 'iops': None, 'bw': None,
             'iops_read': None, 'iops_write': None, 'bw_read': None, 'bw_write': None},
            {'second': 0, 'sub_task_id': 20, 'iops': 200, 'bw': 20.0,
             'iops_read': 100, 'iops_write': 100, 'bw_read': 10.0, 'bw_write': 10.0},
        ]
        iostat_map = {
            (10, 0): {'iops': 300, 'iops_read': 150, 'iops_write': 150,
                      'bw': 30.0, 'bw_read': 15.0, 'bw_write': 15.0, 'is_valid': True},
            # sub_task 20 has no iostat data
        }

        result = _merge_iostat_into_rows(rows, iostat_map, multi_sub=True)

        assert result[0]['iops'] == 300  # NULL → filled
        assert result[1]['iops'] == 200  # 无 iostat → 保留原值


# ---------------------------------------------------------------------------
# Tests: IOSTAT_INTERVAL alignment
# ---------------------------------------------------------------------------

class TestIostatIntervalAlignment:
    """验证 iostat second × IOSTAT_INTERVAL 对齐"""

    def test_interval_1s_alignment(self, temp_db):
        """IOSTAT_INTERVAL=1 时 second 直接对齐"""
        from routes.tasks.task_charts import _fetch_iostat_for_merge
        cursor = temp_db.cursor()
        _insert_iostat(temp_db, task_id=1, sub_task_id=10, second=0)
        _insert_iostat(temp_db, task_id=1, sub_task_id=10, second=1)
        _insert_iostat(temp_db, task_id=1, sub_task_id=10, second=5)

        result = _fetch_iostat_for_merge(cursor, task_id=1, sub_task_id=10)

        # IOSTAT_INTERVAL=1, so second * 1 = second
        assert 0 in result
        assert 1 in result
        assert 5 in result

    def test_interval_5s_alignment(self, temp_db):
        """resolution=5 时降采样到 5 秒桶"""
        from routes.tasks.task_charts import _fetch_iostat_for_merge
        cursor = temp_db.cursor()
        _insert_iostat(temp_db, task_id=1, sub_task_id=10, second=0)
        _insert_iostat(temp_db, task_id=1, sub_task_id=10, second=1)
        _insert_iostat(temp_db, task_id=1, sub_task_id=10, second=2)

        result = _fetch_iostat_for_merge(cursor, task_id=1, sub_task_id=10, resolution=5)

        # resolution=5: second 0,1,2 → FLOOR(second/5)*5 = 0
        # 所有 3 条聚合到 second=0
        assert 0 in result
        assert len(result) == 1


# ---------------------------------------------------------------------------
# Tests: End-to-end merge with DB
# ---------------------------------------------------------------------------

class TestEndToEndMerge:
    """端到端合并测试：latency + iostat → 合并结果"""

    def test_single_sub_task_e2e(self, temp_db):
        """单子任务：iostat 覆盖 latency 的 IOPS/BW"""
        from routes.tasks.task_charts import _fetch_iostat_for_merge, _merge_iostat_into_rows
        cursor = temp_db.cursor()

        # latency: second 0 有值, second 1 IOPS=NULL
        _insert_latency(temp_db, task_id=1, sub_task_id=10, second=0, iops=100, bw=10.0)
        _insert_latency(temp_db, task_id=1, sub_task_id=10, second=1, iops=None, bw=None)

        # iostat: tps=200, r_bw_kbs=10240, w_bw_kbs=10240 → bw=20.0
        _insert_iostat(temp_db, task_id=1, sub_task_id=10, second=0, tps=200)
        _insert_iostat(temp_db, task_id=1, sub_task_id=10, second=1, tps=220)

        # Query latency
        cursor.execute(
            'SELECT second, timestamp, lat_avg, iops, iops_read, iops_write, '
            'bw, bw_read, bw_write FROM latency_samples WHERE task_id=? AND task_node_id=? '
            'ORDER BY second', (1, 10))
        rows = [dict(r) for r in cursor.fetchall()]

        # Fetch iostat
        iostat_map = _fetch_iostat_for_merge(cursor, task_id=1, sub_task_id=10)

        # Merge
        rows = _merge_iostat_into_rows(rows, iostat_map)

        # second 0: iostat 覆盖
        assert rows[0]['iops'] == 200  # from iostat tps
        assert rows[0]['bw'] == pytest.approx(20.0, abs=0.01)
        assert rows[0]['lat_avg'] == 500  # from latency, unchanged
        # second 1: iostat 覆盖 NULL
        assert rows[1]['iops'] == 220
        assert rows[1]['bw'] == pytest.approx(20.0, abs=0.01)

    def test_no_iostat_fallback_e2e(self, temp_db):
        """无 iostat 数据时 fallback 到 latency 原值"""
        from routes.tasks.task_charts import _fetch_iostat_for_merge, _merge_iostat_into_rows
        cursor = temp_db.cursor()

        _insert_latency(temp_db, task_id=1, sub_task_id=10, second=0, iops=100, bw=10.0)

        cursor.execute(
            'SELECT second, iops, bw, lat_avg FROM latency_samples '
            'WHERE task_id=? AND task_node_id=? ORDER BY second', (1, 10))
        rows = [dict(r) for r in cursor.fetchall()]

        iostat_map = _fetch_iostat_for_merge(cursor, task_id=1, sub_task_id=10)
        assert iostat_map == {}

        rows = _merge_iostat_into_rows(rows, iostat_map)

        assert rows[0]['iops'] == 100  # fallback to latency
        assert rows[0]['bw'] == 10.0

    def test_multi_sub_task_e2e(self, temp_db):
        """多子任务：iostat 覆盖每个子任务的 IOPS/BW"""
        from routes.tasks.task_charts import _fetch_iostat_for_merge, _merge_iostat_into_rows
        cursor = temp_db.cursor()

        # latency: sub_task 10 有值, sub_task 20 IOPS=NULL
        _insert_latency(temp_db, task_id=1, sub_task_id=10, second=0, iops=100, bw=10.0)
        _insert_latency(temp_db, task_id=1, sub_task_id=20, second=0, iops=None, bw=None)

        # iostat for sub_task 10 and 20
        _insert_iostat(temp_db, task_id=1, sub_task_id=10, second=0, tps=300)
        _insert_iostat(temp_db, task_id=1, sub_task_id=20, second=0, tps=400)

        cursor.execute(
            'SELECT task_node_id as sub_task_id, second, iops, bw, lat_avg '
            'FROM latency_samples WHERE task_id=? AND task_node_id IN (?, ?) '
            'ORDER BY second', (1, 10, 20))
        rows = [dict(r) for r in cursor.fetchall()]

        iostat_map = _fetch_iostat_for_merge(
            cursor, task_id=1, sub_task_ids=[10, 20])

        rows = _merge_iostat_into_rows(rows, iostat_map, multi_sub=True)

        # sub_task 10: iostat 覆盖
        assert rows[0]['iops'] == 300
        # sub_task 20: iostat 覆盖 NULL
        assert rows[1]['iops'] == 400

    def test_partial_iostat_coverage_e2e(self, temp_db):
        """部分秒有 iostat：只覆盖匹配的 second，其余保留原值"""
        from routes.tasks.task_charts import _fetch_iostat_for_merge, _merge_iostat_into_rows
        cursor = temp_db.cursor()

        # latency: 3 seconds, second 1 is NULL
        _insert_latency(temp_db, task_id=1, sub_task_id=10, second=0, iops=100, bw=10.0)
        _insert_latency(temp_db, task_id=1, sub_task_id=10, second=1, iops=None, bw=None)
        _insert_latency(temp_db, task_id=1, sub_task_id=10, second=2, iops=120, bw=12.0)

        # iostat: only second 1
        _insert_iostat(temp_db, task_id=1, sub_task_id=10, second=1, tps=500)

        cursor.execute(
            'SELECT second, iops, bw, lat_avg FROM latency_samples '
            'WHERE task_id=? AND task_node_id=? ORDER BY second', (1, 10))
        rows = [dict(r) for r in cursor.fetchall()]

        iostat_map = _fetch_iostat_for_merge(cursor, task_id=1, sub_task_id=10)
        rows = _merge_iostat_into_rows(rows, iostat_map)

        # 只有 second 1 有 iostat 数据 → 覆盖
        assert rows[1]['iops'] == 500  # exact match
        # second 0 和 2 无 iostat → 保留原值
        assert rows[0]['iops'] == 100  # 保留 latency 原值
        assert rows[2]['iops'] == 120  # 保留 latency 原值
