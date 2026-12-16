#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
在 MySQL 中创建所有表（完整 DDL）
按依赖拓扑排列建表顺序，支持幂等执行
"""
import os
import sys
import pymysql

MYSQL_CONFIG = {
    'host': os.environ.get('MYSQL_HOST', '127.0.0.1'),
    'port': int(os.environ.get('MYSQL_PORT', 3306)),
    'user': os.environ.get('MYSQL_USER', 'root'),
    'password': os.environ.get('MYSQL_PASSWORD', '123456'),
    'database': os.environ.get('MYSQL_DATABASE', 'fio_perf'),
    'charset': 'utf8mb4',
}

TABLES_SQL = []

# ============================================================
# Layer 0: 无外键
# ============================================================

TABLES_SQL.append("""
CREATE TABLE IF NOT EXISTS jump_hosts (
    id INT PRIMARY KEY AUTO_INCREMENT,
    name VARCHAR(255) NOT NULL,
    host VARCHAR(255) NOT NULL,
    port INT DEFAULT 22,
    username VARCHAR(255) NOT NULL,
    password VARCHAR(255),
    auth_type VARCHAR(50) DEFAULT 'password',
    key_file_path VARCHAR(500),
    key_passphrase VARCHAR(255),
    description TEXT,
    status VARCHAR(50) DEFAULT 'unknown',
    max_concurrent_sessions INT DEFAULT 20,
    is_active INT DEFAULT 1,
    last_check_at DATETIME,
    last_error TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 ROW_FORMAT=DYNAMIC
""")

TABLES_SQL.append("""
CREATE TABLE IF NOT EXISTS scenarios (
    id INT PRIMARY KEY AUTO_INCREMENT,
    name VARCHAR(255) NOT NULL UNIQUE,
    description TEXT,
    bs VARCHAR(255) NOT NULL DEFAULT '4k',
    rw VARCHAR(50) NOT NULL DEFAULT 'read',
    iodepth INT DEFAULT 1,
    numjobs INT DEFAULT 1,
    runtime INT DEFAULT 60,
    extra_opts TEXT,
    test_model VARCHAR(100) DEFAULT 'single_vol',
    rwmixread INT DEFAULT 70,
    precondition INT DEFAULT 0,
    precondition_bs VARCHAR(255) DEFAULT '1M',
    precondition_passes INT DEFAULT 1,
    warmup_rounds INT DEFAULT 0,
    think_time INT DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 ROW_FORMAT=DYNAMIC
""")

TABLES_SQL.append("""
CREATE TABLE IF NOT EXISTS task_templates (
    id INT PRIMARY KEY AUTO_INCREMENT,
    name VARCHAR(255) NOT NULL UNIQUE,
    description TEXT,
    config_json TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 ROW_FORMAT=DYNAMIC
""")

TABLES_SQL.append("""
CREATE TABLE IF NOT EXISTS baseline_categories (
    id INT PRIMARY KEY AUTO_INCREMENT,
    name VARCHAR(255) NOT NULL UNIQUE,
    display_name VARCHAR(255),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 ROW_FORMAT=DYNAMIC
""")

TABLES_SQL.append("""
CREATE TABLE IF NOT EXISTS custom_scripts (
    id INT PRIMARY KEY AUTO_INCREMENT,
    name VARCHAR(255) NOT NULL UNIQUE,
    description TEXT,
    current_version INT NOT NULL DEFAULT 1,
    workspace_id INT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 ROW_FORMAT=DYNAMIC
""")

TABLES_SQL.append("""
CREATE TABLE IF NOT EXISTS pipelines (
    id INT PRIMARY KEY AUTO_INCREMENT,
    name VARCHAR(255) NOT NULL,
    description TEXT,
    tags TEXT,
    created_by VARCHAR(255) DEFAULT '',
    status VARCHAR(50) DEFAULT 'active',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 ROW_FORMAT=DYNAMIC
""")

TABLES_SQL.append("""
CREATE TABLE IF NOT EXISTS workspaces (
    id INT PRIMARY KEY AUTO_INCREMENT,
    name VARCHAR(255) NOT NULL UNIQUE,
    description TEXT,
    color VARCHAR(50) DEFAULT '',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 ROW_FORMAT=DYNAMIC
""")

TABLES_SQL.append("""
CREATE TABLE IF NOT EXISTS test_cases (
    id INT PRIMARY KEY AUTO_INCREMENT,
    name VARCHAR(255) NOT NULL UNIQUE,
    description TEXT,
    bs VARCHAR(255) NOT NULL DEFAULT '4k',
    rw VARCHAR(50) NOT NULL DEFAULT 'randread',
    iodepth VARCHAR(100) NOT NULL DEFAULT '1',
    numjobs INT DEFAULT 1,
    runtime INT DEFAULT 60,
    rwmixread INT DEFAULT 70,
    extra_opts TEXT,
    exec_order INT DEFAULT 0,
    baseline_iops DOUBLE,
    baseline_bw DOUBLE,
    baseline_lat DOUBLE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 ROW_FORMAT=DYNAMIC
""")

TABLES_SQL.append("""
CREATE TABLE IF NOT EXISTS task_log_archives (
    id INT PRIMARY KEY AUTO_INCREMENT,
    task_id INT NOT NULL,
    file_path VARCHAR(500) NOT NULL UNIQUE,
    file_size INT NOT NULL DEFAULT 0,
    file_count INT NOT NULL DEFAULT 0,
    status VARCHAR(50) NOT NULL DEFAULT 'pending',
    error_msg TEXT,
    created_at DATETIME NOT NULL,
    completed_at DATETIME
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 ROW_FORMAT=DYNAMIC
""")

TABLES_SQL.append("""
CREATE TABLE IF NOT EXISTS task_sysinfo (
    task_id INT NOT NULL,
    node_id INT NOT NULL,
    host VARCHAR(255) NOT NULL,
    sysinfo_json TEXT,
    collected_at DATETIME,
    PRIMARY KEY (task_id, node_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 ROW_FORMAT=DYNAMIC
""")

TABLES_SQL.append("""
CREATE TABLE IF NOT EXISTS task_step_status (
    task_id INT NOT NULL,
    step_name VARCHAR(255) NOT NULL,
    status VARCHAR(50) DEFAULT 'pending',
    error_msg TEXT,
    updated_at DATETIME,
    PRIMARY KEY (task_id, step_name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 ROW_FORMAT=DYNAMIC
""")

# ============================================================
# Layer 1: 仅依赖 Layer 0
# ============================================================

TABLES_SQL.append("""
CREATE TABLE IF NOT EXISTS nodes (
    id INT PRIMARY KEY AUTO_INCREMENT,
    name VARCHAR(255) NOT NULL UNIQUE,
    host VARCHAR(255) NOT NULL,
    port INT DEFAULT 22,
    auth_type VARCHAR(50) DEFAULT 'password',
    username VARCHAR(255) NOT NULL,
    password VARCHAR(255) DEFAULT '',
    key_file_path VARCHAR(500) DEFAULT '',
    key_passphrase VARCHAR(255) DEFAULT '',
    need_ssh2nano INT DEFAULT 0,
    root_method VARCHAR(50) DEFAULT 'none',
    root_password VARCHAR(255) DEFAULT '',
    status VARCHAR(50) DEFAULT 'unknown',
    jump_host_id INT,
    ssh_status VARCHAR(50) DEFAULT 'unknown',
    ssh_fail_count INT DEFAULT 0,
    last_ssh_check_at DATETIME,
    last_ssh_success_at DATETIME,
    last_ssh_error TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (jump_host_id) REFERENCES jump_hosts(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 ROW_FORMAT=DYNAMIC
""")

TABLES_SQL.append("""
CREATE TABLE IF NOT EXISTS baseline_versions (
    id INT PRIMARY KEY AUTO_INCREMENT,
    category_id INT NOT NULL,
    version VARCHAR(255) NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (category_id) REFERENCES baseline_categories(id),
    UNIQUE KEY uk_cat_version (category_id, version)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 ROW_FORMAT=DYNAMIC
""")

TABLES_SQL.append("""
CREATE TABLE IF NOT EXISTS script_versions (
    id INT PRIMARY KEY AUTO_INCREMENT,
    script_id INT NOT NULL,
    version INT NOT NULL,
    file_path VARCHAR(500) NOT NULL,
    content_hash VARCHAR(255) NOT NULL,
    input_params TEXT NOT NULL,
    output_params TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (script_id) REFERENCES custom_scripts(id) ON DELETE CASCADE,
    UNIQUE KEY uk_script_version (script_id, version)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 ROW_FORMAT=DYNAMIC
""")

TABLES_SQL.append("""
CREATE TABLE IF NOT EXISTS script_executions (
    id INT PRIMARY KEY AUTO_INCREMENT,
    name VARCHAR(255) NOT NULL,
    script_id INT NOT NULL,
    script_version INT NOT NULL,
    status VARCHAR(50) NOT NULL DEFAULT 'pending',
    timeout INT NOT NULL DEFAULT 300,
    input_values TEXT NOT NULL,
    output_values TEXT,
    exit_code INT,
    started_at DATETIME,
    finished_at DATETIME,
    error_msg TEXT,
    progress_log MEDIUMTEXT,
    execution_mode VARCHAR(50) NOT NULL DEFAULT 'parallel',
    upload_fio INT NOT NULL DEFAULT 0,
    fio_version VARCHAR(50) NOT NULL DEFAULT '',
    ext_meta TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (script_id) REFERENCES custom_scripts(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 ROW_FORMAT=DYNAMIC
""")

TABLES_SQL.append("""
CREATE TABLE IF NOT EXISTS pipeline_nodes (
    id INT PRIMARY KEY AUTO_INCREMENT,
    pipeline_id INT NOT NULL,
    name VARCHAR(255) NOT NULL,
    task_type VARCHAR(50) NOT NULL DEFAULT 'fio_test',
    task_config TEXT,
    timeout_seconds INT DEFAULT 3600,
    retry_count INT DEFAULT 0,
    failure_strategy VARCHAR(50) DEFAULT 'abort',
    FOREIGN KEY (pipeline_id) REFERENCES pipelines(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 ROW_FORMAT=DYNAMIC
""")

TABLES_SQL.append("""
CREATE TABLE IF NOT EXISTS pipeline_runs (
    id INT PRIMARY KEY AUTO_INCREMENT,
    pipeline_id INT NOT NULL,
    trigger_type VARCHAR(50) DEFAULT 'manual',
    triggered_by VARCHAR(255) DEFAULT '',
    status VARCHAR(50) DEFAULT 'pending',
    error_msg TEXT,
    started_at DATETIME,
    finished_at DATETIME,
    scheduled_at DATETIME,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (pipeline_id) REFERENCES pipelines(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 ROW_FORMAT=DYNAMIC
""")

# ============================================================
# Layer 2: 依赖 Layer 0-1
# ============================================================

TABLES_SQL.append("""
CREATE TABLE IF NOT EXISTS tasks (
    id INT PRIMARY KEY AUTO_INCREMENT,
    name VARCHAR(255) NOT NULL,
    scenario_id INT NOT NULL,
    status VARCHAR(50) DEFAULT 'pending',
    error_msg TEXT,
    total_iops DOUBLE,
    total_bw DOUBLE,
    avg_lat DOUBLE,
    avg_lat_99 DOUBLE,
    avg_lat_999 DOUBLE,
    avg_lat_9999 DOUBLE,
    avg_lat_max DOUBLE,
    progress_log MEDIUMTEXT,
    started_at DATETIME,
    finished_at DATETIME,
    is_deleted INT DEFAULT 0,
    deleted_at VARCHAR(50),
    parent_task_id INT,
    workspace_id INT,
    scheduled_at DATETIME,
    think_time INT DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (scenario_id) REFERENCES scenarios(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 ROW_FORMAT=DYNAMIC
""")

TABLES_SQL.append("""
CREATE TABLE IF NOT EXISTS baseline_environments (
    id INT PRIMARY KEY AUTO_INCREMENT,
    version_id INT NOT NULL,
    env_name VARCHAR(255) NOT NULL,
    source_file VARCHAR(500),
    env_info TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (version_id) REFERENCES baseline_versions(id),
    UNIQUE KEY uk_ver_env (version_id, env_name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 ROW_FORMAT=DYNAMIC
""")

TABLES_SQL.append("""
CREATE TABLE IF NOT EXISTS execution_nodes (
    id INT PRIMARY KEY AUTO_INCREMENT,
    execution_id INT NOT NULL,
    node_id INT NOT NULL,
    status VARCHAR(50) NOT NULL DEFAULT 'pending',
    pid INT,
    exit_code INT,
    stdout_path VARCHAR(500),
    stderr_path VARCHAR(500),
    error_msg TEXT,
    started_at DATETIME,
    finished_at DATETIME,
    output_values TEXT,
    ext_meta TEXT,
    script_id INT,
    input_values TEXT,
    upload_fio INT,
    sort_order INT NOT NULL DEFAULT 0,
    FOREIGN KEY (execution_id) REFERENCES script_executions(id) ON DELETE CASCADE,
    FOREIGN KEY (node_id) REFERENCES nodes(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 ROW_FORMAT=DYNAMIC
""")

TABLES_SQL.append("""
CREATE TABLE IF NOT EXISTS pipeline_edges (
    id INT PRIMARY KEY AUTO_INCREMENT,
    pipeline_id INT NOT NULL,
    from_node_id INT NOT NULL,
    to_node_id INT NOT NULL,
    edge_type VARCHAR(50) DEFAULT 'serial',
    parallel_mode VARCHAR(50) DEFAULT 'all',
    FOREIGN KEY (pipeline_id) REFERENCES pipelines(id) ON DELETE CASCADE,
    FOREIGN KEY (from_node_id) REFERENCES pipeline_nodes(id) ON DELETE CASCADE,
    FOREIGN KEY (to_node_id) REFERENCES pipeline_nodes(id) ON DELETE CASCADE,
    UNIQUE KEY uk_edge (from_node_id, to_node_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 ROW_FORMAT=DYNAMIC
""")

TABLES_SQL.append("""
CREATE TABLE IF NOT EXISTS pipeline_node_runs (
    id INT PRIMARY KEY AUTO_INCREMENT,
    run_id INT NOT NULL,
    node_id INT NOT NULL,
    status VARCHAR(50) DEFAULT 'pending',
    error_msg TEXT,
    retry_used INT DEFAULT 0,
    started_at DATETIME,
    finished_at DATETIME,
    script_execution_id INT,
    actual_task_id INT DEFAULT NULL,
    FOREIGN KEY (run_id) REFERENCES pipeline_runs(id) ON DELETE CASCADE,
    FOREIGN KEY (node_id) REFERENCES pipeline_nodes(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 ROW_FORMAT=DYNAMIC
""")

TABLES_SQL.append("""
CREATE TABLE IF NOT EXISTS node_devices (
    id INT PRIMARY KEY AUTO_INCREMENT,
    node_id INT NOT NULL,
    device_path VARCHAR(255) NOT NULL,
    device_type VARCHAR(50) DEFAULT '',
    size_gb INT DEFAULT 0,
    scheduler VARCHAR(50) DEFAULT '',
    is_active INT DEFAULT 1,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (node_id) REFERENCES nodes(id),
    UNIQUE KEY uk_node_device (node_id, device_path)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 ROW_FORMAT=DYNAMIC
""")

TABLES_SQL.append("""
CREATE TABLE IF NOT EXISTS test_host_configs (
    id INT PRIMARY KEY AUTO_INCREMENT,
    name VARCHAR(255) NOT NULL UNIQUE,
    description TEXT,
    node_id INT NOT NULL,
    devices TEXT NOT NULL,
    is_pressure INT DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (node_id) REFERENCES nodes(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 ROW_FORMAT=DYNAMIC
""")

# ============================================================
# Layer 3: 依赖 Layer 0-2
# ============================================================

TABLES_SQL.append("""
CREATE TABLE IF NOT EXISTS task_nodes (
    id INT PRIMARY KEY AUTO_INCREMENT,
    task_id INT NOT NULL,
    node_id INT NOT NULL,
    devices TEXT NOT NULL,
    device_id INT NOT NULL DEFAULT 0,
    scenario_id INT NOT NULL DEFAULT 0,
    exec_order INT DEFAULT 0,
    fio_bs VARCHAR(255) DEFAULT '',
    fio_rw VARCHAR(50) DEFAULT '',
    fio_iodepth INT DEFAULT 0,
    numjobs INT DEFAULT 1,
    rwmixread INT DEFAULT 70,
    runtime INT DEFAULT 0,
    size VARCHAR(50) DEFAULT '',
    offset VARCHAR(50) DEFAULT '',
    direct INT DEFAULT 1,
    time_based INT DEFAULT 1,
    extra_opts TEXT,
    start_delay INT DEFAULT 0,
    effective_runtime INT DEFAULT 0,
    status VARCHAR(50) DEFAULT 'pending',
    started_at DATETIME,
    finished_at DATETIME,
    fio_exit_code INT DEFAULT -1,
    error_msg TEXT,
    iops DOUBLE,
    iops_read DOUBLE,
    iops_write DOUBLE,
    bw DOUBLE,
    bw_read DOUBLE,
    bw_write DOUBLE,
    lat_avg DOUBLE,
    read_lat DOUBLE,
    write_lat DOUBLE,
    lat_99 DOUBLE,
    lat_999 DOUBLE,
    lat_9999 DOUBLE,
    lat_max DOUBLE,
    fio_version VARCHAR(50),
    fio_path VARCHAR(500),
    data_quality_status VARCHAR(50) DEFAULT 'not_checked',
    data_quality_msg TEXT,
    parser_version VARCHAR(50),
    remote_cleanup INT DEFAULT 0,
    remote_debug_dir VARCHAR(500),
    old_sub_task_id INT DEFAULT 0,
    ch_sync_status VARCHAR(50) DEFAULT 'pending',
    ch_row_count INT DEFAULT 0,
    FOREIGN KEY (task_id) REFERENCES tasks(id),
    FOREIGN KEY (node_id) REFERENCES nodes(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 ROW_FORMAT=DYNAMIC
""")

TABLES_SQL.append("""
CREATE TABLE IF NOT EXISTS sub_tasks (
    id INT PRIMARY KEY AUTO_INCREMENT,
    task_id INT NOT NULL,
    scenario_id INT NOT NULL,
    node_id INT NOT NULL,
    device VARCHAR(255) NOT NULL,
    exec_order INT DEFAULT 0,
    runtime INT DEFAULT 0,
    effective_runtime INT,
    status VARCHAR(50) DEFAULT 'pending',
    iops DOUBLE,
    bw DOUBLE,
    lat_avg DOUBLE,
    lat_99 DOUBLE,
    lat_999 DOUBLE,
    lat_9999 DOUBLE,
    lat_max DOUBLE,
    fio_output TEXT,
    started_at DATETIME,
    finished_at DATETIME,
    fio_exit_code INT DEFAULT -1,
    fio_bs VARCHAR(255),
    fio_rw VARCHAR(50),
    fio_iodepth INT DEFAULT 0,
    data_quality_status VARCHAR(50) DEFAULT 'not_checked',
    data_quality_msg TEXT,
    parser_version VARCHAR(50),
    error_msg TEXT,
    iops_read DOUBLE,
    iops_write DOUBLE,
    bw_read DOUBLE,
    bw_write DOUBLE,
    read_lat DOUBLE,
    write_lat DOUBLE,
    fio_version VARCHAR(50),
    fio_path VARCHAR(500),
    remote_cleanup INT DEFAULT 0,
    host VARCHAR(255),
    username VARCHAR(255),
    password VARCHAR(255),
    port INT DEFAULT 22,
    auth_type VARCHAR(50),
    key_file_path VARCHAR(500),
    key_passphrase VARCHAR(255),
    need_ssh2nano INT DEFAULT 0,
    root_method VARCHAR(50),
    root_password VARCHAR(255),
    jump_host_id INT,
    scenario_name VARCHAR(255),
    node_name VARCHAR(255),
    bs VARCHAR(255) DEFAULT '4k',
    rw VARCHAR(50) DEFAULT 'read',
    iodepth INT DEFAULT 1,
    numjobs INT DEFAULT 1,
    start_delay DOUBLE DEFAULT 0,
    precondition INT DEFAULT 0,
    precondition_bs VARCHAR(255) DEFAULT '1M',
    precondition_passes INT DEFAULT 1,
    warmup_rounds INT DEFAULT 0,
    remote_debug_dir VARCHAR(500),
    quality_status VARCHAR(50) DEFAULT 'not_checked',
    quality_msg TEXT,
    ch_sync_status VARCHAR(50),
    ch_row_count INT,
    FOREIGN KEY (task_id) REFERENCES tasks(id),
    FOREIGN KEY (scenario_id) REFERENCES scenarios(id),
    FOREIGN KEY (node_id) REFERENCES nodes(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 ROW_FORMAT=DYNAMIC
""")

TABLES_SQL.append("""
CREATE TABLE IF NOT EXISTS results (
    id INT PRIMARY KEY AUTO_INCREMENT,
    task_id INT NOT NULL,
    node_id INT NOT NULL,
    sub_task_id INT,
    device VARCHAR(255) NOT NULL,
    iops DOUBLE,
    bw DOUBLE,
    lat_avg DOUBLE,
    lat_99 DOUBLE,
    lat_999 DOUBLE,
    lat_9999 DOUBLE,
    lat_max DOUBLE,
    fio_json TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (task_id) REFERENCES tasks(id),
    FOREIGN KEY (node_id) REFERENCES nodes(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 ROW_FORMAT=DYNAMIC
""")

TABLES_SQL.append("""
CREATE TABLE IF NOT EXISTS latency_samples (
    id INT PRIMARY KEY AUTO_INCREMENT,
    task_id INT NOT NULL,
    sub_task_id INT,
    task_node_id INT DEFAULT 0,
    node_id INT NOT NULL,
    second INT NOT NULL,
    timestamp VARCHAR(50) DEFAULT '',
    lat_avg DOUBLE,
    lat_p99 DOUBLE,
    lat_p999 DOUBLE,
    lat_p9999 DOUBLE,
    lat_max DOUBLE,
    iops DOUBLE,
    bw DOUBLE,
    iops_read DOUBLE,
    iops_write DOUBLE,
    bw_read DOUBLE,
    bw_write DOUBLE,
    read_lat DOUBLE,
    write_lat DOUBLE,
    FOREIGN KEY (task_id) REFERENCES tasks(id),
    FOREIGN KEY (sub_task_id) REFERENCES sub_tasks(id),
    FOREIGN KEY (node_id) REFERENCES nodes(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 ROW_FORMAT=DYNAMIC
""")

TABLES_SQL.append("""
CREATE TABLE IF NOT EXISTS iostat_samples (
    id INT PRIMARY KEY AUTO_INCREMENT,
    task_id INT NOT NULL,
    sub_task_id INT,
    task_node_id INT DEFAULT 0,
    device VARCHAR(255) NOT NULL,
    source_device VARCHAR(255),
    second INT NOT NULL,
    timestamp VARCHAR(50),
    r_iops DOUBLE,
    w_iops DOUBLE,
    r_bw_kbs DOUBLE,
    w_bw_kbs DOUBLE,
    r_await_ms DOUBLE,
    w_await_ms DOUBLE,
    await_ms DOUBLE,
    aqu_sz DOUBLE,
    util_pct DOUBLE,
    tps DOUBLE,
    raw_json TEXT,
    collector_status VARCHAR(50) DEFAULT 'ok',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (task_id) REFERENCES tasks(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 ROW_FORMAT=DYNAMIC
""")

TABLES_SQL.append("""
CREATE TABLE IF NOT EXISTS baselines (
    id INT PRIMARY KEY AUTO_INCREMENT,
    scenario_id INT NOT NULL,
    task_id INT NOT NULL,
    description TEXT,
    is_active INT DEFAULT 1,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (scenario_id) REFERENCES scenarios(id),
    FOREIGN KEY (task_id) REFERENCES tasks(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 ROW_FORMAT=DYNAMIC
""")

TABLES_SQL.append("""
CREATE TABLE IF NOT EXISTS environments (
    id INT PRIMARY KEY AUTO_INCREMENT,
    task_id INT NOT NULL UNIQUE,
    version VARCHAR(100),
    cluster_info TEXT,
    pool_config TEXT,
    notes TEXT,
    FOREIGN KEY (task_id) REFERENCES tasks(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 ROW_FORMAT=DYNAMIC
""")

TABLES_SQL.append("""
CREATE TABLE IF NOT EXISTS task_scenarios (
    id INT PRIMARY KEY AUTO_INCREMENT,
    task_id INT NOT NULL,
    scenario_id INT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uk_task_scenario (task_id, scenario_id),
    FOREIGN KEY (task_id) REFERENCES tasks(id),
    FOREIGN KEY (scenario_id) REFERENCES scenarios(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 ROW_FORMAT=DYNAMIC
""")

TABLES_SQL.append("""
CREATE TABLE IF NOT EXISTS task_test_config (
    id INT PRIMARY KEY AUTO_INCREMENT,
    task_id INT NOT NULL,
    host_config_id INT NOT NULL,
    test_case_id INT NOT NULL,
    exec_order INT DEFAULT 0,
    UNIQUE KEY uk_task_config (task_id, host_config_id, test_case_id),
    FOREIGN KEY (task_id) REFERENCES tasks(id),
    FOREIGN KEY (host_config_id) REFERENCES test_host_configs(id),
    FOREIGN KEY (test_case_id) REFERENCES test_cases(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 ROW_FORMAT=DYNAMIC
""")

# ============================================================
# Layer 4: 依赖 Layer 3
# ============================================================

TABLES_SQL.append("""
CREATE TABLE IF NOT EXISTS baseline_perf_data (
    id INT PRIMARY KEY AUTO_INCREMENT,
    env_id INT NOT NULL,
    sheet_name VARCHAR(255),
    test_case VARCHAR(255) NOT NULL,
    iops DOUBLE,
    bw_mbs DOUBLE,
    lat_ms DOUBLE,
    lat_90_ms DOUBLE,
    lat_99_ms DOUBLE,
    lat_max_ms DOUBLE,
    iodepth INT,
    stability DOUBLE,
    jitter_rate DOUBLE,
    lat_stddev_ms DOUBLE,
    extra_data TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (env_id) REFERENCES baseline_environments(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 ROW_FORMAT=DYNAMIC
""")

TABLES_SQL.append("""
CREATE TABLE IF NOT EXISTS task_node_logs (
    id INT PRIMARY KEY AUTO_INCREMENT,
    task_node_id INT NOT NULL,
    task_id INT NOT NULL,
    status VARCHAR(50) NOT NULL DEFAULT 'pending',
    remote_file_count INT,
    remote_file_list TEXT,
    error_msg TEXT,
    started_at DATETIME,
    completed_at DATETIME
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 ROW_FORMAT=DYNAMIC
""")


# ============================================================
# 索引定义
# ============================================================

INDEXES_SQL = [
    "CREATE INDEX idx_latency_task_subtask ON latency_samples(task_id, sub_task_id)",
    "CREATE INDEX idx_latency_task ON latency_samples(task_id)",
    "CREATE UNIQUE INDEX idx_latency_task_node_second ON latency_samples(task_node_id, second)",
    "CREATE INDEX idx_latency_task_node ON latency_samples(task_node_id)",
    "CREATE INDEX idx_results_task ON results(task_id)",
    "CREATE INDEX idx_results_subtask ON results(sub_task_id)",
    "CREATE INDEX idx_sub_tasks_task ON sub_tasks(task_id)",
    "CREATE INDEX idx_task_nodes_task ON task_nodes(task_id)",
    "CREATE INDEX idx_task_nodes_scenario ON task_nodes(task_id, scenario_id)",
    "CREATE INDEX idx_task_nodes_status ON task_nodes(task_id, status)",
    "CREATE INDEX idx_task_nodes_node_device ON task_nodes(node_id, device_id)",
    "CREATE INDEX idx_baselines_scenario ON baselines(scenario_id)",
    "CREATE INDEX idx_jump_hosts_active ON jump_hosts(is_active)",
    "CREATE INDEX idx_iostat_task ON iostat_samples(task_id)",
    "CREATE INDEX idx_iostat_subtask ON iostat_samples(sub_task_id)",
    "CREATE INDEX idx_iostat_device ON iostat_samples(task_id, device)",
    "CREATE INDEX idx_baseline_perf_env ON baseline_perf_data(env_id)",
    "CREATE INDEX idx_baseline_perf_test ON baseline_perf_data(test_case)",
    "CREATE INDEX idx_baseline_env_version ON baseline_environments(version_id)",
    "CREATE INDEX idx_baseline_ver_cat ON baseline_versions(category_id)",
    "CREATE INDEX idx_script_version_unique ON script_versions(script_id, version)",
    "CREATE INDEX idx_exec_status ON script_executions(status)",
    "CREATE INDEX idx_exec_script ON script_executions(script_id)",
    "CREATE INDEX idx_exec_created ON script_executions(created_at)",
    "CREATE INDEX idx_exec_node_exec ON execution_nodes(execution_id)",
    "CREATE INDEX idx_exec_node_node ON execution_nodes(node_id)",
    "CREATE INDEX idx_task_scenarios_task ON task_scenarios(task_id)",
    "CREATE INDEX idx_node_devices_node ON node_devices(node_id)",
    "CREATE INDEX idx_pipeline_nodes_pipeline ON pipeline_nodes(pipeline_id)",
    "CREATE INDEX idx_pipeline_edges_pipeline ON pipeline_edges(pipeline_id)",
    "CREATE INDEX idx_pipeline_runs_pipeline ON pipeline_runs(pipeline_id)",
    "CREATE INDEX idx_pipeline_node_runs_run ON pipeline_node_runs(run_id)",
    "CREATE INDEX idx_pipeline_node_runs_node ON pipeline_node_runs(node_id)",
    "CREATE INDEX idx_tla_task_id ON task_log_archives(task_id)",
    "CREATE INDEX idx_tnl_task_node_id ON task_node_logs(task_node_id)",
    "CREATE INDEX idx_tnl_task_id ON task_node_logs(task_id)",
]


DEFAULT_SCENARIOS = [
    {'name': '4k_randread_qd1', 'description': '', 'bs': '4k', 'rw': 'randread', 'iodepth': 1, 'numjobs': 1, 'runtime': 60, 'extra_opts': '', 'test_model': 'single_vol'},
    {'name': '4k_randwrite_qd1', 'description': '4K随机写时延测试', 'bs': '4k', 'rw': 'randwrite', 'iodepth': 1, 'numjobs': 1, 'runtime': 60, 'extra_opts': '', 'test_model': 'single_vol'},
    {'name': '4k_seqread_qd1', 'description': '4K顺序读时延测试', 'bs': '4k', 'rw': 'read', 'iodepth': 1, 'numjobs': 1, 'runtime': 60, 'extra_opts': '', 'test_model': 'single_vol'},
    {'name': '4k_seqwrite_qd1', 'description': '4K顺序写时延测试', 'bs': '4k', 'rw': 'write', 'iodepth': 1, 'numjobs': 1, 'runtime': 60, 'extra_opts': '', 'test_model': 'single_vol'},
    {'name': '8k_randread_qd1', 'description': '8K随机读时延测试', 'bs': '8k', 'rw': 'randread', 'iodepth': 1, 'numjobs': 1, 'runtime': 60, 'extra_opts': '', 'test_model': 'single_vol'},
    {'name': '8k_randwrite_qd1', 'description': '8K随机写时延测试', 'bs': '8k', 'rw': 'randwrite', 'iodepth': 1, 'numjobs': 1, 'runtime': 60, 'extra_opts': '', 'test_model': 'single_vol'},
    {'name': '8k_seqread_qd128_j1', 'description': '8K顺序读IOPS测试（单并发）', 'bs': '8k', 'rw': 'read', 'iodepth': 128, 'numjobs': 1, 'runtime': 60, 'extra_opts': '', 'test_model': 'single_vol'},
    {'name': '8k_seqwrite_qd128_j1', 'description': '8K顺序写IOPS测试（单并发）', 'bs': '8k', 'rw': 'write', 'iodepth': 128, 'numjobs': 1, 'runtime': 60, 'extra_opts': '', 'test_model': 'single_vol'},
    {'name': '8k_seqread_qd128_j4', 'description': '8K顺序读IOPS测试（4并发）', 'bs': '8k', 'rw': 'read', 'iodepth': 128, 'numjobs': 4, 'runtime': 60, 'extra_opts': '', 'test_model': 'single_vbs'},
    {'name': '8k_seqwrite_qd128_j4', 'description': '8K顺序写IOPS测试（4并发）', 'bs': '8k', 'rw': 'write', 'iodepth': 128, 'numjobs': 4, 'runtime': 60, 'extra_opts': '', 'test_model': 'single_vbs'},
    {'name': '1m_seqread_qd32_j1', 'description': '1M顺序读带宽测试（单并发）', 'bs': '1024k', 'rw': 'read', 'iodepth': 32, 'numjobs': 1, 'runtime': 60, 'extra_opts': '', 'test_model': 'single_vol'},
    {'name': '1m_seqwrite_qd32_j1', 'description': '1M顺序写带宽测试（单并发）', 'bs': '1024k', 'rw': 'write', 'iodepth': 32, 'numjobs': 1, 'runtime': 60, 'extra_opts': '', 'test_model': 'single_vol'},
    {'name': '1m_seqread_qd32_j2', 'description': '1M顺序读带宽测试（2并发）', 'bs': '1024k', 'rw': 'read', 'iodepth': 32, 'numjobs': 2, 'runtime': 60, 'extra_opts': '', 'test_model': 'single_vbs'},
]



# MariaDB 5.5 compatibility settings
_SET_GLOBAL_SQL = [
    "SET GLOBAL innodb_file_format = 'Barracuda'",
    "SET GLOBAL innodb_large_prefix = ON",
    "SET GLOBAL innodb_file_per_table = ON",
]

def create_database_if_not_exists():
    """如果数据库不存在则创建"""
    cfg = MYSQL_CONFIG.copy()
    db_name = cfg.pop('database')
    conn = pymysql.connect(**cfg)
    cursor = conn.cursor()
    cursor.execute(f"CREATE DATABASE IF NOT EXISTS `{db_name}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci")
    conn.commit()
    conn.close()
    print(f"数据库 `{db_name}` 已就绪")


def init_database():
    """创建所有表并插入默认数据"""
    create_database_if_not_exists()

    conn = pymysql.connect(**MYSQL_CONFIG)
    cursor = conn.cursor()

    # Apply MariaDB 5.5 compatibility settings
    for sql in _SET_GLOBAL_SQL:
        try:
            cursor.execute(sql)
        except Exception as e:
            print(f'Warning: {sql} failed: {e}')

    for sql in TABLES_SQL:
        try:
            cursor.execute(sql)
        except Exception as e:
            print(f'ERROR: {e}')
            print(f'  SQL: {sql[:100]}...')

    for sql in INDEXES_SQL:
        try:
            cursor.execute(sql)
        except Exception as e:
            if 'Duplicate key name' in str(e):
                pass
            else:
                print(f'INDEX ERROR: {e}')

    # 插入默认场景
    for scenario in DEFAULT_SCENARIOS:
        try:
            cursor.execute("""
                INSERT IGNORE INTO scenarios (name, description, bs, rw, iodepth, numjobs, runtime, extra_opts, test_model)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """, (
                scenario['name'], scenario['description'], scenario['bs'],
                scenario['rw'], scenario['iodepth'], scenario['numjobs'],
                scenario['runtime'], scenario['extra_opts'], scenario['test_model'],
            ))
        except Exception as e:
            print(f'DEFAULT SCENARIO ERROR: {e}')

    conn.commit()
    conn.close()
    print('All tables created and default data inserted.')


if __name__ == '__main__':
    init_database()
