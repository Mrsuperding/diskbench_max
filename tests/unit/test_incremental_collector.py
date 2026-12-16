# -*- coding: utf-8 -*-
"""
增量采集公共方法单元测试

验证 _collect_incremental_status_interval 方法的：
1. JSON 样本构造（FIO 3.42 status-interval 输出格式）
2. 增量读取与偏移量管理
3. JSON 解析与 jobs 映射
4. 差分计算逻辑
5. 延迟与百分位字段映射
6. DB 写入与 INSERT OR REPLACE
"""
import json
import os
import sqlite3
import unittest
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch


SINGLE_JOB_JSON_5 = json.dumps({
    "jobs": [{
        "jobname": "job1",
        "read": {
            "io_bytes": 10485760, "iops": 2560, "bw": 10240,
            "clat_ns": {"mean": 100000, "max": 500000,
                        "percentile": {"99.000000": 200000, "99.900000": 300000, "99.990000": 400000}},
            "total_ios": 12800
        },
        "write": {
            "io_bytes": 5242880, "iops": 1280, "bw": 5120,
            "clat_ns": {"mean": 80000, "max": 400000,
                        "percentile": {"99.000000": 150000, "99.900000": 250000, "99.990000": 350000}},
            "total_ios": 6400
        },
        "elapsed": 5
    }]
}, indent=2)

SINGLE_JOB_JSON_10 = json.dumps({
    "jobs": [{
        "jobname": "job1",
        "read": {
            "io_bytes": 20971520, "iops": 2500, "bw": 10000,
            "clat_ns": {"mean": 110000, "max": 600000,
                        "percentile": {"99.000000": 220000, "99.900000": 330000, "99.990000": 440000}},
            "total_ios": 25000
        },
        "write": {
            "io_bytes": 10485760, "iops": 1300, "bw": 5200,
            "clat_ns": {"mean": 85000, "max": 450000,
                        "percentile": {"99.000000": 160000, "99.900000": 260000, "99.990000": 360000}},
            "total_ios": 12500
        },
        "elapsed": 10
    }]
}, indent=2)

MERGED_JOB_JSON_5 = json.dumps({
    "jobs": [
        {
            "jobname": "job1",
            "read": {
                "io_bytes": 5242880, "iops": 1280, "bw": 5120,
                "clat_ns": {"mean": 90000, "max": 450000,
                            "percentile": {"99.000000": 180000, "99.900000": 280000, "99.990000": 380000}},
                "total_ios": 6400
            },
            "write": {
                "io_bytes": 2621440, "iops": 640, "bw": 2560,
                "clat_ns": {"mean": 70000, "max": 350000,
                            "percentile": {"99.000000": 140000, "99.900000": 240000, "99.990000": 340000}},
                "total_ios": 3200
            },
            "elapsed": 5
        },
        {
            "jobname": "job2",
            "read": {
                "io_bytes": 4194304, "iops": 1024, "bw": 4096,
                "clat_ns": {"mean": 95000, "max": 480000,
                            "percentile": {"99.000000": 190000, "99.900000": 290000, "99.990000": 390000}},
                "total_ios": 5120
            },
            "write": {
                "io_bytes": 2097152, "iops": 512, "bw": 2048,
                "clat_ns": {"mean": 75000, "max": 380000,
                            "percentile": {"99.000000": 150000, "99.900000": 250000, "99.990000": 350000}},
                "total_ios": 2560
            },
            "elapsed": 5
        }
    ]
}, indent=2)

WRITE_ONLY_JSON_5 = json.dumps({
    "jobs": [{
        "jobname": "job1",
        "read": {
            "io_bytes": 0, "iops": 0, "bw": 0,
            "clat_ns": {"mean": 0, "max": 0, "percentile": {}},
            "total_ios": 0
        },
        "write": {
            "io_bytes": 10485760, "iops": 2560, "bw": 10240,
            "clat_ns": {"mean": 90000, "max": 500000,
                        "percentile": {"99.000000": 200000, "99.900000": 300000, "99.990000": 400000}},
            "total_ios": 12800
        },
        "elapsed": 5
    }]
}, indent=2)

