# -*- coding: utf-8 -*-
"""
Flask Web 应用入口
FIO 性能测试平台
"""
import os
import time
import hashlib
from pathlib import Path
from datetime import datetime, timedelta
from flask import Flask, render_template, jsonify, send_from_directory
from config import Config
from models import get_db_connection
from routes import register_blueprints

# Vue 构建产物目录
VUE_DIST_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'frontend', 'dist')


def _file_hash(path):
    """计算文件 MD5 hash（前12位），用于版本一致性检查"""
    try:
        with open(path, 'rb') as f:
            return hashlib.md5(f.read()).hexdigest()[:12]
    except:
        return 'unknown'


BOOT_VERSION = {
    'pid': os.getpid(),
    'start_time': time.time(),
    'task_engine_hash': _file_hash('services/task_engine.py'),
    'app_hash': _file_hash('app.py'),
        'routes_hash': _file_hash('routes/tasks/__init__.py'),
    'parser_hash': _file_hash('services/latency_parser.py'),
}


# Quiet 模式：静默噪音日志
if os.environ.get('FIO_LOG_LEVEL') == 'quiet':
    import logging as _logging
    _logging.getLogger('paramiko.transport').setLevel(_logging.WARNING)
    # 静默 CH 和 Forward handler 错误（通过 logger 名称过滤）
    class QuietFilter(_logging.Filter):
        def filter(self, record):
            msg = record.getMessage()
            noise_keywords = [
                'Forward handler',
                'Unexpected Http',
                '[CH]',
                '[SSH]',
                'via jump',
                'Connection closed by remote host',
                'ChannelException'
            ]
            return not any(kw in msg for kw in noise_keywords)

    # 给 root logger 加过滤器
    root_logger = _logging.getLogger()
    quiet_filter = QuietFilter()
    for handler in root_logger.handlers:
        handler.addFilter(quiet_filter)

# 创建 Flask 应用
app = Flask(__name__)
app.config.from_object(Config)
app.secret_key = Config.SECRET_KEY

# 启动时打印 backend 模式
import logging
logging.info('[CONFIG] STORAGE_BACKEND=%s', app.config.get('STORAGE_BACKEND', 'clickhouse'))


def init_application():
    """初始化应用（数据库等）"""
    import logging as _logging
    _logger = _logging.getLogger(__name__)
    try:
        from init_db_mysql import init_database
        init_database()
    except Exception as e:
        _logger.error('init_database failed: %s', e)
        print(f'[WARNING] init_database failed: {e}')
    try:
        from models.task_scenario import TaskScenarioModel
        TaskScenarioModel.ensure_table()
    except Exception as e:
        _logger.error('TaskScenarioModel.ensure_table failed: %s', e)
        print(f'[WARNING] TaskScenarioModel.ensure_table failed: {e}')
    try:
        from models.scenario import ScenarioModel
        ScenarioModel.ensure_table()
    except Exception as e:
        _logger.error('ScenarioModel.ensure_table failed: %s', e)
        print(f'[WARNING] ScenarioModel.ensure_table failed: {e}')
    try:
        from models.env_param import EnvParamModel
        EnvParamModel.ensure_tables()
    except Exception as e:
        _logger.error('EnvParamModel.ensure_tables failed: %s', e)
        print(f'[WARNING] EnvParamModel.ensure_tables failed: {e}')


@app.route('/api/version')
def api_version():
    """版本一致性检查：返回启动时与当前磁盘的代码 hash 对比"""
    current = {
        'task_engine_hash': _file_hash('services/task_engine.py'),
        'app_hash': _file_hash('app.py'),
    'routes_hash': _file_hash('routes/tasks/__init__.py'),
        'parser_hash': _file_hash('services/latency_parser.py'),
    }
    changed = any(
        BOOT_VERSION.get(k) != current.get(k)
        for k in current
    )
    return jsonify({
        **BOOT_VERSION,
        'current_disk': current,
        'code_changed_after_start': changed,
    })


# Vue SPA 托管：生产模式下 Flask 直接服务构建产物
# 优先级：/api/* 走 JSON API → /static/* 走 Flask static → Vue assets → SPA fallback
def _is_vue_available():
    """检查 Vue 构建产物是否存在"""
    return os.path.isfile(os.path.join(VUE_DIST_DIR, 'index.html'))


