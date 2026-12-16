# -*- coding: utf-8 -*-
"""
CloudTest 用例回填 API 路由

提供 W3 登录、分支/迭代/用例查询、创建手工任务、设置用例结果、
以及任务性能数据摘要等接口，供前端"用例回填"Tab 调用。

CI CLI 是一个 Go 编译的二进制（/app/tools/ci），通过 subprocess 调用。
所有 subprocess 调用设置 timeout=60，密码通过 stdin 传入不出现在命令行参数中。
"""
import json
import logging
import subprocess
from flask import jsonify, request
from models.database import get_db_connection

logger = logging.getLogger(__name__)

# CI CLI 路径（部署在 Docker 容器内）
CI_CLI_PATH = '/app/tools/ci'

# CloudTest 服务信息
CLOUDTEST_SERVICE_ID = '2ea664fef16d4bc98d09cf6c281c6bb4'
CLOUDTEST_GROUP_ID = 'gd9861bd843f94ae195983a58c999e500'
CLOUDTEST_SERVICE_NAME = 'FusionStorageBlock'

# subprocess 超时（秒）
CI_TIMEOUT = 60


def _run_ci(args, stdin_data=None):
    """调用 CI CLI 并返回解析后的 JSON。

    :param args: CLI 参数列表，如 ['auth', 'login', '--username', 'xxx', '--password-stdin']
    :param stdin_data: 通过 stdin 传入的数据（如密码），不会出现在命令行参数中
    :return: (success: bool, data_or_message: dict|str)
    """
    cmd = [CI_CLI_PATH] + args
    try:
        proc = subprocess.run(
            cmd,
            input=stdin_data,
            capture_output=True,
            text=True,
            timeout=CI_TIMEOUT,
        )
    except FileNotFoundError:
        return False, f'CI CLI 不存在: {CI_CLI_PATH}'
    except subprocess.TimeoutExpired:
        return False, 'CI CLI 调用超时（60s）'
    except Exception as e:
        return False, f'CI CLI 调用异常: {e}'

    stdout = (proc.stdout or '').strip()
    stderr = (proc.stderr or '').strip()

    if proc.returncode != 0:
        return False, f'CI CLI 返回码 {proc.returncode}: {stderr or stdout}'

    if not stdout:
        return False, 'CI CLI 无输出'

    try:
        data = json.loads(stdout)
    except json.JSONDecodeError as e:
        return False, f'CI CLI 输出 JSON 解析失败: {e}; stdout={stdout[:500]}'

    # CI CLI 可能返回 {"code":-3,...} 表示错误
    if isinstance(data, dict) and data.get('code', 0) < 0:
        msg = data.get('msg') or data.get('message') or str(data)
        return False, f'CI CLI 错误: {msg}'

    return True, data


# ---------- API 端点 ----------

def api_cloudtest_login():
    """POST /api/cloudtest/login

    Body: {"username": "xxx", "password": "xxx"}
    调用: echo "<password>" | ci auth login --username "<username>" --password-stdin
    """
    body = request.get_json(silent=True) or {}
    username = (body.get('username') or '').strip()
    password = body.get('password') or ''

    if not username or not password:
        return jsonify({'success': False, 'message': '用户名和密码不能为空'})

    ok, result = _run_ci(
        ['auth', 'login', '--username', username, '--password-stdin'],
        stdin_data=password + '\n',
    )

    if not ok:
        return jsonify({'success': False, 'message': result})

    return jsonify({'success': True, 'message': '登录成功', 'username': username})


def api_cloudtest_branches():
    """GET /api/cloudtest/branches

    调用: ci cloudtest branch list --service <service-id>
    """
    ok, result = _run_ci([
        'cloudtest', 'branch', 'list',
        '--service', CLOUDTEST_SERVICE_ID,
    ])

    if not ok:
        return jsonify({'success': False, 'message': result})

    # 返回格式: {"data":{"branches":[{"uri":"xxx","name":"xxx"}],"test_service_id":"xxx"}}
    branches = []
    if isinstance(result, dict):
        data = result.get('data', result)
        if isinstance(data, dict):
            branches = data.get('branches', [])

    return jsonify({'success': True, 'branches': branches})


def api_cloudtest_iterations():
    """GET /api/cloudtest/iterations?branch_uri=xxx

    调用: ci cloudtest branch iterations --branch <branch-uri>
    """
    branch_uri = request.args.get('branch_uri', '').strip()
    if not branch_uri:
        return jsonify({'success': False, 'message': 'branch_uri 不能为空'})

    ok, result = _run_ci([
        'cloudtest', 'branch', 'iterations',
        '--branch', branch_uri,
    ])

    if not ok:
        return jsonify({'success': False, 'message': result})

    iterations = []
    if isinstance(result, dict):
        data = result.get('data', result)
        if isinstance(data, dict):
            iterations = data.get('iterations', [])

    return jsonify({'success': True, 'iterations': iterations})