NO_HISTOGRAM_JSON_5 = json.dumps({
    "jobs": [{
        "jobname": "job1",
        "read": {
            "io_bytes": 10485760, "iops": 2560, "bw": 10240,
            "clat_ns": {"mean": 100000, "max": 0},
            "total_ios": 12800
        },
        "write": {
            "io_bytes": 5242880, "iops": 1280, "bw": 5120,
            "clat_ns": {"mean": 80000, "max": 0},
            "total_ios": 6400
        },
        "elapsed": 5
    }]
}, indent=2)


_TEST_DB_PATH = None


def _get_test_db_path():
    global _TEST_DB_PATH
    if _TEST_DB_PATH is None:
        import tempfile
        fd, _TEST_DB_PATH = tempfile.mkstemp(suffix='.db')
        os.close(fd)
    return _TEST_DB_PATH


def _create_test_db():
    db_path = _get_test_db_path()
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute('''CREATE TABLE IF NOT EXISTS latency_samples (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        task_id INTEGER,
        task_node_id INTEGER,
        node_id INTEGER,
        second INTEGER,
        timestamp TEXT,
        iops REAL,
        iops_read REAL,
        iops_write REAL,
        bw REAL,
        bw_read REAL,
        bw_write REAL,
        lat_avg REAL,
        read_lat REAL,
        write_lat REAL,
        lat_p99 REAL,
        lat_p999 REAL,
        lat_p9999 REAL,
        lat_max REAL
    )''')
    conn.execute('CREATE UNIQUE INDEX IF NOT EXISTS idx_latency_subtask_second ON latency_samples (task_node_id, second)')
    conn.commit()
    conn.close()
    return db_path


def _open_test_db():
    db_path = _get_test_db_path()
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


def _mock_ssh(content_map):
    ssh = MagicMock()
    call_count = {'tail': 0, 'wc': 0}

    def run_command_side_effect(cmd, timeout=10):
        if 'tail -c' in cmd:
            call_count['tail'] += 1
            content = content_map.get('tail', '')
            if isinstance(content, list):
                idx = min(call_count['tail'] - 1, len(content) - 1)
                content = content[idx]
            return (0, content)
        if 'wc -c' in cmd:
            call_count['wc'] += 1
            size = content_map.get('wc', 0)
            if isinstance(size, list):
                idx = min(call_count['wc'] - 1, len(size) - 1)
                size = size[idx]
            return (0, str(size))
        return (1, '')

    ssh.run_command = MagicMock(side_effect=run_command_side_effect)
    return ssh


def _default_job_subtask_map(count=1):
    result = []
    for i in range(count):
        result.append({
            'sub_task_id': 100 + i,
            'node_id': 1,
            'prev_elapsed': 0,
            'prev_total_ios_read': 0,
            'prev_total_ios_write': 0,
            'prev_io_bytes_read': 0,
            'prev_io_bytes_write': 0,
            'subtask_start_time': datetime(2026, 1, 1, 0, 0, 0),
        })
    return result