@app.route('/assets/<path:filename>')
def vue_assets(filename):
    """服务 Vue 构建产物中的静态资源（JS/CSS/图片等）"""
    resp = send_from_directory(os.path.join(VUE_DIST_DIR, 'assets'), filename)
    # Hashed assets: no-cache 让浏览器每次验证 ETag，部署后立即生效
    resp.headers['Cache-Control'] = 'no-cache, must-revalidate'
    return resp


@app.route('/', endpoint='index')
def index():
    """首页：有 Vue 构建产物则返回 SPA，否则回退到 Jinja2 模板"""
    if _is_vue_available():
        resp = send_from_directory(VUE_DIST_DIR, 'index.html')
        resp.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
        resp.headers['Pragma'] = 'no-cache'
        resp.headers['Expires'] = '0'
        return resp
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('SELECT COUNT(*) as count FROM nodes')
    stats = {'nodes': cursor.fetchone()['count']}
    cursor.execute('SELECT COUNT(*) as count FROM scenarios')
    stats['scenarios'] = cursor.fetchone()['count']
    cursor.execute('SELECT COUNT(*) as count FROM tasks WHERE (is_deleted=0 OR is_deleted IS NULL)')
    stats['tasks'] = cursor.fetchone()['count']
    cursor.execute('SELECT COUNT(*) as count FROM baselines WHERE is_active = 1')
    stats['baselines'] = cursor.fetchone()['count']
    cursor.execute('''
        SELECT t.*, s.name as scenario_name
        FROM tasks t
        LEFT JOIN scenarios s ON t.scenario_id = s.id
        WHERE (t.is_deleted=0 OR t.is_deleted IS NULL)
        ORDER BY t.created_at DESC
        LIMIT 5
    ''')
    recent_tasks = [dict(row) for row in cursor.fetchall()]
    conn.close()
    return render_template('index.html', stats=stats, recent_tasks=recent_tasks)


@app.errorhandler(404)
def spa_fallback(e):
    """SPA fallback：非 /api/ 非 /static/ 的 404 路径返回 Vue index.html，
    让 Vue Router 处理前端路由。无 Vue 构建产物时返回原始 404。"""
    if _is_vue_available():
        from flask import request
        if request.path.startswith('/api/') or request.path.startswith('/static/'):
            return jsonify({'success': False, 'error': 'Not found'}), 404
        return send_from_directory(VUE_DIST_DIR, 'index.html')
    return jsonify({'success': False, 'error': 'Not found'}), 404


@app.route('/api/dashboard/stats', endpoint='api_dashboard_stats')
def api_dashboard_stats():
    """Dashboard 统计数据 API"""
    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute('SELECT COUNT(*) as count FROM nodes')
    stats = {'nodes': cursor.fetchone()['count']}
    cursor.execute('SELECT COUNT(*) as count FROM scenarios')
    stats['scenarios'] = cursor.fetchone()['count']
    cursor.execute('SELECT COUNT(*) as count FROM tasks WHERE (is_deleted=0 OR is_deleted IS NULL)')
    stats['tasks'] = cursor.fetchone()['count']
    cursor.execute('SELECT COUNT(*) as count FROM baselines WHERE is_active = 1')
    stats['baselines'] = cursor.fetchone()['count']

    cursor.execute('''
        SELECT t.id, t.name, t.status, t.total_iops, t.created_at,
               s.name as scenario_name
        FROM tasks t
        LEFT JOIN scenarios s ON t.scenario_id = s.id
        WHERE (t.is_deleted=0 OR t.is_deleted IS NULL)
        ORDER BY t.created_at DESC
        LIMIT 5
    ''')
    recent_tasks = [dict(row) for row in cursor.fetchall()]
    conn.close()

    return jsonify({'success': True, 'stats': stats, 'recent_tasks': recent_tasks})


# 注册所有路由
register_blueprints(app)

# 初始化应用（数据库等）
init_application()


def startup_recovery():
    """启动恢复：清理孤儿任务 + N天前的远端文件（所有终态任务）"""
    import time as _time
    for _attempt in range(3):
        try:
            _startup_recovery_inner()
            return
        except Exception as e:
            err_code = getattr(e, 'args', [None])[0]
            if err_code == 1213 and _attempt < 2:
                print(f"[StartupRecovery] 死锁，第 {_attempt+1} 次重试...")
                _time.sleep(2)
                continue
            # DB 连接失败时不崩溃，让 Flask 正常启动
            print(f"[StartupRecovery] 跳过（数据库不可用）: {e}")
            return