def api_cloudtest_testcases():
    """GET /api/cloudtest/testcases?iteration_uri=xxx&keyword=xxx

    调用: ci cloudtest testcase list --version <iteration-uri> --keyword <keyword> --page-size 200
    """
    iteration_uri = request.args.get('iteration_uri', '').strip()
    keyword = request.args.get('keyword', '').strip()

    if not iteration_uri:
        return jsonify({'success': False, 'message': 'iteration_uri 不能为空'})

    cli_args = [
        'cloudtest', 'testcase', 'list',
        '--version', iteration_uri,
        '--page-size', '200',
    ]
    if keyword:
        cli_args.extend(['--keyword', keyword])

    ok, result = _run_ci(cli_args)

    if not ok:
        return jsonify({'success': False, 'message': result})

    # 返回格式: {"total_count":N,"testcases":[{"uri":"xxx","number":"xxx","name":"xxx"}]}
    testcases = []
    if isinstance(result, dict):
        testcases = result.get('testcases', [])

    return jsonify({'success': True, 'testcases': testcases})


def api_cloudtest_create_manual_task():
    """POST /api/cloudtest/create-manual-task

    Body: {"service_id":"xxx","branch_uri":"xxx","iteration_uri":"xxx",
           "task_name":"xxx","owner":"xxx","stage":"Beta","case_uris":["uri1","uri2"]}
    """
    body = request.get_json(silent=True) or {}
    service_id = body.get('service_id') or CLOUDTEST_SERVICE_ID
    branch_uri = body.get('branch_uri', '').strip()
    iteration_uri = body.get('iteration_uri', '').strip()
    task_name = body.get('task_name', '').strip()
    owner = body.get('owner', '').strip()
    stage = body.get('stage', 'Beta').strip()
    case_uris = body.get('case_uris', [])

    if not branch_uri or not iteration_uri:
        return jsonify({'success': False, 'message': '分支和迭代不能为空'})
    if not case_uris:
        return jsonify({'success': False, 'message': '请至少选择一个测试用例'})

    case_uris_str = ','.join(case_uris)

    cli_args = [
        'cloudtest', 'task', 'create-manual',
        '--service', service_id,
        '--branch', branch_uri,
        '--iteration', iteration_uri,
        '--name', task_name,
        '--owner', owner,
        '--stage', stage,
        '--case-uris', case_uris_str,
    ]

    ok, result = _run_ci(cli_args)

    if not ok:
        return jsonify({'success': False, 'message': result})

    # create-manual 返回可能包含 task uri，也可能为 null
    task_uri = None
    if isinstance(result, dict):
        data = result.get('data', result)
        if isinstance(data, dict):
            task_uri = data.get('uri') or data.get('task_uri')
        elif isinstance(data, str):
            task_uri = data
        if not task_uri:
            task_uri = result.get('uri') or result.get('task_uri')

    if not task_uri:
        # 返回为 null 时，尝试通过 list-manual 查询最新创建的任务
        ok2, result2 = _run_ci([
            'cloudtest', 'task', 'list-manual',
            '--iteration', iteration_uri,
            '--author', owner,
            '--page', '1',
            '--page-size', '5',
        ])
        if ok2 and isinstance(result2, dict):
            tasks = result2.get('tasks', [])
            if tasks:
                # 找到名称匹配的任务
                for t in tasks:
                    if t.get('name') == task_name:
                        task_uri = t.get('uri')
                        break
                if not task_uri:
                    task_uri = tasks[0].get('uri')

    if not task_uri:
        return jsonify({'success': False, 'message': '创建手工任务成功，但未获取到 task_uri'})

    return jsonify({'success': True, 'task_uri': task_uri})


def api_cloudtest_set_results():
    """POST /api/cloudtest/set-results

    Body: {"task_uri":"xxx","case_uris":["uri1","uri2"],"result":"passed","failure_cause":"性能数据..."}
    """
    body = request.get_json(silent=True) or {}
    task_uri = body.get('task_uri', '').strip()
    case_uris = body.get('case_uris', [])
    result_status = body.get('result', 'passed').strip()
    failure_cause = body.get('failure_cause', '').strip()

    if not task_uri:
        return jsonify({'success': False, 'message': 'task_uri 不能为空'})
    if not case_uris:
        return jsonify({'success': False, 'message': '请至少选择一个测试用例'})

    case_uris_str = ','.join(case_uris)

    cli_args = [
        'cloudtest', 'task', 'set-manual-result',
        '--task-uri', task_uri,
        '--case-uri', case_uris_str,
        '--result', result_status,
        '--failure-cause', failure_cause,
    ]

    ok, result = _run_ci(cli_args)

    if not ok:
        return jsonify({'success': False, 'message': result})

    return jsonify({'success': True})