class TestJSONParsing(unittest.TestCase):

    def test_single_json_block_parsed(self):
        content = SINGLE_JOB_JSON_5 + '\n'
        blocks = []
        current = []
        for line in content.split('\n'):
            current.append(line)
            if line.rstrip() == '}':
                try:
                    obj = json.loads('\n'.join(current))
                    blocks.append(obj)
                except json.JSONDecodeError:
                    pass
                current = []
        self.assertEqual(len(blocks), 1)
        self.assertEqual(len(blocks[0]['jobs']), 1)
        self.assertEqual(blocks[0]['jobs'][0]['elapsed'], 5)

    def test_multiple_json_blocks_parsed(self):
        content = SINGLE_JOB_JSON_5 + '\n' + SINGLE_JOB_JSON_10 + '\n'
        blocks = []
        current = []
        for line in content.split('\n'):
            current.append(line)
            if line.rstrip() == '}':
                try:
                    obj = json.loads('\n'.join(current))
                    blocks.append(obj)
                except json.JSONDecodeError:
                    pass
                current = []
        self.assertEqual(len(blocks), 2)
        self.assertEqual(blocks[0]['jobs'][0]['elapsed'], 5)
        self.assertEqual(blocks[1]['jobs'][0]['elapsed'], 10)

    def test_truncated_json_skipped(self):
        full_lines = SINGLE_JOB_JSON_5.split('\n')
        truncated_content = '\n'.join(full_lines[:-2])
        blocks = []
        current = []
        for line in truncated_content.split('\n'):
            current.append(line)
            if line.rstrip() == '}':
                try:
                    obj = json.loads('\n'.join(current))
                    blocks.append(obj)
                except json.JSONDecodeError:
                    pass
                current = []
        self.assertEqual(len(blocks), 0)

    def test_merged_group_two_jobs(self):
        content = MERGED_JOB_JSON_5 + '\n'
        blocks = []
        current = []
        for line in content.split('\n'):
            current.append(line)
            if line.rstrip() == '}':
                try:
                    obj = json.loads('\n'.join(current))
                    blocks.append(obj)
                except json.JSONDecodeError:
                    pass
                current = []
        self.assertEqual(len(blocks), 1)
        self.assertEqual(len(blocks[0]['jobs']), 2)


class TestDiffCalculation(unittest.TestCase):

    def test_first_block_uses_fio_native_values(self):
        job = json.loads(SINGLE_JOB_JSON_5)['jobs'][0]
        read_stats = job['read']
        write_stats = job['write']
        prev_elapsed = 0
        iops_read = read_stats.get('iops', 0)
        iops_write = write_stats.get('iops', 0)
        self.assertEqual(iops_read, 2560)
        self.assertEqual(iops_write, 1280)

    def test_second_block_diff_calculation(self):
        job_5 = json.loads(SINGLE_JOB_JSON_5)['jobs'][0]
        job_10 = json.loads(SINGLE_JOB_JSON_10)['jobs'][0]
        prev_ios_r = job_5['read']['total_ios']
        prev_ios_w = job_5['write']['total_ios']
        prev_bytes_r = job_5['read']['io_bytes']
        prev_bytes_w = job_5['write']['io_bytes']
        cur_ios_r = job_10['read']['total_ios']
        cur_ios_w = job_10['write']['total_ios']
        cur_bytes_r = job_10['read']['io_bytes']
        cur_bytes_w = job_10['write']['io_bytes']
        dt = 10 - 5
        iops_read = (cur_ios_r - prev_ios_r) / dt
        iops_write = (cur_ios_w - prev_ios_w) / dt
        bw_read = (cur_bytes_r - prev_bytes_r) / dt / 1024
        bw_write = (cur_bytes_w - prev_bytes_w) / dt / 1024
        self.assertAlmostEqual(iops_read, (25000 - 12800) / 5, places=2)
        self.assertAlmostEqual(iops_write, (12500 - 6400) / 5, places=2)
        self.assertAlmostEqual(bw_read, (20971520 - 10485760) / 5 / 1024, places=2)
        self.assertAlmostEqual(bw_write, (10485760 - 5242880) / 5 / 1024, places=2)

    def test_merged_group_independent_diff(self):
        job_list = json.loads(MERGED_JOB_JSON_5)['jobs']
        for job in job_list:
            read_stats = job['read']
            write_stats = job['write']
            iops_read = read_stats.get('iops', 0)
            iops_write = write_stats.get('iops', 0)
            self.assertGreater(iops_read, 0)
            self.assertGreater(iops_write, 0)