def _startup_recovery_inner():
    conn = get_db_connection()
    cursor = conn.cursor()

    # 1. 查出需要清理的孤儿任务
    #    只清理 running/checking/pausing（进程崩溃时正在执行的任务）
    #    不清理 pending（可能是定时任务/流水线待执行的任务，重启不应误杀）
    cursor.execute("""
        SELECT id FROM tasks
        WHERE status IN ('running', 'checking', 'pausing')
    """)
    orphan_tasks = cursor.fetchall()

    if not orphan_tasks:
        print("[StartupRecovery] 无需清理")
    else:
        orphan_ids = [row['id'] for row in orphan_tasks]

        now_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        # 2. 更新孤儿任务（pausing → paused，其他 → failed）
        cursor.execute("""
            UPDATE tasks
            SET status = CASE WHEN status = 'pausing' THEN 'paused' ELSE 'failed' END,
                finished_at = CASE WHEN status = 'pausing' THEN finished_at ELSE %s END,
                error_msg = CASE WHEN status = 'pausing' THEN error_msg ELSE '进程重启，任务中断，请重新提交或复跑失败的子任务' END
            WHERE status IN ('running', 'checking', 'pausing')
        """, (now_str,))

        # 3. 更新对应的子任务
        # pausing 任务的 running/checking 子任务 → pending（可恢复），其他孤儿任务的 → failed
        placeholders = ','.join(['%s'] * len(orphan_ids))
        # 先找出哪些是 pausing 恢复为 paused 的任务
        cursor.execute(f"""
            SELECT id FROM tasks WHERE id IN ({placeholders}) AND status = 'paused'
        """, orphan_ids)
        paused_ids = [row['id'] for row in cursor.fetchall()]
        if paused_ids:
            paused_ph = ','.join(['%s'] * len(paused_ids))
            cursor.execute(f"""
                UPDATE task_nodes
                SET status = 'pending'
                WHERE task_id IN ({paused_ph})
                AND status IN ('running', 'checking')
            """, paused_ids)
        # 剩余孤儿任务的 running/checking 子任务 → failed（不清理 pending 子任务）
        non_paused_ids = [i for i in orphan_ids if i not in paused_ids]
        if non_paused_ids:
            non_paused_ph = ','.join(['%s'] * len(non_paused_ids))
            cursor.execute(f"""
                UPDATE task_nodes
                SET status = 'failed',
                    finished_at = %s
                WHERE task_id IN ({non_paused_ph})
                AND status IN ('running', 'checking')
            """, [now_str] + non_paused_ids)

        conn.commit()
        print(f"[StartupRecovery] 已清理 {len(orphan_ids)} 个孤儿任务: {orphan_ids}")

    # 4. 将 N 天前终态子任务标记为已清理（远端 /tmp 重启自动清理，无需 SSH）
    try:
        retention_days = Config.REMOTE_LOG_RETENTION_DAYS
        cutoff_time = (datetime.now() - timedelta(days=retention_days)).strftime('%Y-%m-%d %H:%M:%S')
        cursor.execute("""
            UPDATE task_nodes
            SET remote_cleanup = 1
            WHERE status IN ('completed', 'failed', 'partial_failed', 'cancelled', 'timeout', 'collect_failed')
            AND finished_at < %s
            AND (remote_cleanup IS NULL OR remote_cleanup = 0)
        """, (cutoff_time,))
        marked = cursor.rowcount
        if marked > 0:
            conn.commit()
        print(f"[StartupRecovery] 已标记 {marked} 个 {retention_days} 天前的子任务为已清理")
    except Exception as e:
        print(f"[StartupRecovery] 标记清理异常: {e}")

    # 5. 恢复孤儿脚本执行
    try:
        cursor.execute("""
            SELECT id FROM script_executions
            WHERE status IN ('running', 'pending')
        """)
        orphan_execs = cursor.fetchall()
        if orphan_execs:
            orphan_exec_ids = [row['id'] for row in orphan_execs]
            now_str_2 = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

            # 更新 script_executions
            cursor.execute("""
                UPDATE script_executions
                SET status = 'failed',
                    finished_at = %s,
                    error_msg = '进程重启，脚本执行中断'
                WHERE status IN ('running', 'pending')
            """, (now_str_2,))

            # 更新 execution_nodes
            placeholders = ','.join(['%s'] * len(orphan_exec_ids))
            cursor.execute(f"""
                UPDATE execution_nodes
                SET status = 'failed',
                    finished_at = %s,
                    error_msg = '进程重启，脚本执行中断'
                WHERE execution_id IN ({placeholders})
                AND status IN ('running', 'pending')
            """, [now_str_2] + orphan_exec_ids)

            conn.commit()
            print(f"[StartupRecovery] 已清理 {len(orphan_exec_ids)} 个孤儿脚本执行: {orphan_exec_ids}")
        else:
            print("[StartupRecovery] 无孤儿脚本执行需清理")
    except Exception as e:
        print(f"[StartupRecovery] 脚本执行恢复异常: {e}")

    # 6. 恢复孤儿流水线运行（_execute daemon 线程随进程退出而死亡，pipeline_run 残留 running）
    try:
        cursor.execute("""
            SELECT id FROM pipeline_runs
            WHERE status IN ('running', 'pausing')
        """)
        orphan_runs = cursor.fetchall()
        if orphan_runs:
            orphan_run_ids = [row['id'] for row in orphan_runs]
            now_str_3 = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

            cursor.execute("""
                UPDATE pipeline_runs
                SET status = 'failed',
                    finished_at = %s,
                    error_msg = '进程重启，流水线执行线程中断'
                WHERE status IN ('running', 'pausing')
            """, (now_str_3,))

            run_placeholders = ','.join(['%s'] * len(orphan_run_ids))
            cursor.execute(f"""
                UPDATE pipeline_node_runs
                SET status = CASE WHEN status = 'running' THEN 'failed' ELSE 'cancelled' END,
                    finished_at = %s,
                    error_msg = COALESCE(error_msg, '进程重启，节点执行中断')
                WHERE run_id IN ({run_placeholders})
                AND status IN ('running', 'pending')
            """, [now_str_3] + orphan_run_ids)

            conn.commit()
            print(f"[StartupRecovery] 已清理 {len(orphan_run_ids)} 个孤儿流水线运行: {orphan_run_ids}")
        else:
            print("[StartupRecovery] 无孤儿流水线运行需清理")
    except Exception as e:
        print(f"[StartupRecovery] 流水线运行恢复异常: {e}")

    # 7. 释放残留的内存设备锁
    # DeviceLockManager 是内存单例，进程重启后 _locks 被清空，
    # 但如果没重启（如 gunicorn worker crash 后重新 fork），锁可能残留。
    # 此处兜底：清空所有内存锁，因为所有孤儿任务已被标记为终态。
    try:
        from services.monitoring.device_lock import get_device_lock_manager
        dlm = get_device_lock_manager()
        released = dlm.release_all()
        if released > 0:
            print(f"[StartupRecovery] 已释放 {released} 个残留设备锁")
    except Exception as e:
        print(f"[StartupRecovery] 设备锁清理异常: {e}")

    conn.close()


