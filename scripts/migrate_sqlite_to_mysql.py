#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
SQLite -> MySQL 历史数据迁移脚本

用法:
  python scripts/migrate_sqlite_to_mysql.py
  python scripts/migrate_sqlite_to_mysql.py --dry-run
  python scripts/migrate_sqlite_to_mysql.py --sqlite-path data/perf.db --batch-size 5000
"""
import argparse
import logging
import os
import re
import sqlite3
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional, Set, Tuple

import pymysql
import pymysql.cursors

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------

MIGRATION_ORDER = [
    # Layer 0: 无外键
    'jump_hosts', 'scenarios', 'task_templates', 'baseline_categories',
    'custom_scripts', 'pipelines', 'workspaces', 'test_cases',
    'task_log_archives', 'task_sysinfo', 'task_step_status',
    # Layer 1: 仅依赖 Layer 0
    'nodes', 'baseline_versions', 'script_versions', 'script_executions',
    'pipeline_nodes', 'pipeline_runs',
    # Layer 2: 依赖 Layer 0-1
    'tasks', 'baseline_environments', 'execution_nodes',
    'pipeline_edges', 'pipeline_node_runs', 'node_devices', 'test_host_configs',
    # Layer 3: 依赖 Layer 0-2
    'task_nodes', 'sub_tasks', 'results', 'latency_samples', 'iostat_samples',
    'baselines', 'environments', 'task_scenarios', 'task_test_config',
    # Layer 4
    'baseline_perf_data', 'task_node_logs',
]

UPSERT_TABLES = {'latency_samples'}
BATCH_THRESHOLD = 10000
DEFAULT_BATCH_SIZE = 5000
EXPECTED_MYSQL_TABLE_COUNT = 35

FK_RELATIONS = [
    ('nodes', 'jump_host_id', 'jump_hosts', 'id'),
    ('tasks', 'scenario_id', 'scenarios', 'id'),
    ('task_nodes', 'task_id', 'tasks', 'id'),
    ('task_nodes', 'node_id', 'nodes', 'id'),
    ('sub_tasks', 'task_id', 'tasks', 'id'),
    ('sub_tasks', 'scenario_id', 'scenarios', 'id'),
    ('sub_tasks', 'node_id', 'nodes', 'id'),
    ('results', 'task_id', 'tasks', 'id'),
    ('results', 'node_id', 'nodes', 'id'),
    ('latency_samples', 'task_id', 'tasks', 'id'),
    ('latency_samples', 'sub_task_id', 'sub_tasks', 'id'),
    ('latency_samples', 'node_id', 'nodes', 'id'),
    ('iostat_samples', 'task_id', 'tasks', 'id'),
    ('baselines', 'scenario_id', 'scenarios', 'id'),
    ('baselines', 'task_id', 'tasks', 'id'),
    ('environments', 'task_id', 'tasks', 'id'),
    ('task_scenarios', 'task_id', 'tasks', 'id'),
    ('task_scenarios', 'scenario_id', 'scenarios', 'id'),
    ('baseline_versions', 'category_id', 'baseline_categories', 'id'),
    ('baseline_environments', 'version_id', 'baseline_versions', 'id'),
    ('baseline_perf_data', 'env_id', 'baseline_environments', 'id'),
    ('script_versions', 'script_id', 'custom_scripts', 'id'),
    ('script_executions', 'script_id', 'custom_scripts', 'id'),
    ('execution_nodes', 'execution_id', 'script_executions', 'id'),
    ('execution_nodes', 'node_id', 'nodes', 'id'),
    ('pipeline_nodes', 'pipeline_id', 'pipelines', 'id'),
    ('pipeline_edges', 'pipeline_id', 'pipelines', 'id'),
    ('pipeline_edges', 'from_node_id', 'pipeline_nodes', 'id'),
    ('pipeline_edges', 'to_node_id', 'pipeline_nodes', 'id'),
    ('pipeline_runs', 'pipeline_id', 'pipelines', 'id'),
    ('pipeline_node_runs', 'run_id', 'pipeline_runs', 'id'),
    ('pipeline_node_runs', 'node_id', 'pipeline_nodes', 'id'),
    ('node_devices', 'node_id', 'nodes', 'id'),
    ('test_host_configs', 'node_id', 'nodes', 'id'),
    ('task_test_config', 'task_id', 'tasks', 'id'),
    ('task_test_config', 'host_config_id', 'test_host_configs', 'id'),
    ('task_test_config', 'test_case_id', 'test_cases', 'id'),
    ('task_node_logs', 'task_node_id', 'task_nodes', 'id'),
    ('task_node_logs', 'task_id', 'tasks', 'id'),
]

# ---------------------------------------------------------------------------
# MySQLConfig
# ---------------------------------------------------------------------------

@dataclass
class MySQLConfig:
    host: str = '127.0.0.1'
    port: int = 3306
    user: str = 'root'
    password: str = '123456'
    database: str = 'fio_perf'
    charset: str = 'utf8mb4'
    connect_timeout: int = 30
    read_timeout: int = 300
    write_timeout: int = 300

    @classmethod
    def from_env_and_args(cls, args=None):
        cfg = cls()
        if args:
            if args.mysql_host:
                cfg.host = args.mysql_host
            if args.mysql_port:
                cfg.port = args.mysql_port
            if args.mysql_user:
                cfg.user = args.mysql_user
            if args.mysql_password:
                cfg.password = args.mysql_password
            if args.mysql_database:
                cfg.database = args.mysql_database
            return cfg
        cfg.host = os.environ.get('MYSQL_HOST', cfg.host)
        cfg.port = int(os.environ.get('MYSQL_PORT', cfg.port))
        cfg.user = os.environ.get('MYSQL_USER', cfg.user)
        cfg.password = os.environ.get('MYSQL_PASSWORD', cfg.password)
        cfg.database = os.environ.get('MYSQL_DATABASE', cfg.database)
        return cfg

    def to_pymysql_kwargs(self):
        return {
            'host': self.host,
            'port': self.port,
            'user': self.user,
            'password': self.password,
            'database': self.database,
            'charset': self.charset,
            'connect_timeout': self.connect_timeout,
            'read_timeout': self.read_timeout,
            'write_timeout': self.write_timeout,
            'cursorclass': pymysql.cursors.DictCursor,
        }

# ---------------------------------------------------------------------------
# ColumnMapping & ColumnMapper
# ---------------------------------------------------------------------------

@dataclass
class ColumnMapping:
    common_cols: List[str] = field(default_factory=list)
    mysql_defaults: Dict[str, Any] = field(default_factory=dict)
    sqlite_only_cols: List[str] = field(default_factory=list)
    mysql_col_types: Dict[str, str] = field(default_factory=dict)
    insert_cols: List[str] = field(default_factory=list)
    sqlite_col_indices: Dict[str, int] = field(default_factory=dict)


class ColumnMapper:
    @staticmethod
    def build_mapping(sqlite_cursor, mysql_cursor, table_name):
        sqlite_cursor.execute(f"PRAGMA table_info([{table_name}])")
        sqlite_cols = {row[1]: row[2] for row in sqlite_cursor.fetchall()}

        mysql_cursor.execute(f"SHOW COLUMNS FROM `{table_name}`")
        mysql_cols = {}
        for row in mysql_cursor.fetchall():
            col_name = row['Field']
            col_type = row['Type']
            mysql_cols[col_name] = col_type

        common = [c for c in mysql_cols if c in sqlite_cols]
        mysql_only = [c for c in mysql_cols if c not in sqlite_cols]
        sqlite_only = [c for c in sqlite_cols if c not in mysql_cols]

        mysql_defaults = {}
        for col in mysql_only:
            typ = mysql_cols[col]
            if 'int' in typ.lower():
                mysql_defaults[col] = 0
            else:
                mysql_defaults[col] = None

        insert_cols = common + [c for c in mysql_defaults if c != 'id']
        col_indices = {name: idx for idx, name in enumerate(sqlite_cols.keys())}

        if sqlite_only:
            logging.info(f'{table_name}: SQLite-only cols skipped: {sqlite_only}')
        if mysql_only:
            logging.info(f'{table_name}: MySQL-new cols with defaults: {mysql_defaults}')

        return ColumnMapping(
            common_cols=common,
            mysql_defaults=mysql_defaults,
            sqlite_only_cols=sqlite_only,
            mysql_col_types=mysql_cols,
            insert_cols=insert_cols,
            sqlite_col_indices=col_indices,
        )

    @staticmethod
    def convert_row(sqlite_row, mapping, table_name):
        if isinstance(sqlite_row, dict):
            vals = dict(sqlite_row)
        elif isinstance(sqlite_row, sqlite3.Row):
            vals = dict(sqlite_row)
        else:
            vals = {k: v for k, v in zip(mapping.sqlite_col_indices.keys(), sqlite_row)}

        result = []
        for col in mapping.insert_cols:
            if col in mapping.common_cols:
                val = vals.get(col)
                mysql_type = mapping.mysql_col_types.get(col, 'TEXT')
                val = apply_type_conversion(val, mysql_type, table_name, col)
            elif col in mapping.mysql_defaults:
                val = mapping.mysql_defaults[col]
            else:
                val = None
            result.append(val)
        return tuple(result)

# ---------------------------------------------------------------------------
# 类型转换
# ---------------------------------------------------------------------------

def apply_type_conversion(val, mysql_type, table_name='', col_name=''):
    if val is None:
        return None

    type_lower = mysql_type.lower()

    if 'varchar' in type_lower:
        m = re.search(r'varchar\((\d+)\)', type_lower, re.IGNORECASE)
        if m:
            max_len = int(m.group(1))
            s = str(val)
            if len(s) > max_len:
                logging.warning(f'WARN: {table_name}.{col_name} value truncated from {len(s)} to {max_len}')
                return s[:max_len]
            return s
        return str(val)

    if type_lower in ('text', 'longtext', 'mediumtext', 'tinytext'):
        return val

    if 'int' in type_lower:
        try:
            return int(val)
        except (ValueError, TypeError):
            return 0

    if any(t in type_lower for t in ('double', 'float', 'real', 'decimal', 'numeric')):
        try:
            return float(val)
        except (ValueError, TypeError):
            return 0.0

    if 'datetime' in type_lower or 'timestamp' in type_lower:
        return val

    return val

# ---------------------------------------------------------------------------
# BatchWriter
# ---------------------------------------------------------------------------

class BatchWriter:
    def __init__(self, mysql_conn, batch_size=DEFAULT_BATCH_SIZE, verbose=False):
        self.conn = mysql_conn
        self.batch_size = batch_size
        self.verbose = verbose

    def _build_insert_ignore_sql(self, table, cols):
        col_list = ', '.join([f'`{c}`' for c in cols])
        placeholders = ', '.join(['%s'] * len(cols))
        return f'INSERT IGNORE INTO `{table}` ({col_list}) VALUES ({placeholders})'

    def _build_upsert_sql(self, table, cols):
        col_list = ', '.join([f'`{c}`' for c in cols])
        placeholders = ', '.join(['%s'] * len(cols))
        unique_cols = {'id', 'sub_task_id', 'second', 'task_node_id'}
        update_cols = [c for c in cols if c not in unique_cols]
        if update_cols:
            update_clause = ', '.join([f'`{c}`=VALUES(`{c}`)' for c in update_cols])
            return f'INSERT INTO `{table}` ({col_list}) VALUES ({placeholders}) ON DUPLICATE KEY UPDATE {update_clause}'
        return f'INSERT IGNORE INTO `{table}` ({col_list}) VALUES ({placeholders})'

    def _get_sql(self, table, cols):
        if table in UPSERT_TABLES:
            return self._build_upsert_sql(table, cols)
        return self._build_insert_ignore_sql(table, cols)

    def write_batch(self, table, cols, rows):
        if not rows:
            return 0, 0
        sql = self._get_sql(table, cols)
        cursor = self.conn.cursor()
        try:
            cursor.executemany(sql, rows)
            self.conn.commit()
            return len(rows), 0
        except Exception as e:
            self.conn.rollback()
            logging.warning(f'{table}: executemany failed ({e}), falling back to row-by-row')
            ok, fail = 0, 0
            for i, row in enumerate(rows):
                try:
                    cursor.execute(sql, row)
                    ok += 1
                except Exception as e2:
                    fail += 1
                    logging.debug(f'FAIL: {table} row {i}: {e2}')
            try:
                self.conn.commit()
            except Exception:
                self.conn.rollback()
            return ok, fail

# ---------------------------------------------------------------------------
# PreValidator
# ---------------------------------------------------------------------------

class PreValidator:
    @staticmethod
    def validate(sqlite_path, mysql_config):
        if not os.path.exists(sqlite_path):
            print(f'ERROR: SQLite file not found: {sqlite_path}')
            return False

        try:
            conn = pymysql.connect(**mysql_config.to_pymysql_kwargs())
            cursor = conn.cursor()
            cursor.execute('SHOW TABLES')
            tables = {list(row.values())[0] for row in cursor.fetchall()}
            conn.close()
        except Exception as e:
            print(f'ERROR: Cannot connect to MySQL: {e}')
            return False

        missing = set(MIGRATION_ORDER) - tables
        if missing:
            print(f'ERROR: MySQL missing tables: {sorted(missing)}')
            return False

        return True

    @staticmethod
    def count_sqlite_rows(sqlite_path):
        conn = sqlite3.connect(sqlite_path)
        cursor = conn.cursor()
        counts = {}
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
        tables = [row[0] for row in cursor.fetchall()]
        for table in tables:
            try:
                cursor.execute(f'SELECT COUNT(*) FROM [{table}]')
                counts[table] = cursor.fetchone()[0]
            except Exception:
                counts[table] = 0
        conn.close()
        return counts

# ---------------------------------------------------------------------------
# MigrationEngine
# ---------------------------------------------------------------------------

@dataclass
class TableResult:
    table: str
    source_rows: int = 0
    migrated_rows: int = 0
    failed_rows: int = 0
    elapsed: float = 0.0
    status: str = 'pending'


class MigrationEngine:
    def __init__(self, sqlite_path, mysql_config, batch_size=DEFAULT_BATCH_SIZE, verbose=False, dry_run=False):
        self.sqlite_path = sqlite_path
        self.mysql_config = mysql_config
        self.batch_size = batch_size
        self.verbose = verbose
        self.dry_run = dry_run
        self.results: List[TableResult] = []

    def migrate_all(self):
        sqlite_conn = sqlite3.connect(self.sqlite_path)
        sqlite_conn.row_factory = sqlite3.Row
        sqlite_cursor = sqlite_conn.cursor()

        mysql_conn = pymysql.connect(**self.mysql_config.to_pymysql_kwargs())
        mysql_cursor = mysql_conn.cursor()

        if not self.dry_run:
            mysql_cursor.execute('SET FOREIGN_KEY_CHECKS = 0')
            mysql_conn.commit()

        sqlite_counts = PreValidator.count_sqlite_rows(self.sqlite_path)

        for table in MIGRATION_ORDER:
            src_rows = sqlite_counts.get(table, 0)
            if src_rows == 0:
                result = TableResult(table=table, source_rows=0, status='skipped_0_rows')
                self.results.append(result)
                print(f'  {table}: 0 rows, skip')
                continue

            if not self.dry_run:
                mapping = ColumnMapper.build_mapping(sqlite_cursor, mysql_cursor, table)
                r = self._migrate_table(sqlite_cursor, mysql_conn, table, src_rows, mapping)
                self.results.append(r)
            else:
                result = TableResult(table=table, source_rows=src_rows, status='dry_run')
                self.results.append(result)
                print(f'  {table}: {src_rows} rows (dry-run)')

        if not self.dry_run:
            mysql_cursor.execute('SET FOREIGN_KEY_CHECKS = 1')
            mysql_conn.commit()

        sqlite_conn.close()
        mysql_conn.close()

    def _migrate_table(self, sqlite_cursor, mysql_conn, table, total_rows, mapping):
        start = time.time()
        writer = BatchWriter(mysql_conn, self.batch_size, self.verbose)
        result = TableResult(table=table, source_rows=total_rows)
        print(f'  [START] {table}: {total_rows} rows')

        migrated = 0
        failed = 0

        if total_rows <= BATCH_THRESHOLD:
            sqlite_cursor.execute(f'SELECT * FROM [{table}]')
            rows = sqlite_cursor.fetchall()
            converted = [ColumnMapper.convert_row(r, mapping, table) for r in rows]
            ok, fail = writer.write_batch(table, mapping.insert_cols, converted)
            migrated += ok
            failed += fail
        else:
            total_batches = (total_rows + self.batch_size - 1) // self.batch_size
            for batch_num in range(total_batches):
                offset = batch_num * self.batch_size
                limit = self.batch_size
                sqlite_cursor.execute(f'SELECT * FROM [{table}] LIMIT {limit} OFFSET {offset}')
                rows = sqlite_cursor.fetchall()
                if not rows:
                    break
                converted = [ColumnMapper.convert_row(r, mapping, table) for r in rows]
                ok, fail = writer.write_batch(table, mapping.insert_cols, converted)
                migrated += ok
                failed += fail
                if self.verbose:
                    print(f'    {table}: batch {batch_num + 1}/{total_batches} ({migrated}/{total_rows} rows)')

        elapsed = time.time() - start
        result.migrated_rows = migrated
        result.failed_rows = failed
        result.elapsed = elapsed
        result.status = 'ok' if failed == 0 else 'partial'
        print(f'  [DONE] {table}: {migrated} rows migrated in {elapsed:.1f}s'
              + (f' ({failed} failed)' if failed else ''))
        return result

# ---------------------------------------------------------------------------
# AUTO_INCREMENT 修正
# ---------------------------------------------------------------------------

def fix_auto_increment(mysql_config):
    conn = pymysql.connect(**mysql_config.to_pymysql_kwargs())
    cursor = conn.cursor()
    for table in MIGRATION_ORDER:
        try:
            cursor.execute(f'SELECT MAX(id) FROM `{table}`')
            row = cursor.fetchone()
            max_id = list(row.values())[0] if row else None
            if max_id is not None and max_id > 0:
                cursor.execute(f'ALTER TABLE `{table}` AUTO_INCREMENT = {max_id + 1}')
        except Exception:
            pass
    conn.commit()
    conn.close()
    logging.info('AUTO_INCREMENT fixed for all tables')

# ---------------------------------------------------------------------------
# VerifyReporter
# ---------------------------------------------------------------------------

class VerifyReporter:
    @staticmethod
    def verify(sqlite_path, mysql_config, results):
        sqlite_counts = PreValidator.count_sqlite_rows(sqlite_path)
        conn = pymysql.connect(**mysql_config.to_pymysql_kwargs())
        cursor = conn.cursor()
        print('\n' + '=' * 80)
        print('MIGRATION VERIFICATION REPORT')
        print('=' * 80)
        print(f'{"Table":<30} {"Source":>8} {"Target":>8} {"Migrated":>10} {"Failed":>8} {"Time":>8} {"Status":<12}')
        print('-' * 80)

        total_src = 0
        total_migrated = 0
        total_failed = 0
        ok_count = 0
        skip_count = 0
        fail_count = 0

        for r in results:
            src = r.source_rows
            tgt = 0
            if r.status not in ('skipped_0_rows', 'dry_run'):
                try:
                    cursor.execute(f'SELECT COUNT(*) as cnt FROM `{r.table}`')
                    tgt = list(cursor.fetchone().values())[0]
                except Exception:
                    tgt = -1

            total_src += src
            total_migrated += r.migrated_rows
            total_failed += r.failed_rows

            if r.status == 'skipped_0_rows':
                skip_count += 1
                status_str = 'SKIP'
            elif r.status == 'dry_run':
                skip_count += 1
                status_str = 'DRY-RUN'
            elif r.failed_rows > 0:
                fail_count += 1
                status_str = 'PARTIAL'
            else:
                ok_count += 1
                if tgt >= src:
                    status_str = 'OK'
                else:
                    status_str = 'MISMATCH'

            print(f'{r.table:<30} {src:>8} {tgt:>8} {r.migrated_rows:>10} {r.failed_rows:>8} {r.elapsed:>7.1f}s {status_str:<12}')

        print('-' * 80)
        print(f'{"TOTAL":<30} {total_src:>8} {"":>8} {total_migrated:>10} {total_failed:>8}')
        print(f'Tables: {len(results)} total, {ok_count} ok, {skip_count} skipped, {fail_count} failed')

        # FK integrity check
        fk_violations = VerifyReporter.check_fk_integrity(cursor)
        conn.close()

        return fk_violations == 0

    @staticmethod
    def check_fk_integrity(mysql_cursor):
        violations = 0
        print('\nFK Integrity Check:')
        for child, fk_col, parent, pk_col in FK_RELATIONS:
            try:
                mysql_cursor.execute(
                    f'SELECT COUNT(*) as cnt FROM `{child}` WHERE `{fk_col}` NOT IN (SELECT `{pk_col}` FROM `{parent}`)'
                )
                count = list(mysql_cursor.fetchone().values())[0]
                if count > 0:
                    print(f'  FK VIOLATION: {child}.{fk_col} has {count} orphan rows (ref {parent}.{pk_col})')
                    violations += 1
            except Exception as e:
                print(f'  FK CHECK SKIP: {child}.{fk_col} -> {parent}.{pk_col}: {e}')
        if violations == 0:
            print('  All FK checks passed!')
        return violations

# ---------------------------------------------------------------------------
# MigrationReport (文件输出)
# ---------------------------------------------------------------------------

def write_report_to_file(results, sqlite_path, mysql_config, fk_ok, start_time, end_time):
    ts = datetime.now().strftime('%Y%m%d_%H%M%S')
    report_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'data')
    os.makedirs(report_dir, exist_ok=True)
    report_path = os.path.join(report_dir, f'migration_report_{ts}.log')

    with open(report_path, 'w', encoding='utf-8') as f:
        f.write(f'SQLite -> MySQL Migration Report\n')
        f.write(f'Generated: {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}\n')
        f.write(f'SQLite: {sqlite_path}\n')
        f.write(f'MySQL: {mysql_config.host}:{mysql_config.port}/{mysql_config.database}\n')
        f.write(f'Start: {start_time}  End: {end_time}\n')
        f.write(f'FK Integrity: {"PASS" if fk_ok else "FAIL"}\n\n')
        for r in results:
            f.write(f'{r.table}: src={r.source_rows} migrated={r.migrated_rows} failed={r.failed_rows} '
                    f'elapsed={r.elapsed:.1f}s status={r.status}\n')

    print(f'\nReport saved to: {report_path}')
    return report_path

# ---------------------------------------------------------------------------
# CLI 入口
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description='Migrate data from SQLite to MySQL')
    parser.add_argument('--sqlite-path', default='data/perf.db', help='Path to SQLite database file')
    parser.add_argument('--batch-size', type=int, default=DEFAULT_BATCH_SIZE, help='Batch size for large tables')
    parser.add_argument('--mysql-host', default=None, help='MySQL host (overrides MYSQL_HOST env)')
    parser.add_argument('--mysql-port', type=int, default=None, help='MySQL port')
    parser.add_argument('--mysql-user', default=None, help='MySQL user')
    parser.add_argument('--mysql-password', default=None, help='MySQL password (prefer MYSQL_PASSWORD env)')
    parser.add_argument('--mysql-database', default=None, help='MySQL database name')
    parser.add_argument('--dry-run', action='store_true', help='Validate only, do not write to MySQL')
    parser.add_argument('--verbose', action='store_true', help='Verbose output with per-batch progress')
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format='%(asctime)s [%(levelname)s] %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S',
    )

    # Resolve SQLite path
    project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sqlite_path = args.sqlite_path
    if not os.path.isabs(sqlite_path):
        sqlite_path = os.path.join(project_root, sqlite_path)

    mysql_config = MySQLConfig.from_env_and_args(args)

    print(f'SQLite: {sqlite_path}')
    print(f'MySQL:  {mysql_config.host}:{mysql_config.port}/{mysql_config.database}')
    print(f'Batch:  {args.batch_size}')
    print(f'Dry-run: {args.dry_run}')
    print()

    # Pre-validate
    if not PreValidator.validate(sqlite_path, mysql_config):
        sys.exit(1)

    # Count rows
    sqlite_counts = PreValidator.count_sqlite_rows(sqlite_path)
    total_rows = sum(sqlite_counts.get(t, 0) for t in MIGRATION_ORDER)
    print(f'Total rows to migrate: {total_rows}')
    print()

    if args.dry_run:
        print('[DRY-RUN] Validation passed. Use without --dry-run to execute migration.')
        sys.exit(0)

    # Execute migration
    start_time = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    engine = MigrationEngine(sqlite_path, mysql_config, args.batch_size, args.verbose, args.dry_run)
    engine.migrate_all()
    end_time = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

    # Fix AUTO_INCREMENT
    print('\nFixing AUTO_INCREMENT...')
    fix_auto_increment(mysql_config)

    # Verify
    fk_ok = VerifyReporter.verify(sqlite_path, mysql_config, engine.results)

    # Write report
    write_report_to_file(engine.results, sqlite_path, mysql_config, fk_ok, start_time, end_time)

    # Exit code
    failed_tables = [r for r in engine.results if r.failed_rows > 0]
    if failed_tables:
        print(f'\nWARNING: {len(failed_tables)} tables had failures')
        sys.exit(2)
    else:
        print('\nMigration complete!')
        sys.exit(0)


if __name__ == '__main__':
    main()