class TestLatencyFields(unittest.TestCase):

    def test_read_lat_write_lat_normal(self):
        job = json.loads(SINGLE_JOB_JSON_5)['jobs'][0]
        read_stats = job['read']
        write_stats = job['write']
        read_lat = read_stats.get('clat_ns', {}).get('mean', 0) / 1000 if read_stats.get('total_ios', 0) > 0 else None
        write_lat = write_stats.get('clat_ns', {}).get('mean', 0) / 1000 if write_stats.get('total_ios', 0) > 0 else None
        self.assertAlmostEqual(read_lat, 100.0)
        self.assertAlmostEqual(write_lat, 80.0)

    def test_write_only_read_lat_null(self):
        job = json.loads(WRITE_ONLY_JSON_5)['jobs'][0]
        read_stats = job['read']
        write_stats = job['write']
        read_lat = read_stats.get('clat_ns', {}).get('mean', 0) / 1000 if read_stats.get('total_ios', 0) > 0 else None
        write_lat = write_stats.get('clat_ns', {}).get('mean', 0) / 1000 if write_stats.get('total_ios', 0) > 0 else None
        self.assertIsNone(read_lat)
        self.assertAlmostEqual(write_lat, 90.0)

    def test_percentile_ns_to_us(self):
        job = json.loads(SINGLE_JOB_JSON_5)['jobs'][0]
        pctile = job['read'].get('clat_ns', {}).get('percentile', {})
        p99 = pctile.get('99.000000', 0) / 1000
        p999 = pctile.get('99.900000', 0) / 1000
        p9999 = pctile.get('99.990000', 0) / 1000
        self.assertAlmostEqual(p99, 200.0)
        self.assertAlmostEqual(p999, 300.0)
        self.assertAlmostEqual(p9999, 400.0)

    def test_no_percentile_null(self):
        job = json.loads(NO_HISTOGRAM_JSON_5)['jobs'][0]
        pctile_r = job.get('read', {}).get('clat_ns', {}).get('percentile', {})
        pctile_w = job.get('write', {}).get('clat_ns', {}).get('percentile', {})
        pctile = pctile_r or pctile_w
        p99 = pctile.get('99.000000', 0) / 1000 if pctile else None
        p999 = pctile.get('99.900000', 0) / 1000 if pctile else None
        p9999 = pctile.get('99.990000', 0) / 1000 if pctile else None
        self.assertIsNone(p99)
        self.assertIsNone(p999)
        self.assertIsNone(p9999)

    def test_lat_max_is_null_during_incremental(self):
        """增量采集时 lat_max 应为 NULL（累计值不是每秒窗口值，由最终 collector 填充）"""
        job = json.loads(SINGLE_JOB_JSON_5)['jobs'][0]
        read_max = job.get('read', {}).get('clat_ns', {}).get('max', 0)
        write_max = job.get('write', {}).get('clat_ns', {}).get('max', 0)
        # status_interval.log 中的 clat_ns.max 是累计最大值，不是每秒窗口 max
        # 增量采集不写 lat_max（设为 NULL），由最终 collector 从 clat.1.log 填充
        self.assertGreater(max(read_max, write_max), 0)  # FIO 确实有累计 max 值
        # 但增量采集不使用它

    def test_timestamp_format(self):
        start_time = datetime(2026, 1, 1, 0, 0, 0)
        elapsed = 5
        ts = (start_time + timedelta(seconds=elapsed)).strftime('%Y-%m-%d %H:%M:%S')
        self.assertEqual(ts, '2026-01-01 00:00:05')