# 静默 paramiko transport 的 ERROR 日志,这些是 SSH 短暂连接失败的正常副产物
# (Day 4-5 D4 调查证实每分钟 ~10 条 traceback 会把 journal ring buffer 挤满,
# 让其他服务的关键日志看不到。详见 CLAUDE.md 教训 #14)
import logging as _wd_logging
_wd_logging.getLogger('paramiko.transport').setLevel(_wd_logging.CRITICAL)
_wd_logging.getLogger('paramiko').setLevel(_wd_logging.WARNING)

# 启动恢复（仅在非 reloader 子进程时执行，避免热重载重复清理）
if not os.environ.get('WERKZEUG_RUN_MAIN'):
    startup_recovery()

# Watchdog 已拆为独立 systemd unit (fio-watchdog.service),不在 gunicorn worker 内跑。
# 原因:gunicorn sync worker 内的 daemon 线程在第一次 MySQL scan 后永久卡死
# (Round 12-13 四次重启四次复现,gunicorn 外跑完全正常)。
# 独立进程: tools/watchdog_loop.py

# 节点健康检查：不再自动启动后台轮询，仅用户手动触发时检测
# 原因：自动心跳会持续 SSH 连接跳板机，影响正常任务执行
# 手动检测入口：POST /api/nodes/<id>/health_check
from services.monitoring.node_health import node_health_service
# node_health_service.start()  # 已禁用自动轮询


if __name__ == '__main__':
    print("dhq")
    app.run(host='0.0.0.0', port=5000, debug=True, use_reloader=False)