def api_task_perf_summary(task_id):
    """GET /api/tasks/<int:task_id>/perf-summary

    从数据库查询任务的性能数据（IOPS/BW/lat_avg/P99等），按 IO 模型聚合，
    生成备注文本供 CloudTest 用例回填使用。
    """
    try:
        conn = get_db_connection()
        cursor = conn.cursor()

        # 查询任务基本信息
        cursor.execute(
            'SELECT id, name, status, started_at, finished_at FROM tasks WHERE id = ?',
            (task_id,),
        )
        task = cursor.fetchone()

        if not task:
            conn.close()
            return jsonify({'success': False, 'message': f'任务 {task_id} 不存在'})

        # 查询 task_nodes 性能数据
        cursor.execute("""
            SELECT tn.fio_bs, tn.fio_rw, tn.fio_iodepth, tn.numjobs,
                   tn.iops, tn.bw, tn.lat_avg, tn.lat_99, tn.lat_999, tn.lat_9999,
                   tn.lat_max, tn.runtime, tn.status
            FROM task_nodes tn
            WHERE tn.task_id = ? AND tn.fio_bs != ''
            ORDER BY tn.exec_order
        """, (task_id,))
        rows = cursor.fetchall()
        conn.close()

        if not rows:
            return jsonify({'success': False, 'message': '任务无性能数据'})

        # 按 IO 模型聚合（bs_rw_iodepth）
        io_models = {}
        for r in rows:
            bs = r['fio_bs'] or ''
            rw = r['fio_rw'] or ''
            iodepth = r['fio_iodepth'] or 0
            numjobs = r['numjobs'] or 1
            model_key = f'{bs}_{rw}_{iodepth}D'

            if model_key not in io_models:
                io_models[model_key] = {
                    'bs': bs,
                    'rw': rw,
                    'iodepth': iodepth,
                    'numjobs': numjobs,
                    'iops_list': [],
                    'bw_list': [],
                    'lat_avg_list': [],
                    'lat_99_list': [],
                    'lat_999_list': [],
                    'lat_9999_list': [],
                    'lat_max_list': [],
                    'runtime': r['runtime'] or 0,
                    'node_count': 0,
                }

            model = io_models[model_key]
            model['node_count'] += 1
            if r['runtime'] and r['runtime'] > model['runtime']:
                model['runtime'] = r['runtime']

            for field, lst in [
                ('iops', model['iops_list']),
                ('bw', model['bw_list']),
                ('lat_avg', model['lat_avg_list']),
                ('lat_99', model['lat_99_list']),
                ('lat_999', model['lat_999_list']),
                ('lat_9999', model['lat_9999_list']),
                ('lat_max', model['lat_max_list']),
            ]:
                val = r[field]
                if val is not None:
                    lst.append(val)

        # 生成备注文本
        lines = [f'FIO性能测试结果 - 任务#{task_id}']
        lines.append(f'任务名称: {task["name"]}')
        lines.append(f'任务状态: {task["status"]}')
        lines.append('')

        for model_key, model in io_models.items():
            lines.append(f'IO模型: {model_key}')

            def _avg(lst):
                return sum(lst) / len(lst) if lst else 0

            def _fmt(val, decimals=2):
                if val == 0:
                    return 'N/A'
                if val >= 1000:
                    return f'{val:,.0f}'
                return f'{val:.{decimals}f}'

            iops_avg = _avg(model['iops_list'])
            bw_avg = _avg(model['bw_list'])
            lat_avg = _avg(model['lat_avg_list'])
            p99 = _avg(model['lat_99_list'])
            p999 = _avg(model['lat_999_list'])
            p9999 = _avg(model['lat_9999_list'])
            lat_max = max(model['lat_max_list']) if model['lat_max_list'] else 0

            lines.append(
                f'IOPS: {_fmt(iops_avg)} | BW: {_fmt(bw_avg)} MiB/s'
            )
            lines.append(
                f'Lat_Avg: {_fmt(lat_avg, 1)} us | '
                f'P99: {_fmt(p99)} us | '
                f'P99.9: {_fmt(p999)} us | '
                f'P99.99: {_fmt(p9999)} us | '
                f'Max: {_fmt(lat_max)} us'
            )
            lines.append(
                f'测试时长: {model["runtime"]}s | 节点数: {model["node_count"]}'
            )
            lines.append('')

        summary = '\n'.join(lines).strip()

        return jsonify({
            'success': True,
            'summary': summary,
            'io_models': list(io_models.keys()),
        })
    except Exception as e:
        logger.exception('生成性能数据摘要失败')
        return jsonify({'success': False, 'message': str(e)})