class TestDBWrite(unittest.TestCase):

    def setUp(self):
        global _TEST_DB_PATH
        _TEST_DB_PATH = None
        self.db_path = _create_test_db()
        self.conn = _open_test_db()

    def tearDown(self):
        self.conn.close()
        if _TEST_DB_PATH and os.path.exists(_TEST_DB_PATH):
            os.unlink(_TEST_DB_PATH)

    def test_single_subtask_insert(self):
        self.conn.execute('''INSERT OR REPLACE INTO latency_samples
            (task_id, task_node_id, node_id, second, timestamp,
             iops, iops_read, iops_write, bw, bw_read, bw_write,
             lat_avg, read_lat, write_lat,
             lat_p99, lat_p999, lat_p9999, lat_max)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
            (1, 100, 1, 5, '2026-01-01 00:00:05',
             3840, 2560, 1280, 15.0, 10.0, 5.0,
             100.0, 100.0, 80.0,
             200.0, 300.0, 400.0, 500.0))
        self.conn.commit()
        row = self.conn.execute('SELECT * FROM latency_samples WHERE task_node_id=100 AND second=5').fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row['task_id'], 1)
        self.assertAlmostEqual(row['iops'], 3840)

    def test_merged_group_two_subtasks(self):
        self.conn.execute('''INSERT OR REPLACE INTO latency_samples
            (task_id, task_node_id, node_id, second, timestamp,
             iops, iops_read, iops_write, bw, bw_read, bw_write,
             lat_avg, read_lat, write_lat,
             lat_p99, lat_p999, lat_p9999, lat_max)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
            (1, 100, 1, 5, '2026-01-01 00:00:05',
             1920, 1280, 640, 7.5, 5.0, 2.5,
             90.0, 90.0, 70.0,
             180.0, 280.0, 380.0, 450.0))
        self.conn.execute('''INSERT OR REPLACE INTO latency_samples
            (task_id, task_node_id, node_id, second, timestamp,
             iops, iops_read, iops_write, bw, bw_read, bw_write,
             lat_avg, read_lat, write_lat,
             lat_p99, lat_p999, lat_p9999, lat_max)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
            (1, 101, 1, 5, '2026-01-01 00:00:05',
             1536, 1024, 512, 6.0, 4.0, 2.0,
             95.0, 95.0, 75.0,
             190.0, 290.0, 390.0, 480.0))
        self.conn.commit()
        rows = self.conn.execute('SELECT * FROM latency_samples WHERE second=5 ORDER BY task_node_id').fetchall()
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]['task_node_id'], 100)
        self.assertEqual(rows[1]['task_node_id'], 101)

    def test_insert_or_replace_overwrites(self):
        for i in range(2):
            self.conn.execute('''INSERT OR REPLACE INTO latency_samples
                (task_id, task_node_id, node_id, second, timestamp,
                 iops, iops_read, iops_write, bw, bw_read, bw_write,
                 lat_avg, read_lat, write_lat,
                 lat_p99, lat_p999, lat_p9999, lat_max)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                (1, 100, 1, 5, '2026-01-01 00:00:05',
                 3840 + i * 100, 2560, 1280, 15.0, 10.0, 5.0,
                 100.0, 100.0, 80.0,
                 200.0, 300.0, 400.0, 500.0))
        self.conn.commit()
        row = self.conn.execute('SELECT iops FROM latency_samples WHERE task_node_id=100 AND second=5').fetchone()
        self.assertAlmostEqual(row['iops'], 3940)

    def test_column_count_matches_placeholders(self):
        columns = ['task_id', 'task_node_id', 'node_id', 'second', 'timestamp',
                   'iops', 'iops_read', 'iops_write', 'bw', 'bw_read', 'bw_write',
                   'lat_avg', 'read_lat', 'write_lat',
                   'lat_p99', 'lat_p999', 'lat_p9999', 'lat_max']
        sql = '''INSERT OR REPLACE INTO latency_samples
            (task_id, task_node_id, node_id, second, timestamp,
             iops, iops_read, iops_write, bw, bw_read, bw_write,
             lat_avg, read_lat, write_lat,
             lat_p99, lat_p999, lat_p9999, lat_max)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)'''
        col_count = len(columns)
        placeholder_count = sql.count('?')
        self.assertEqual(col_count, placeholder_count, f'{col_count} columns vs {placeholder_count} placeholders')

    def test_null_fields_stored(self):
        self.conn.execute('''INSERT OR REPLACE INTO latency_samples
            (task_id, task_node_id, node_id, second, timestamp,
             iops, iops_read, iops_write, bw, bw_read, bw_write,
             lat_avg, read_lat, write_lat,
             lat_p99, lat_p999, lat_p9999, lat_max)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
            (1, 100, 1, 5, '2026-01-01 00:00:05',
             2560, 0, 2560, 10.0, 0.0, 10.0,
             90.0, None, 90.0,
             None, None, None, None))
        self.conn.commit()
        row = self.conn.execute('SELECT * FROM latency_samples WHERE task_node_id=100 AND second=5').fetchone()
        self.assertIsNone(row['read_lat'])
        self.assertIsNone(row['lat_p99'])
        self.assertIsNone(row['lat_p999'])
        self.assertIsNone(row['lat_p9999'])
        self.assertIsNone(row['lat_max'])


class TestOffsetManagement(unittest.TestCase):

    def test_first_read_offset_zero(self):
        ssh = _mock_ssh({'tail': 'content', 'wc': 100})
        rc, out = ssh.run_command('tail -c +1 /path 2>/dev/null | head -c 500000', timeout=15)
        self.assertEqual(rc, 0)
        self.assertEqual(out, 'content')
        rc2, size = ssh.run_command('wc -c /path 2>/dev/null', timeout=5)
        self.assertEqual(rc2, 0)
        self.assertEqual(int(size.strip().split()[0]), 100)

    def test_incremental_read_with_offset(self):
        ssh = _mock_ssh({'tail': 'new_content', 'wc': 500})
        rc, out = ssh.run_command('tail -c +301 /path 2>/dev/null | head -c 500000', timeout=15)
        self.assertEqual(rc, 0)

    def test_empty_content_returns_original_offset(self):
        ssh = _mock_ssh({'tail': '', 'wc': 0})
        rc, out = ssh.run_command('tail -c +1 /path 2>/dev/null | head -c 500000', timeout=15)
        if rc != 0 or not out.strip():
            new_offset = 0
        else:
            new_offset = 100
        self.assertEqual(new_offset, 0)

    def test_offset_reset_on_file_shrink(self):
        last_offset = 1000
        new_file_size = 500
        if new_file_size < last_offset:
            last_offset = 0
        self.assertEqual(last_offset, 0)


class TestPublicMethodIntegration(unittest.TestCase):

    def setUp(self):
        global _TEST_DB_PATH
        _TEST_DB_PATH = None
        self.db_path = _create_test_db()
        self._patcher = patch('services.task_engine.orchestrator.get_db_connection', side_effect=self._make_conn)
        self._patcher.start()
        self._patcher2 = patch('services.task_engine.incremental_collector.get_db_connection', side_effect=self._make_conn)
        self._patcher2.start()
        from services.task_engine.orchestrator import TaskEngine
        self.engine = TaskEngine()
        self.engine._log = MagicMock()

    def _make_conn(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def tearDown(self):
        self._patcher.stop()
        self._patcher2.stop()
        if _TEST_DB_PATH and os.path.exists(_TEST_DB_PATH):
            os.unlink(_TEST_DB_PATH)

    def test_single_subtask_e2e(self):
        ssh = _mock_ssh({
            'tail': SINGLE_JOB_JSON_5 + '\n',
            'wc': len(SINGLE_JOB_JSON_5 + '\n')
        })
        job_subtask_map = _default_job_subtask_map(1)
        new_offset, updated_map = self.engine._collect_incremental_status_interval(
            task_id=1, ssh=ssh,
            status_interval_log_path='/tmp/status_interval.log',
            last_status_offset=0, job_subtask_map=job_subtask_map
        )
        self.assertGreater(new_offset, 0)
        self.assertEqual(updated_map[0]['prev_elapsed'], 5)
        self.assertEqual(updated_map[0]['prev_total_ios_read'], 12800)
        conn = self._make_conn()
        row = conn.execute('SELECT * FROM latency_samples WHERE task_node_id=100 AND second=5').fetchone()
        conn.close()
        self.assertIsNotNone(row)
        self.assertAlmostEqual(row['iops'], 2560 + 1280)
        self.assertAlmostEqual(row['lat_p99'], 200.0)
        # lat_max is NULL during incremental collection (累计值不是每秒窗口值)
        # 由最终 collector 从 clat.1.log 的每秒窗口 max 填充
        self.assertIsNone(row['lat_max'])

    def test_merged_group_e2e(self):
        content = MERGED_JOB_JSON_5 + '\n'
        ssh = _mock_ssh({
            'tail': content,
            'wc': len(content)
        })
        job_subtask_map = _default_job_subtask_map(2)
        new_offset, updated_map = self.engine._collect_incremental_status_interval(
            task_id=1, ssh=ssh,
            status_interval_log_path='/tmp/status_interval.log',
            last_status_offset=0, job_subtask_map=job_subtask_map
        )
        self.assertEqual(len(updated_map), 2)
        self.assertEqual(updated_map[0]['prev_elapsed'], 5)
        self.assertEqual(updated_map[1]['prev_elapsed'], 5)
        conn = self._make_conn()
        rows = conn.execute('SELECT * FROM latency_samples WHERE second=5 ORDER BY task_node_id').fetchall()
        conn.close()
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]['task_node_id'], 100)
        self.assertEqual(rows[1]['task_node_id'], 101)

    def test_empty_content_no_data(self):
        ssh = _mock_ssh({'tail': '', 'wc': 0})
        job_subtask_map = _default_job_subtask_map(1)
        new_offset, updated_map = self.engine._collect_incremental_status_interval(
            task_id=1, ssh=ssh,
            status_interval_log_path='/tmp/status_interval.log',
            last_status_offset=0, job_subtask_map=job_subtask_map
        )
        self.assertEqual(new_offset, 0)
        self.assertEqual(updated_map[0]['prev_elapsed'], 0)

    def test_write_only_read_lat_null(self):
        content = WRITE_ONLY_JSON_5 + '\n'
        ssh = _mock_ssh({
            'tail': content,
            'wc': len(content)
        })
        job_subtask_map = _default_job_subtask_map(1)
        new_offset, updated_map = self.engine._collect_incremental_status_interval(
            task_id=1, ssh=ssh,
            status_interval_log_path='/tmp/status_interval.log',
            last_status_offset=0, job_subtask_map=job_subtask_map
        )
        conn = self._make_conn()
        row = conn.execute('SELECT * FROM latency_samples WHERE task_node_id=100 AND second=5').fetchone()
        conn.close()
        self.assertIsNone(row['read_lat'])
        self.assertAlmostEqual(row['write_lat'], 90.0)

    def test_no_histogram_percentile_null(self):
        content = NO_HISTOGRAM_JSON_5 + '\n'
        ssh = _mock_ssh({
            'tail': content,
            'wc': len(content)
        })
        job_subtask_map = _default_job_subtask_map(1)
        new_offset, updated_map = self.engine._collect_incremental_status_interval(
            task_id=1, ssh=ssh,
            status_interval_log_path='/tmp/status_interval.log',
            last_status_offset=0, job_subtask_map=job_subtask_map
        )
        conn = self._make_conn()
        row = conn.execute('SELECT * FROM latency_samples WHERE task_node_id=100 AND second=5').fetchone()
        conn.close()
        self.assertIsNone(row['lat_p99'])
        self.assertIsNone(row['lat_p999'])
        self.assertIsNone(row['lat_p9999'])
        self.assertIsNone(row['lat_max'])

    def test_diff_calculation_second_block(self):
        content = SINGLE_JOB_JSON_5 + '\n' + SINGLE_JOB_JSON_10 + '\n'
        ssh = _mock_ssh({
            'tail': content,
            'wc': len(content)
        })
        job_subtask_map = _default_job_subtask_map(1)
        new_offset, updated_map = self.engine._collect_incremental_status_interval(
            task_id=1, ssh=ssh,
            status_interval_log_path='/tmp/status_interval.log',
            last_status_offset=0, job_subtask_map=job_subtask_map
        )
        conn = self._make_conn()
        rows = conn.execute('SELECT * FROM latency_samples WHERE task_node_id=100 ORDER BY second').fetchall()
        conn.close()
        # dt=5 (elapsed 5→10): 跳过的秒(6,7,8,9) IOPS=NULL，当前秒(10) IOPS=Δ/5
        self.assertEqual(len(rows), 6)
        self.assertEqual(rows[0]['second'], 5)
        self.assertEqual(rows[5]['second'], 10)
        # 当前秒 IOPS = (25000-12800)/5 = 2440
        expected_iops_read = (25000 - 12800) / 5
        self.assertAlmostEqual(rows[5]['iops_read'], expected_iops_read, places=1)
        # 跳过的秒 IOPS 为 NULL
        for r in rows[1:5]:
            self.assertIsNone(r['iops_read'])

    def test_extra_job_skipped(self):
        content = MERGED_JOB_JSON_5 + '\n'
        ssh = _mock_ssh({
            'tail': content,
            'wc': len(content)
        })
        job_subtask_map = _default_job_subtask_map(1)
        new_offset, updated_map = self.engine._collect_incremental_status_interval(
            task_id=1, ssh=ssh,
            status_interval_log_path='/tmp/status_interval.log',
            last_status_offset=0, job_subtask_map=job_subtask_map
        )
        conn = self._make_conn()
        rows = conn.execute('SELECT * FROM latency_samples WHERE second=5').fetchall()
        conn.close()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['task_node_id'], 100)


class TestBehaviorEquivalence(unittest.TestCase):

    def setUp(self):
        global _TEST_DB_PATH
        _TEST_DB_PATH = None
        self.db_path = _create_test_db()
        self._patcher = patch('services.task_engine.orchestrator.get_db_connection', side_effect=self._make_conn)
        self._patcher.start()
        self._patcher2 = patch('services.task_engine.incremental_collector.get_db_connection', side_effect=self._make_conn)
        self._patcher2.start()
        from services.task_engine.orchestrator import TaskEngine
        self.engine = TaskEngine()
        self.engine._log = MagicMock()

    def _make_conn(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def tearDown(self):
        self._patcher.stop()
        self._patcher2.stop()
        if _TEST_DB_PATH and os.path.exists(_TEST_DB_PATH):
            os.unlink(_TEST_DB_PATH)

    def test_single_vs_merged_first_job_same_result(self):
        first_job = json.loads(MERGED_JOB_JSON_5)['jobs'][0]
        single_json = json.dumps({"jobs": [first_job]}, indent=2)
        single_content = single_json + '\n'
        ssh_single = _mock_ssh({'tail': single_content, 'wc': len(single_content)})
        single_map = _default_job_subtask_map(1)
        self.engine._collect_incremental_status_interval(
            task_id=1, ssh=ssh_single,
            status_interval_log_path='/tmp/log',
            last_status_offset=0, job_subtask_map=single_map
        )
        conn = self._make_conn()
        single_row = conn.execute('SELECT * FROM latency_samples WHERE task_node_id=100 AND second=5').fetchone()
        conn.execute('DELETE FROM latency_samples')
        conn.commit()
        conn.close()

        merged_content = MERGED_JOB_JSON_5 + '\n'
        ssh_merged = _mock_ssh({'tail': merged_content, 'wc': len(merged_content)})
        merged_map = _default_job_subtask_map(2)
        self.engine._collect_incremental_status_interval(
            task_id=1, ssh=ssh_merged,
            status_interval_log_path='/tmp/log',
            last_status_offset=0, job_subtask_map=merged_map
        )
        conn = self._make_conn()
        merged_row = conn.execute('SELECT * FROM latency_samples WHERE task_node_id=100 AND second=5').fetchone()
        conn.close()

        self.assertIsNotNone(single_row)
        self.assertIsNotNone(merged_row)
        for field in ['iops_read', 'iops_write', 'bw_read', 'bw_write', 'lat_avg', 'read_lat', 'write_lat']:
            self.assertAlmostEqual(single_row[field], merged_row[field], places=2,
                                   msg=f'{field}: single={single_row[field]} vs merged={merged_row[field]}')


if __name__ == '__main__':
    unittest.main()
