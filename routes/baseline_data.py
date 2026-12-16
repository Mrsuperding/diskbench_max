# -*- coding: utf-8 -*-
"""
性能基线数据 API 路由

提供基线分类、版本、环境、性能数据的查询接口。
"""
import json
import os



from flask import jsonify, request
from models.database import get_db_connection
from tools.import_baseline_data import classify_perf_level
from services.baseline_entry_service import BaselineEntryService


def _ensure_baseline_columns():
    """确保 baseline_perf_data 表有新列，并回填 perf_level（兼容 MySQL/SQLite）"""
    conn = get_db_connection()
    try:
        # 获取现有列名（兼容 MySQL 和 SQLite）
        try:
            # MySQL: SHOW COLUMNS
            cursor = conn.cursor()
            cursor.execute('SHOW COLUMNS FROM baseline_perf_data')
            existing = {r['Field'] if isinstance(r, dict) else r[0] for r in cursor.fetchall()}
        except Exception:
            # SQLite: PRAGMA table_info
            existing = {r[1] for r in conn.execute('PRAGMA table_info(baseline_perf_data)')}

        new_cols = {
            'perf_level': 'TEXT',
            'read_iops': 'REAL',
            'read_bw_mbs': 'REAL',
            'write_iops': 'REAL',
            'write_bw_mbs': 'REAL',
            'lat_p9999_ms': 'REAL',
            'source': 'VARCHAR(50) DEFAULT \'xlsx_import\'',
        }
        for col, typ in new_cols.items():
            if col not in existing:
                try:
                    conn.execute(f'ALTER TABLE baseline_perf_data ADD COLUMN {col} {typ}')
                except Exception:
                    pass  # 列可能已被其他进程添加
        conn.commit()

        # 回填 perf_level（批量，每 500 行 commit 一次）
        rows = conn.execute(
            'SELECT id, sheet_name, test_case FROM baseline_perf_data WHERE perf_level IS NULL'
        ).fetchall()
        if rows:
            batch = []
            for r in rows:
                level = classify_perf_level(r['sheet_name'], r['test_case'])
                batch.append((level, r['id']))
                if len(batch) >= 500:
                    conn.executemany(
                        'UPDATE baseline_perf_data SET perf_level = ? WHERE id = ?',
                        batch
                    )
                    conn.commit()
                    batch = []
            if batch:
                conn.executemany(
                    'UPDATE baseline_perf_data SET perf_level = ? WHERE id = ?',
                    batch
                )
                conn.commit()
    finally:
        conn.close()


def api_baseline_categories():
    """GET /api/baseline-data/categories — 获取所有分类"""
    conn = get_db_connection()
    try:
        rows = conn.execute('''
            SELECT c.id, c.name, c.display_name, c.created_at,
                   COUNT(DISTINCT v.id) as version_count,
                   COUNT(DISTINCT e.id) as env_count,
                   COUNT(p.id) as data_count
            FROM baseline_categories c
            LEFT JOIN baseline_versions v ON v.category_id = c.id
            LEFT JOIN baseline_environments e ON e.version_id = v.id
            LEFT JOIN baseline_perf_data p ON p.env_id = e.id
            GROUP BY c.id
            ORDER BY c.name
        ''').fetchall()
        return jsonify({
            'success': True,
            'categories': [dict(r) for r in rows]
        })
    finally:
        conn.close()


def api_baseline_versions():
    """GET /api/baseline-data/versions?category_id=X — 获取某分类下所有版本"""
    category_id = request.args.get('category_id', type=int)
    if not category_id:
        return jsonify({'success': False, 'error': '缺少 category_id 参数'}), 400

    conn = get_db_connection()
    try:
        rows = conn.execute('''
            SELECT v.id, v.version, v.created_at,
                   COUNT(DISTINCT e.id) as env_count,
                   COUNT(p.id) as data_count
            FROM baseline_versions v
            LEFT JOIN baseline_environments e ON e.version_id = v.id
            LEFT JOIN baseline_perf_data p ON p.env_id = e.id
            WHERE v.category_id = ?
            GROUP BY v.id
            ORDER BY v.version DESC
        ''', (category_id,)).fetchall()
        return jsonify({
            'success': True,
            'versions': [dict(r) for r in rows]
        })
    finally:
        conn.close()


def api_baseline_environments():
    """GET /api/baseline-data/environments?version_id=X — 获取某版本下所有环境"""
    version_id = request.args.get('version_id', type=int)
    if not version_id:
        return jsonify({'success': False, 'error': '缺少 version_id 参数'}), 400

    conn = get_db_connection()
    try:
        rows = conn.execute('''
            SELECT e.id, e.env_name, e.source_file, e.created_at,
                   COUNT(p.id) as data_count
            FROM baseline_environments e
            LEFT JOIN baseline_perf_data p ON p.env_id = e.id
            WHERE e.version_id = ?
            GROUP BY e.id
            ORDER BY e.env_name
        ''', (version_id,)).fetchall()
        return jsonify({
            'success': True,
            'environments': [dict(r) for r in rows]
        })
    finally:
        conn.close()


def api_baseline_perf():
    """GET /api/baseline-data/perf?env_id=X&perf_level=单卷&search=4k — 获取性能数据"""
    # 确保 DB 列存在
    _ensure_baseline_columns()

    env_id = request.args.get('env_id', type=int)
    perf_level = request.args.get('perf_level', '').strip()
    search = request.args.get('search', '').strip()
    page = request.args.get('page', 1, type=int)
    page_size = request.args.get('page_size', 100, type=int)

    if not env_id:
        return jsonify({'success': False, 'error': '缺少 env_id 参数'}), 400

    conn = get_db_connection()
    try:
        # 获取可用的 perf_level 列表
        perf_levels_rows = conn.execute('''
            SELECT DISTINCT perf_level FROM baseline_perf_data
            WHERE env_id = ? AND perf_level IS NOT NULL
            ORDER BY perf_level
        ''', (env_id,)).fetchall()
        perf_levels = [r['perf_level'] for r in perf_levels_rows]
        # 确保三个层级都在列表中
        for lv in ['单卷', '单节点', '存储池']:
            if lv not in perf_levels:
                perf_levels.append(lv)

        # 构建查询
        conditions = ['env_id = ?']
        params = [env_id]
        if perf_level:
            conditions.append('perf_level = ?')
            params.append(perf_level)
        if search:
            conditions.append('test_case LIKE ?')
            params.append(f'%{search}%')

        where_clause = ' AND '.join(conditions)

        # 总数
        total_row = conn.execute(
            f'SELECT COUNT(*) as cnt FROM baseline_perf_data WHERE {where_clause}',
            params
        ).fetchone()
        total = total_row['cnt'] if isinstance(total_row, dict) else total_row[0]

        # 分页数据
        offset = (page - 1) * page_size
        rows = conn.execute(f'''
            SELECT id, env_id, sheet_name, test_case,
                   iops, bw_mbs, lat_ms, lat_99_ms,
                   lat_max_ms, extra_data,
                   read_iops, read_bw_mbs, write_iops, write_bw_mbs,
                   lat_p9999_ms, perf_level
            FROM baseline_perf_data
            WHERE {where_clause}
            ORDER BY id
            LIMIT ? OFFSET ?
        ''', params + [page_size, offset]).fetchall()

        data = []
        for r in rows:
            d = dict(r)
            # 解析 extra_data JSON
            if d.get('extra_data'):
                try:
                    d['extra_data'] = json.loads(d['extra_data'])
                except Exception:
                    pass
            data.append(d)

        return jsonify({
            'success': True,
            'data': data,
            'perf_levels': perf_levels,
            'total': total,
            'page': page,
            'page_size': page_size
        })
    finally:
        conn.close()


def api_baseline_env_info():
    """GET /api/baseline-data/env-info?env_id=X — 获取环境信息"""
    env_id = request.args.get('env_id', type=int)
    if not env_id:
        return jsonify({'success': False, 'error': '缺少 env_id 参数'}), 400

    conn = get_db_connection()
    try:
        row = conn.execute('''
            SELECT e.id, e.env_name, e.source_file, e.env_info, e.created_at,
                   v.version, c.name as category_name, c.display_name as category_display
            FROM baseline_environments e
            JOIN baseline_versions v ON v.id = e.version_id
            JOIN baseline_categories c ON c.id = v.category_id
            WHERE e.id = ?
        ''', (env_id,)).fetchone()

        if not row:
            return jsonify({'success': False, 'error': '环境不存在'}), 404

        result = dict(row)
        if result.get('env_info'):
            try:
                result['env_info'] = json.loads(result['env_info'])
            except Exception:
                pass

        return jsonify({
            'success': True,
            'environment': result
        })
    finally:
        conn.close()


def api_baseline_search():
    """GET /api/baseline-data/search?category=EC&version=26.3.0&keyword=4k — 综合搜索"""
    category = request.args.get('category', '').strip()
    version = request.args.get('version', '').strip()
    keyword = request.args.get('keyword', '').strip()
    page = request.args.get('page', 1, type=int)
    page_size = request.args.get('page_size', 100, type=int)

    conn = get_db_connection()
    try:
        conditions = []
        params = []

        if category:
            conditions.append('c.name = ?')
            params.append(category)
        if version:
            conditions.append('v.version = ?')
            params.append(version)
        if keyword:
            conditions.append('p.test_case LIKE ?')
            params.append(f'%{keyword}%')

        where_clause = ' AND '.join(conditions) if conditions else '1=1'

        # 总数
        total_row = conn.execute(f'''
            SELECT COUNT(*) as cnt FROM baseline_perf_data p
            JOIN baseline_environments e ON e.id = p.env_id
            JOIN baseline_versions v ON v.id = e.version_id
            JOIN baseline_categories c ON c.id = v.category_id
            WHERE {where_clause}
        ''', params).fetchone()
        total = total_row['cnt'] if isinstance(total_row, dict) else total_row[0]

        # 分页数据
        offset = (page - 1) * page_size
        rows = conn.execute(f'''
            SELECT p.id, p.sheet_name, p.test_case,
                   p.iops, p.bw_mbs, p.lat_ms, p.lat_99_ms,
                   p.lat_max_ms,
                   p.read_iops, p.read_bw_mbs, p.write_iops, p.write_bw_mbs,
                   p.lat_p9999_ms, p.perf_level,
                   e.id as env_id, e.env_name, e.source_file,
                   v.version, c.name as category_name, c.display_name as category_display
            FROM baseline_perf_data p
            JOIN baseline_environments e ON e.id = p.env_id
            JOIN baseline_versions v ON v.id = e.version_id
            JOIN baseline_categories c ON c.id = v.category_id
            WHERE {where_clause}
            ORDER BY c.name, v.version DESC, e.env_name, p.id
            LIMIT ? OFFSET ?
        ''', params + [page_size, offset]).fetchall()

        return jsonify({
            'success': True,
            'data': [dict(r) for r in rows],
            'total': total,
            'page': page,
            'page_size': page_size
        })
    finally:
        conn.close()


def api_baseline_update_env_info():
    """PUT /api/baseline-data/env-info — 更新环境信息"""
    data = request.get_json(force=True)
    env_id = data.get('env_id')
    env_info = data.get('env_info')

    if not env_id:
        return jsonify({'success': False, 'error': '缺少 env_id 参数'}), 400
    if env_info is None:
        return jsonify({'success': False, 'error': '缺少 env_info 参数'}), 400

    conn = get_db_connection()
    try:
        row = conn.execute('SELECT id FROM baseline_environments WHERE id = %s', (env_id,)).fetchone()
        if not row:
            return jsonify({'success': False, 'error': '环境不存在'}), 404

        env_info_str = json.dumps(env_info, ensure_ascii=False)
        conn.execute('UPDATE baseline_environments SET env_info = %s WHERE id = %s', (env_info_str, env_id))
        conn.commit()
        return jsonify({'success': True})
    finally:
        conn.close()


def api_baseline_update_perf():
    """PUT /api/baseline-data/perf — 更新性能数据（只更新传入的字段）"""
    data = request.get_json(force=True)
    row_id = data.get('id')

    if not row_id:
        return jsonify({'success': False, 'error': '缺少 id 参数'}), 400

    allowed_fields = [
        'test_case', 'iops', 'bw_mbs', 'lat_ms', 'lat_90_ms', 'lat_99_ms',
        'lat_max_ms', 'iodepth', 'stability', 'jitter_rate', 'lat_stddev_ms',
        'read_iops', 'read_bw_mbs', 'write_iops', 'write_bw_mbs', 'lat_p9999_ms',
    ]

    updates = []
    params = []
    for field in allowed_fields:
        if field in data:
            updates.append(f'{field} = ?')
            params.append(data[field])

    if not updates:
        return jsonify({'success': False, 'error': '没有需要更新的字段'}), 400

    params.append(row_id)
    sql = f"UPDATE baseline_perf_data SET {', '.join(updates)} WHERE id = ?"

    conn = get_db_connection()
    try:
        row = conn.execute('SELECT id FROM baseline_perf_data WHERE id = %s', (row_id,)).fetchone()
        if not row:
            return jsonify({'success': False, 'error': '性能数据不存在'}), 404

        conn.execute(sql, params)
        conn.commit()
        return jsonify({'success': True})
    finally:
        conn.close()


def api_baseline_import():
    """POST /api/baseline-data/import — 上传 xlsx 文件导入基线数据"""
    # 1. 获取表单数据
    file = request.files.get('file')
    if not file:
        return jsonify({'success': False, 'error': '请上传 xlsx 文件'}), 400

    category_input = request.form.get('category', '').strip()
    version_input = request.form.get('version', '').strip()
    env_input = request.form.get('env_name', '').strip()

    if not category_input:
        return jsonify({'success': False, 'error': '请选择或输入分类'}), 400
    if not version_input:
        return jsonify({'success': False, 'error': '请选择或输入版本'}), 400

    # 2. 用 openpyxl 解析上传的 xlsx
    try:
        from openpyxl import load_workbook as _load_workbook
        wb = _load_workbook(file.stream, read_only=True, data_only=True)
    except Exception as e:
        return jsonify({'success': False, 'error': f'解析 xlsx 文件失败: {e}'}), 400

    # 3. 导入解析函数
    from tools.import_baseline_data import (
        parse_perf_sheet, parse_env_sheet, is_env_sheet, is_perf_data_sheet,
        _augment_env_from_cfg, _empty_env_info, merge_env_info,
    )

    # 4. 确保分类 / 版本 / 环境存在
    conn = get_db_connection()
    try:
        # 分类
        cat_row = conn.execute(
            'SELECT id FROM baseline_categories WHERE name = ?', (category_input,)
        ).fetchone()
        if cat_row:
            category_id = cat_row['id']
        else:
            cursor = conn.execute(
                'INSERT INTO baseline_categories (name, display_name) VALUES (?, ?)',
                (category_input, category_input)
            )
            category_id = cursor.lastrowid

        # 版本
        ver_row = conn.execute(
            'SELECT id FROM baseline_versions WHERE category_id = ? AND version = ?',
            (category_id, version_input)
        ).fetchone()
        if ver_row:
            version_id = ver_row['id']
        else:
            cursor = conn.execute(
                'INSERT INTO baseline_versions (category_id, version) VALUES (?, ?)',
                (category_id, version_input)
            )
            version_id = cursor.lastrowid

        # 环境
        env_name = env_input or file.filename or 'unknown'
        env_row = conn.execute(
            'SELECT id FROM baseline_environments WHERE version_id = ? AND env_name = ?',
            (version_id, env_name)
        ).fetchone()

        # 5. 解析 xlsx 各 sheet
        env_info_json = None
        perf_data_list = []

        for sn in wb.sheetnames:
            from tools.import_baseline_data import SKIP_SHEET_NAMES
            if sn in SKIP_SHEET_NAMES:
                continue
            if 'DISPIMG' in sn:
                continue

            ws = wb[sn]
            preview_rows = list(ws.iter_rows(max_row=5, values_only=True))
            if not preview_rows:
                continue

            first_row = preview_rows[0]
            if all(v is None or 'DISPIMG' in str(v) for v in first_row):
                continue

            # 环境信息 sheet
            if is_env_sheet(sn, first_row):
                env_info_json = parse_env_sheet(ws)
                continue

            # 找表头行
            headers = None
            for row in preview_rows:
                row_str = ' '.join(str(v) for v in row if v is not None).lower()
                if any(kw in row_str for kw in ['测试用例', 'modelname']):
                    headers = row
                    break

            if headers is None:
                continue
            if not is_perf_data_sheet(headers):
                continue

            rows = parse_perf_sheet(ws, sn)
            perf_data_list.extend(rows)

        wb.close()

        # 6. 处理 env_info
        if env_info_json:
            try:
                env_dict = json.loads(env_info_json)
            except Exception:
                env_dict = _empty_env_info()
        else:
            env_dict = _empty_env_info()

        env_info_str = json.dumps(env_dict, ensure_ascii=False)

        # 7. 创建或更新环境
        if env_row:
            env_id = env_row['id']
            if env_info_str:
                conn.execute(
                    'UPDATE baseline_environments SET env_info = ? WHERE id = ?',
                    (env_info_str, env_id)
                )
        else:
            cursor = conn.execute(
                'INSERT INTO baseline_environments (version_id, env_name, source_file, env_info) VALUES (?, ?, ?, ?)',
                (version_id, env_name, file.filename, env_info_str)
            )
            env_id = cursor.lastrowid

        conn.commit()

        # 8. 删除旧性能数据，重新导入
        conn.execute('DELETE FROM baseline_perf_data WHERE env_id = %s', (env_id,))

        inserted = 0
        for row in perf_data_list:
            conn.execute('''
                INSERT INTO baseline_perf_data
                    (env_id, sheet_name, test_case, iops, bw_mbs, lat_ms,
                     lat_90_ms, lat_99_ms, lat_max_ms, iodepth, stability,
                     jitter_rate, lat_stddev_ms, extra_data,
                     perf_level, read_iops, read_bw_mbs, write_iops,
                     write_bw_mbs, lat_p9999_ms)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (
                env_id,
                row.get('sheet_name'),
                row['test_case'],
                row.get('iops'),
                row.get('bw_mbs'),
                row.get('lat_ms'),
                row.get('lat_90_ms'),
                row.get('lat_99_ms'),
                row.get('lat_max_ms'),
                row.get('iodepth'),
                row.get('stability'),
                row.get('jitter_rate'),
                row.get('lat_stddev_ms'),
                row.get('extra_data'),
                row.get('perf_level', '单卷'),
                row.get('read_iops'),
                row.get('read_bw_mbs'),
                row.get('write_iops'),
                row.get('write_bw_mbs'),
                row.get('lat_p9999_ms'),
            ))
            inserted += 1

        conn.commit()

        return jsonify({
            'success': True,
            'imported': inserted,
            'env_id': env_id,
            'env_name': env_name,
            'has_env_info': env_info_json is not None,
        })

    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        return jsonify({'success': False, 'error': str(e)}), 500
    finally:
        conn.close()


def api_baseline_check_existing():
    """POST /api/baseline-data/check-existing — 检查已存在基线条目"""
    data = request.get_json(force=True, silent=True) or {}
    category = data.get('category', '').strip() if data.get('category') else ''
    version = data.get('version', '').strip() if data.get('version') else ''
    env_name = data.get('env_name', '').strip() if data.get('env_name') else ''
    test_cases = data.get('test_cases', [])

    if not category:
        return jsonify({'success': False, 'error': '缺少 category 参数'}), 400
    if not version:
        return jsonify({'success': False, 'error': '缺少 version 参数'}), 400
    if not env_name:
        return jsonify({'success': False, 'error': '缺少 env_name 参数'}), 400
    if not test_cases or not isinstance(test_cases, list):
        return jsonify({'success': False, 'error': '缺少 test_cases 参数'}), 400

    try:
        result = BaselineEntryService.check_existing(
            category, version, env_name, test_cases
        )
        return jsonify({
            'success': True,
            'existing_count': result['existing_count'],
            'existing_items': result['existing_items'],
            'new_count': result['new_count'],
        })
    except ValueError as e:
        return jsonify({'success': False, 'error': str(e)}), 400
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


def api_baseline_enter_from_task():
    """POST /api/baseline-data/enter-from-task — 从性能详情录入基线"""
    data = request.get_json(force=True, silent=True) or {}
    task_id = data.get('task_id')
    category = data.get('category', '').strip() if data.get('category') else ''
    version = data.get('version', '').strip() if data.get('version') else ''
    env_name = data.get('env_name', '').strip() if data.get('env_name') else ''
    entries = data.get('entries', [])
    operator = data.get('operator', '').strip() if data.get('operator') else ''

    if not task_id:
        return jsonify({'success': False, 'error': '缺少 task_id 参数'}), 400
    if not category:
        return jsonify({'success': False, 'error': '请填写分类'}), 400
    if not version:
        return jsonify({'success': False, 'error': '请填写版本'}), 400
    if not env_name:
        return jsonify({'success': False, 'error': '请填写环境名称'}), 400
    if not entries or not isinstance(entries, list):
        return jsonify({'success': False, 'error': '无可用性能数据'}), 400
    if not operator:
        return jsonify({'success': False, 'error': '缺少操作人信息'}), 400

    for i, entry in enumerate(entries):
        tc = entry.get('test_case', '')
        if not tc or not str(tc).strip():
            return jsonify({
                'success': False,
                'error': f'第{i+1}条数据的测试用例标识不能为空'
            }), 400
        iops_val = entry.get('iops')
        if iops_val is None:
            return jsonify({
                'success': False,
                'error': f'第{i+1}条数据的 IOPS 为必填指标'
            }), 400
        try:
            if float(iops_val) < 0:
                return jsonify({
                    'success': False,
                    'error': f'第{i+1}条数据的 IOPS 应大于等于 0'
                }), 400
        except (TypeError, ValueError):
            return jsonify({
                'success': False,
                'error': f'第{i+1}条数据的 IOPS 必须为数值'
            }), 400

    try:
        result = BaselineEntryService.enter_from_task(
            task_id, category, version, env_name, entries, operator
        )
        return jsonify({'success': True, 'result': result})
    except ValueError as e:
        return jsonify({'success': False, 'error': str(e)}), 400
    except Exception as e:
        return jsonify({
            'success': False,
            'error': f'录入失败: {e}',
            'detail': str(e),
        }), 500


def api_baseline_extract_entries():
    """GET /api/baseline-data/extract-entries?task_id=X&granularity=subtask_detail
    从任务性能数据中提取录入条目（供前端预填参考）。
    """
    task_id = request.args.get('task_id', type=int)
    granularity = request.args.get('granularity', 'task_summary')
    if not task_id:
        return jsonify({'success': False, 'error': '缺少 task_id 参数'}), 400
    try:
        entries = BaselineEntryService.extract_entries_from_task(task_id, granularity)
        return jsonify({'success': True, 'entries': entries})
    except ValueError as e:
        return jsonify({'success': False, 'error': str(e)}), 400
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


def _collect_hardware_from_node(node):
    """采集单个节点的硬件信息，返回 dict 或 None"""
    from services.ssh.utils import build_ssh_from_node
    ssh_conn = None
    try:
        ssh_conn = build_ssh_from_node(node)
        if not ssh_conn.test_connection():
            return None
        info = {}

        rc, out = ssh_conn.run_command("lscpu | grep 'Model name' | awk -F': ' '{print $2}'", timeout=15)
        if rc == 0 and out.strip():
            info['cpu'] = out.strip()

        rc, out = ssh_conn.run_command("lscpu | grep 'CPU(s)' | grep -v NUMA | awk -F': ' '{print $2}'", timeout=15)
        if rc == 0 and out.strip():
            info['cpu_cores'] = out.strip()

        rc, out = ssh_conn.run_command('uname -r', timeout=10)
        if rc == 0:
            info['kernel'] = out.strip()

        rc, out = ssh_conn.run_command("ip -o link show | grep -v lo | head -1 | awk '{print $2}' | tr -d ':'", timeout=10)
        nic_name = out.strip() if rc == 0 else ''

        if nic_name:
            rc, out = ssh_conn.run_command("ethtool -i %s 2>/dev/null | grep driver | awk '{print $2}'" % nic_name, timeout=10)
            if rc == 0 and out.strip():
                info['nic_driver'] = out.strip()

            rc, out = ssh_conn.run_command("ethtool %s 2>/dev/null | grep Speed | awk '{print $2}'" % nic_name, timeout=10)
            if rc == 0 and out.strip():
                info['nic_speed'] = out.strip()

            rc, out = ssh_conn.run_command("ethtool -i %s 2>/dev/null | grep bus-info | awk '{print $2}'" % nic_name, timeout=10)
            bus_info = out.strip() if rc == 0 else ''
            if bus_info:
                rc, out = ssh_conn.run_command("lspci -s %s 2>/dev/null" % bus_info, timeout=10)
                if rc == 0 and out.strip():
                    parts = out.strip().split(':', 2)
                    info['nic_model'] = parts[2].strip() if len(parts) >= 3 else out.strip()

            rc, out = ssh_conn.run_command("cat /sys/class/net/%s/type 2>/dev/null" % nic_name, timeout=10)
            if rc == 0 and out.strip():
                type_map = {'1': 'Ethernet', '32': 'Infiniband'}
                info['nic_type'] = type_map.get(out.strip(), out.strip())

        return info
    except Exception:
        return None
    finally:
        if ssh_conn:
            try:
                ssh_conn.close()
            except Exception:
                pass


def api_baseline_collect_hardware_info():
    """POST/GET /api/baseline-data/collect-hardware-info
    新方式: ips (数组) + section — 批量采集，多节点用 | 拼接。
    兼容旧方式: node_id, host, env_id, task_id。
    """
    data = request.get_json(silent=True) or {}

    from flask import current_app
    current_app.logger.info(f'collect-hardware-info: data={data}, args={dict(request.args)}')

    from models.node import NodeModel

    HW_FIELDS = ['cpu', 'cpu_cores', 'kernel', 'nic_driver',
                 'nic_speed', 'nic_model', 'nic_type']

    # 新方式：ips 数组批量采集
    ips = data.get('ips')
    if ips is not None and not isinstance(ips, list):
        return jsonify({'success': False, 'error': 'ips must be a list'}), 400
    if ips is not None and not ips:
        return jsonify({'success': False, 'error': 'ips cannot be empty'}), 400

    if ips:
        node_results = []
        for ip in ips:
            ip_str = (ip or '').strip()
            if not ip_str:
                node_results.append({f: 'N/A' for f in HW_FIELDS})
                continue
            node_row = NodeModel.get_by_host(ip_str)
            if not node_row:
                node_results.append({f: 'N/A' for f in HW_FIELDS})
                continue
            node = NodeModel.get_by_id(node_row['id'])
            if not node:
                node_results.append({f: 'N/A' for f in HW_FIELDS})
                continue
            try:
                info = _collect_hardware_from_node(node)
            except Exception:
                info = None
            if info:
                for f in HW_FIELDS:
                    if f not in info:
                        info[f] = 'N/A'
                node_results.append(info)
            else:
                node_results.append({f: 'N/A' for f in HW_FIELDS})

        merged = {}
        for f in HW_FIELDS:
            merged[f] = '|'.join(nr.get(f, 'N/A') for nr in node_results)

        return jsonify({
            'success': True,
            'info': merged,
            'node_count': len(ips)
        })

    # 旧方式兼容：node_id, host, env_id, task_id
    node_id = data.get('node_id') or request.args.get('node_id')
    host = data.get('host') or request.args.get('host')
    env_id = data.get('env_id') or request.args.get('env_id')
    task_id = data.get('task_id') or request.args.get('task_id')

    if not node_id and not host and not env_id and not task_id:
        referer = request.headers.get('Referer', '')
        import re
        m = re.search(r'/tasks/(\d+)', referer)
        if m:
            task_id = int(m.group(1))

    if not node_id and not host and not env_id and not task_id:
        return jsonify({'success': False, 'error': 'missing ips, node_id, host, env_id or task_id', 'received': {'data': data, 'args': dict(request.args)}}), 400

    node = None
    if node_id:
        node = NodeModel.get_by_id(node_id)
    elif host:
        node_row = NodeModel.get_by_host(host)
        if node_row:
            node = NodeModel.get_by_id(node_row['id'])
    elif env_id:
        import pymysql, json
        conn = pymysql.connect(host='host.docker.internal', user='root', password='123456', database='fio_perf')
        cur = conn.cursor(pymysql.cursors.DictCursor)
        cur.execute('SELECT env_info FROM baseline_environments WHERE id=%s', (env_id,))
        row = cur.fetchone()
        conn.close()
        if row and row['env_info']:
            env_info = json.loads(row['env_info'])
            ip = None
            for biz in ['compute_business', 'storage_business']:
                if biz in env_info and 'ip_list' in env_info[biz]:
                    env_ips = env_info[biz]['ip_list']
                    if env_ips and len(env_ips) > 0:
                        ip = env_ips[0]
                        break
            if ip:
                node_row = NodeModel.get_by_host(ip)
                if node_row:
                    node = NodeModel.get_by_id(node_row['id'])
    elif task_id:
        import pymysql
        conn = pymysql.connect(host='host.docker.internal', user='root', password='123456', database='fio_perf')
        cur = conn.cursor(pymysql.cursors.DictCursor)
        cur.execute('SELECT DISTINCT n.id FROM task_nodes tn JOIN nodes n ON tn.node_id=n.id WHERE tn.task_id=%s AND tn.status=%s LIMIT 1', (task_id, 'completed'))
        row = cur.fetchone()
        conn.close()
        if row:
            node_id = row['id']

    if not node_id:
        return jsonify({'success': False, 'error': 'node not found'}), 404

    node = NodeModel.get_by_id(node_id)

    if not node:
        return jsonify({'success': False, 'error': 'node not found'}), 404

    try:
        info = _collect_hardware_from_node(node)
        if info:
            return jsonify({'success': True, 'info': info})
        return jsonify({'success': False, 'error': 'SSH connection failed'}), 500
    except Exception as e:
        return jsonify({'success': False, 'error': 'collect failed: ' + str(e)[:200]}), 500


# ===========================================================================
# DT 参数修改配置 API（任务级）
# ===========================================================================

def api_task_dt_param_config_get(task_id):
    """GET /api/tasks/<task_id>/dt-param-config — 获取任务的 DT 参数修改配置"""
    conn = get_db_connection()
    try:
        row = conn.execute(
            'SELECT dt_param_config FROM tasks WHERE id = %s', (task_id,)
        ).fetchone()
        if not row:
            return jsonify({'success': False, 'error': '任务不存在'}), 404
        raw = row['dt_param_config'] if isinstance(row, dict) else row[0]
        if not raw:
            return jsonify({'success': True, 'config': {
                'enabled': False, 'script_id': 286, 'mode': '2', 'poolid': '0',
                'node_ids': [], 'timeout': 300, 'env_type_id': None, 'env_type_name': '',
                'selected_params': []
            }})
        config = json.loads(raw) if isinstance(raw, str) else raw
        return jsonify({'success': True, 'config': config})
    finally:
        conn.close()


def api_task_dt_param_config_save(task_id):
    """POST /api/tasks/<task_id>/dt-param-config — 保存任务的 DT 参数修改配置

    请求体:
      {
        "enabled": true,
        "script_id": 286,
        "mode": "2",
        "poolid": "0",
        "node_ids": [1, 2],
        "timeout": 300,
        "env_type_id": 5,
        "env_type_name": "osd_ssd_config",
        "selected_params": [{"param_name": "p1", "param_value": "v1"}, ...]
      }
    """
    data = request.get_json(silent=True) or {}
    enabled = bool(data.get('enabled', False))
    script_id = data.get('script_id', 286)
    mode = data.get('mode', '2')
    poolid = data.get('poolid', '0')
    node_ids = data.get('node_ids', [])
    timeout = data.get('timeout', 300)
    env_type_id = data.get('env_type_id')
    env_type_name = data.get('env_type_name', '')
    selected_params = data.get('selected_params', [])

    if not isinstance(node_ids, list):
        return jsonify({'success': False, 'error': 'node_ids 必须是数组'}), 400
    if not isinstance(selected_params, list):
        return jsonify({'success': False, 'error': 'selected_params 必须是数组'}), 400
    if enabled and not script_id:
        return jsonify({'success': False, 'error': '启用时必须选择脚本'}), 400

    config = {
        'enabled': enabled,
        'script_id': script_id,
        'mode': str(mode),
        'poolid': str(poolid),
        'node_ids': node_ids,
        'timeout': int(timeout) if timeout else 300,
        'env_type_id': env_type_id,
        'env_type_name': env_type_name,
        'selected_params': selected_params,
    }
    config_str = json.dumps(config, ensure_ascii=False)

    conn = get_db_connection()
    try:
        mock_result = conn.execute('SELECT id FROM tasks WHERE id = %s', (task_id,)).fetchone()
        if not mock_result:
            return jsonify({'success': False, 'error': '任务不存在'}), 404
        conn.execute(
            'UPDATE tasks SET dt_param_config = %s WHERE id = %s',
            (config_str, task_id)
        )
        conn.commit()
        return jsonify({'success': True, 'config': config})
    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        return jsonify({'success': False, 'error': str(e)}), 500
    finally:
        conn.close()


# ===========================================================================
# Bin 替换配置 API（任务级）
# ===========================================================================

def api_task_bin_config_get(task_id):
    """GET /api/tasks/<task_id>/bin-config — 获取任务的 bin 替换配置"""
    conn = get_db_connection()
    try:
        row = conn.execute(
            'SELECT bin_replace_config FROM tasks WHERE id = %s', (task_id,)
        ).fetchone()
        if not row:
            return jsonify({'success': False, 'error': '任务不存在'}), 404
        raw = row['bin_replace_config'] if isinstance(row, dict) else row[0]
        if not raw:
            return jsonify({'success': True, 'config': {'enabled': False, 'baseline_env_id': None, 'node_ids': []}})
        config = json.loads(raw) if isinstance(raw, str) else raw
        return jsonify({'success': True, 'config': config})
    finally:
        conn.close()


def api_task_bin_config_save(task_id):
    """POST /api/tasks/<task_id>/bin-config — 保存任务的 bin 替换配置

    请求体:
      {
        "enabled": true,
        "baseline_env_id": 123,
        "node_ids": [1, 2, 3]
      }
    """
    data = request.get_json(silent=True) or {}
    enabled = bool(data.get('enabled', False))
    baseline_env_id = data.get('baseline_env_id')
    node_ids = data.get('node_ids', [])

    if not isinstance(node_ids, list):
        return jsonify({'success': False, 'error': 'node_ids 必须是数组'}), 400
    if enabled and not baseline_env_id:
        return jsonify({'success': False, 'error': '启用时必须选择基线环境'}), 400

    config = {
        'enabled': enabled,
        'baseline_env_id': baseline_env_id,
        'node_ids': node_ids,
    }
    config_str = json.dumps(config, ensure_ascii=False)

    conn = get_db_connection()
    try:
        row = conn.execute('SELECT id FROM tasks WHERE id = %s', (task_id,)).fetchone()
        if not row:
            return jsonify({'success': False, 'error': '任务不存在'}), 404
        conn.execute(
            'UPDATE tasks SET bin_replace_config = %s WHERE id = %s',
            (config_str, task_id)
        )
        conn.commit()
        return jsonify({'success': True, 'config': config})
    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        return jsonify({'success': False, 'error': str(e)}), 500
    finally:
        conn.close()


def api_baseline_download_bin_file():
    """GET /api/baseline-data/bin-files/download?env_id=X&filename=Y

    下载指定环境下的 bin 文件。
    """
    from flask import send_file

    env_id = request.args.get('env_id', type=int)
    filename = request.args.get('filename', '').strip()

    if not env_id:
        return jsonify({'success': False, 'error': '缺少 env_id 参数'}), 400
    if not filename:
        return jsonify({'success': False, 'error': '缺少 filename 参数'}), 400

    if '/' in filename or '\\' in filename or '..' in filename:
        return jsonify({'success': False, 'error': '非法文件名'}), 400

    env_dir = os.path.join(BIN_STORAGE_DIR, str(env_id))
    file_path = os.path.join(env_dir, filename)

    if not os.path.isfile(file_path):
        return jsonify({'success': False, 'error': '文件不存在'}), 404

    return send_file(file_path, as_attachment=True, download_name=filename)


# ===========================================================================
# bin 文件管理
# ===========================================================================

BIN_FILE_PATHS = [
    '/opt/dsware/osd/bin/dsware_osd',
    '/opt/dsware/idx/bin/dsware_idx',
    '/opt/dsware/vbs/bin/dsware_vbs',
    '/opt/dsware/mdc/bin/dsware_mdc',
    '/opt/dsware/vbs_v2/bin/libdswarevbs.so',
    '/opt/dsware/tgt/bin/dsware_tgt',
]

BIN_STORAGE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'data', 'bins')


def _parse_arch(file_output):
    """从 file 命令输出解析 CPU 架构，返回 'x86_64' / 'aarch64' / 'unknown'"""
    out = (file_output or '').lower()
    if 'x86-64' in out or 'x86_64' in out:
        return 'x86_64'
    if 'aarch64' in out or 'arm64' in out:
        return 'aarch64'
    if 'arm' in out:
        return 'arm'
    return 'unknown'


def _collect_bin_info_from_node(node):
    """采集单个节点上所有 bin 文件的元信息

    Returns:
        list[dict]: 每个 bin 文件的信息，不存在则 exists=False
    """
    from services.ssh.utils import build_ssh_from_node
    from flask import current_app
    ssh_conn = None
    try:
        ssh_conn = build_ssh_from_node(node)
        if not ssh_conn.test_connection():
            return None

        results = []
        for bin_path in BIN_FILE_PATHS:
            entry = {
                'path': bin_path,
                'name': os.path.basename(bin_path),
                'exists': False,
                'arch': None,
                'md5': None,
                'size': None,
                'mtime': None,
            }
            rc, out = ssh_conn.run_command(f'test -f {bin_path} && echo EXISTS || echo NOTFOUND', timeout=10)
            if rc == 0 and 'EXISTS' in (out or ''):
                entry['exists'] = True
                rc2, md5_out = ssh_conn.run_command(f"md5sum {bin_path} 2>/dev/null | awk '{{print $1}}'", timeout=30)
                if rc2 == 0:
                    entry['md5'] = md5_out.strip() or None

                rc2, file_out = ssh_conn.run_command(f'file {bin_path} 2>/dev/null', timeout=10)
                if rc2 == 0:
                    entry['arch'] = _parse_arch(file_out)

                rc2, stat_out = ssh_conn.run_command(f"stat -c '%s %Y' {bin_path} 2>/dev/null", timeout=10)
                if rc2 == 0 and stat_out.strip():
                    parts = stat_out.strip().split()
                    if len(parts) == 2:
                        try:
                            entry['size'] = int(parts[0])
                            from datetime import datetime
                            entry['mtime'] = datetime.fromtimestamp(int(parts[1])).strftime('%Y-%m-%d %H:%M:%S')
                        except (ValueError, IndexError):
                            pass
            results.append(entry)
        return results
    except Exception as e:
        current_app.logger.error('[bin_files] 采集异常 host=%s: %s', node.get('host'), e)
        return None
    finally:
        if ssh_conn:
            try:
                ssh_conn.close()
            except Exception:
                pass


def api_baseline_collect_bin_files():
    """POST /api/baseline-data/collect-bin-files

    多节点采集 bin 文件元信息，按 (path, md5) 去重后下载到临时目录。

    请求体:
      { "ips": ["26.165.81.150", "8.5.123.4"] }

    返回:
      每个bin文件路径下的所有变体（不同md5），用户在前端筛选后调用 save-bin-files。
    """
    import shutil
    from flask import current_app
    from models.node import NodeModel

    data = request.get_json(silent=True) or {}
    ips = data.get('ips')
    if not ips or not isinstance(ips, list):
        return jsonify({'success': False, 'error': '缺少 ips 参数（需要 IP 列表）'}), 400

    tmp_dir = os.path.join(BIN_STORAGE_DIR, 'tmp')
    os.makedirs(tmp_dir, exist_ok=True)

    all_node_results = {}
    errors = []

    for ip in ips:
        ip_str = (ip or '').strip()
        if not ip_str:
            continue
        node_row = NodeModel.get_by_host(ip_str)
        if not node_row:
            errors.append(f'{ip_str}: 节点未注册')
            continue
        node = NodeModel.get_by_id(node_row['id'])
        if not node:
            errors.append(f'{ip_str}: 节点不存在')
            continue
        try:
            bin_infos = _collect_bin_info_from_node(node)
        except Exception as e:
            errors.append(f'{ip_str}: {str(e)[:100]}')
            bin_infos = None
        if bin_infos is None:
            errors.append(f'{ip_str}: SSH 连接失败')
            continue
        all_node_results[ip_str] = bin_infos

    if not all_node_results:
        return jsonify({'success': False, 'error': '所有节点采集失败', 'errors': errors}), 500

    path_variants = {}
    for ip_str, bin_infos in all_node_results.items():
        for info in bin_infos:
            bin_path = info['path']
            if bin_path not in path_variants:
                path_variants[bin_path] = {}
            if not info['exists']:
                continue
            dedup_key = info['md5'] or 'nomd5'
            if dedup_key not in path_variants[bin_path]:
                path_variants[bin_path][dedup_key] = {
                    'path': bin_path,
                    'name': info['name'],
                    'arch': info['arch'],
                    'md5': info['md5'],
                    'size': info['size'],
                    'mtime': info['mtime'],
                    'nodes': [],
                    'downloaded': False,
                    'local_path': None,
                }
            path_variants[bin_path][dedup_key]['nodes'].append(ip_str)

    for bin_path, variants in path_variants.items():
        for dedup_key, variant in variants.items():
            md5_short = (variant['md5'] or 'nomd5')[:8]
            local_filename = f"{variant['name']}_{md5_short}"
            local_path = os.path.join(tmp_dir, local_filename)
            try:
                node_row = NodeModel.get_by_host(variant['nodes'][0])
                node = NodeModel.get_by_id(node_row['id']) if node_row else None
                if node:
                    ssh_conn = None
                    try:
                        from services.ssh.utils import build_ssh_from_node
                        ssh_conn = build_ssh_from_node(node)
                        if ssh_conn.test_connection():
                            ssh_conn.download_file(bin_path, local_path)
                            variant['downloaded'] = True
                            variant['local_path'] = local_path
                    except FileNotFoundError:
                        pass
                    except Exception as e:
                        current_app.logger.warning('[bin_files] 下载失败 %s: %s', bin_path, e)
                    finally:
                        if ssh_conn:
                            try:
                                ssh_conn.close()
                            except Exception:
                                pass
            except Exception as e:
                current_app.logger.warning('[bin_files] 下载异常 %s: %s', bin_path, e)

    bin_files_output = []
    for bin_path in BIN_FILE_PATHS:
        variants = list(path_variants.get(bin_path, {}).values())
        if not variants:
            bin_files_output.append({
                'path': bin_path,
                'name': os.path.basename(bin_path),
                'exists': False,
                'variants': [],
            })
        else:
            bin_files_output.append({
                'path': bin_path,
                'name': os.path.basename(bin_path),
                'exists': True,
                'variants': variants,
            })

    return jsonify({
        'success': True,
        'bin_files': bin_files_output,
        'errors': errors,
        'node_count': len(all_node_results),
    })


def api_baseline_save_bin_files():
    """POST /api/baseline-data/save-bin-files

    用户筛选后正式保存 bin 文件到环境。

    请求体:
      {
        "env_id": 123,
        "bin_files": [
          {
            "path": "/opt/dsware/osd/bin/dsware_osd",
            "name": "dsware_osd",
            "arch": "x86_64",
            "md5": "abc123...",
            "size": 12345678,
            "mtime": "2024-01-01 12:00:00",
            "nodes": ["26.165.81.150"],
            "local_path": "data/bins/tmp/dsware_osd_abc123de"
          }
        ]
      }
    """
    import shutil
    data = request.get_json(silent=True) or {}
    env_id = data.get('env_id')
    bin_files = data.get('bin_files', [])

    if not env_id:
        return jsonify({'success': False, 'error': '缺少 env_id 参数'}), 400
    if not isinstance(bin_files, list):
        return jsonify({'success': False, 'error': 'bin_files 必须是数组'}), 400

    conn = get_db_connection()
    try:
        row = conn.execute('SELECT id, env_info FROM baseline_environments WHERE id = %s', (env_id,)).fetchone()
        if not row:
            return jsonify({'success': False, 'error': '环境不存在'}), 404

        env_info_raw = row['env_info'] if row['env_info'] else '{}'
        try:
            env_info = json.loads(env_info_raw) if isinstance(env_info_raw, str) else (env_info_raw or {})
        except Exception:
            env_info = {}

        env_dir = os.path.join(BIN_STORAGE_DIR, str(env_id))
        saved_files = []
        for bf in bin_files:
            local_path = bf.get('local_path')
            if not local_path or not os.path.isfile(local_path):
                continue
            os.makedirs(env_dir, exist_ok=True)
            md5_short = (bf.get('md5') or 'nomd5')[:8]
            dest_filename = f"{bf.get('name', 'bin')}_{md5_short}"
            dest_path = os.path.join(env_dir, dest_filename)
            shutil.move(local_path, dest_path)
            bf['local_path'] = dest_path
            saved_files.append(bf)

        env_info['bin_files'] = saved_files
        env_info_str = json.dumps(env_info, ensure_ascii=False)
        conn.execute('UPDATE baseline_environments SET env_info = %s WHERE id = %s', (env_info_str, env_id))
        conn.commit()

        return jsonify({
            'success': True,
            'saved_count': len(saved_files),
            'bin_files': saved_files,
        })
    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        return jsonify({'success': False, 'error': str(e)}), 500
    finally:
        conn.close()


def api_baseline_get_bin_files():
    """GET /api/baseline-data/bin-files?env_id=X

    获取环境的 bin 文件信息（从 env_info JSON 读取）。
    """
    env_id = request.args.get('env_id', type=int)
    if not env_id:
        return jsonify({'success': False, 'error': '缺少 env_id 参数'}), 400

    conn = get_db_connection()
    try:
        row = conn.execute('SELECT env_info FROM baseline_environments WHERE id = %s', (env_id,)).fetchone()
        if not row:
            return jsonify({'success': False, 'error': '环境不存在'}), 404

        env_info_raw = row['env_info'] if row['env_info'] else '{}'
        try:
            env_info = json.loads(env_info_raw) if isinstance(env_info_raw, str) else (env_info_raw or {})
        except Exception:
            env_info = {}

        bin_files = env_info.get('bin_files', [])
        return jsonify({'success': True, 'bin_files': bin_files})
    finally:
        conn.close()


def api_baseline_delete_bin_files():
    """DELETE /api/baseline-data/bin-files

    删除环境的 bin 文件（本地文件 + env_info 中的字段）。

    请求体:
      { "env_id": 123 }
    """
    import shutil
    data = request.get_json(silent=True) or {}
    env_id = data.get('env_id')
    if not env_id:
        return jsonify({'success': False, 'error': '缺少 env_id 参数'}), 400

    conn = get_db_connection()
    try:
        row = conn.execute('SELECT id, env_info FROM baseline_environments WHERE id = %s', (env_id,)).fetchone()
        if not row:
            return jsonify({'success': False, 'error': '环境不存在'}), 404

        env_info_raw = row['env_info'] if row['env_info'] else '{}'
        try:
            env_info = json.loads(env_info_raw) if isinstance(env_info_raw, str) else (env_info_raw or {})
        except Exception:
            env_info = {}

        deleted_file_count = 0
        env_dir = os.path.join(BIN_STORAGE_DIR, str(env_id))
        if os.path.isdir(env_dir):
            shutil.rmtree(env_dir)
            deleted_file_count = -1

        if 'bin_files' in env_info:
            deleted_file_count = len(env_info['bin_files'])
            del env_info['bin_files']
            env_info_str = json.dumps(env_info, ensure_ascii=False)
            conn.execute('UPDATE baseline_environments SET env_info = %s WHERE id = %s', (env_info_str, env_id))
            conn.commit()

        return jsonify({'success': True, 'deleted_count': deleted_file_count})
    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        return jsonify({'success': False, 'error': str(e)}), 500
    finally:
        conn.close()


def _collect_business_config_from_node(node, section):
    """采集单个节点的业务配置文件，返回 dict 或 None
    compute_business: /opt/dsware/vbs/conf/vbs_*_conf.cfg → vbs_config
    storage_business: /opt/dsware/osd/conf/osd_*_conf.cfg → osd_config
                      /opt/dsware/osd/conf/agent_*_conf.cfg → agent_config
    """
    from services.ssh.utils import build_ssh_from_node
    ssh_conn = None
    try:
        ssh_conn = build_ssh_from_node(node)
        if not ssh_conn.test_connection():
            return None

        result = {}

        if section == 'compute_business':
            config_files = _list_cfg_files(ssh_conn, '/opt/dsware/vbs/conf/vbs_*_conf.cfg')
            vbs_config = _parse_cfg_files(ssh_conn, config_files)
            if vbs_config:
                result['vbs_config'] = vbs_config
            version = _get_dsware_version(ssh_conn)
            if version:
                result['version'] = version
        elif section == 'storage_business':
            osd_files = _list_cfg_files(ssh_conn, '/opt/dsware/osd/conf/osd_*_conf.cfg')
            osd_config = _parse_cfg_files(ssh_conn, osd_files)
            if osd_config:
                result['osd_config'] = osd_config
            agent_files = _list_cfg_files(ssh_conn, '/opt/dsware/osd/conf/agent_*_conf.cfg')
            agent_config = _parse_cfg_files(ssh_conn, agent_files)
            if agent_config:
                result['agent_config'] = agent_config
            version = _get_dsware_version(ssh_conn)
            if version:
                result['version'] = version

        return result if result else None
    except Exception:
        return None
    finally:
        if ssh_conn:
            try:
                ssh_conn.close()
            except Exception:
                pass


def _list_cfg_files(ssh_conn, pattern):
    """列出匹配通配符的配置文件路径列表"""
    rc, out = ssh_conn.run_command('ls %s 2>/dev/null' % pattern, timeout=10)
    if rc != 0 or not out.strip():
        return []
    return [f.strip() for f in out.splitlines() if f.strip()]


def _parse_cfg_files(ssh_conn, files):
    """读取并解析多个 cfg 文件（key=value 格式），合并为 dict"""
    config = {}
    for f in files:
        rc, out = ssh_conn.run_command('cat "%s"' % f, timeout=15)
        if rc != 0:
            continue
        for line in out.splitlines():
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            if '=' in line:
                k, v = line.split('=', 1)
                config[k.strip()] = v.strip()
    return config


def _get_dsware_version(ssh_conn):
    """通过 cat /opt/dsware/DSware* 获取业务版本"""
    rc, out = ssh_conn.run_command('cat /opt/dsware/DSware*', timeout=15)
    if rc != 0 or not out:
        return None
    for line in out.splitlines():
        line = line.strip()
        if line.startswith('nodeVersion='):
            return line.split('=', 1)[1].strip()
    return None


def api_baseline_collect_business_config():
    """POST /api/baseline-data/collect-business-config
    Accepts: ips (数组) + section (compute_business/storage_business)
    批量采集，取首个成功结果。
    """
    data = request.get_json(silent=True) or {}
    ips = data.get('ips')
    section = data.get('section', '')

    if not ips or not isinstance(ips, list):
        return jsonify({'success': False, 'error': '缺少 ips 参数'}), 400
    if section not in ('compute_business', 'storage_business'):
        return jsonify({'success': False, 'error': 'section 必须为 compute_business 或 storage_business'}), 400

    from flask import current_app
    current_app.logger.info(f'collect-business-config: ips={ips}, section={section}')

    from models.node import NodeModel

    errors = []
    for ip in ips:
        node_row = NodeModel.get_by_host(ip)
        if not node_row:
            errors.append(f'{ip}: 节点未注册')
            continue
        node = NodeModel.get_by_id(node_row['id'])
        if not node:
            errors.append(f'{ip}: 节点不存在')
            continue
        config = _collect_business_config_from_node(node, section)
        if config:
            return jsonify({'success': True, 'config': config, 'errors': errors})
        errors.append(f'{ip}: SSH 连接失败或配置文件不存在')
    return jsonify({'success': False, 'error': '所有节点采集失败', 'errors': errors}), 500


def _extract_kv_line(line):
    """从 'Key: Value' 或 'Key=Value' 格式行中提取 (key, value)"""
    for sep in (':', '='):
        if sep in line:
            parts = line.split(sep, 1)
            if len(parts) == 2:
                return parts[0].strip(), parts[1].strip()
    return None


def _parse_pool_table(pool_out):
    """解析 queryStoragePool 的表头+数据行格式
    返回 {列名小写: 值} 字典
    """
    lines = [l.rstrip() for l in pool_out.splitlines() if l.strip()]
    result = {}
    for i, line in enumerate(lines):
        if 'poolId' in line and 'poolName' in line:
            headers = line.split()
            if i + 1 < len(lines):
                values = lines[i + 1].split()
                for j, h in enumerate(headers):
                    if j < len(values):
                        result[h.lower()] = values[j]
            break
    return result


def _parse_node_info(node_out):
    """解析 queryStorageNodeInfo 输出
    返回 (node_count, disk_count, node_details列表)
    """
    node_count = 0
    disk_count = 0
    nodes = []
    current_node = None

    for line in node_out.splitlines():
        line = line.strip()
        if line.startswith('nodeMgrIp:'):
            node_count += 1
            current_node = {}
            for part in line.split():
                if ':' in part:
                    k, v = part.split(':', 1)
                    current_node[k.strip()] = v.strip()
            nodes.append(current_node)
        elif line.startswith('diskSn:'):
            disk_count += 1

    return node_count, disk_count, nodes


def _collect_fsm_info_from_node(node, pool_id):
    """SSH 到 FSM 节点执行 run_dswaretool 查询存储池和节点信息"""
    from services.ssh.utils import build_ssh_from_node
    from flask import current_app
    ssh_conn = None
    try:
        ssh_conn = build_ssh_from_node(node)
        if not ssh_conn.test_connection():
            current_app.logger.error('[fsm] SSH test_connection failed for %s', node.get('host'))
            return None

        info = {}
        source_script = 'source /opt/dsware/manager/interface/dswareTool_lib.sh'

        pool_cmd = '%s; echo y | run_dswaretool "queryStoragePool -id %s"' % (source_script, pool_id)
        rc, pool_out = ssh_conn.run_command(pool_cmd, timeout=30)
        current_app.logger.info('[fsm] queryStoragePool rc=%s, out_len=%s, out=%r', rc, len(pool_out or ''), (pool_out or '')[:500])

        node_cmd = '%s; echo y | run_dswaretool "queryStorageNodeInfo -id %s"' % (source_script, pool_id)
        rc, node_out = ssh_conn.run_command(node_cmd, timeout=30)
        current_app.logger.info('[fsm] queryStorageNodeInfo rc=%s, out_len=%s, out=%r', rc, len(node_out or ''), (node_out or '')[:500])

        pool_data = _parse_pool_table(pool_out or '')
        node_count, disk_count, node_details = _parse_node_info(node_out or '')
        current_app.logger.info('[fsm] pool_data=%s, node_count=%s, disk_count=%s', pool_data, node_count, disk_count)

        # 映射字段
        if pool_data.get('ecratio'):
            info['pool_type'] = pool_data['ecratio']
        if pool_data.get('redundancypolicy'):
            info['redundancy'] = pool_data['redundancypolicy']
        if pool_data.get('replicationfactor'):
            info['baseline'] = pool_data['replicationfactor']
        if pool_data.get('totalcapacity(mb)'):
            info['total_capacity'] = pool_data['totalcapacity(mb)']
        if pool_data.get('usedcapacity(mb)'):
            info['used_capacity'] = pool_data['usedcapacity(mb)']
        if pool_data.get('totalcapacity(mb)') and pool_data.get('usedcapacity(mb)'):
            try:
                total = int(pool_data['totalcapacity(mb)'])
                used = int(pool_data['usedcapacity(mb)'])
                info['remaining_capacity'] = str(total - used)
                if total > 0:
                    info['utilization_percent'] = '%.2f%%' % (used * 100.0 / total)
            except (ValueError, TypeError):
                pass
        if pool_data.get('replicationfactor'):
            info['baseline'] = pool_data['replicationfactor']
        if node_count > 0:
            info['node_count'] = str(node_count)
        if node_count > 0 and disk_count > 0:
            info['disks_per_node'] = str(disk_count // node_count)
        if node_details and node_details[0].get('nodeType'):
            type_map = {'0': 'Ethernet', '1': 'Infiniband'}
            info['network_type'] = type_map.get(node_details[0]['nodeType'], node_details[0]['nodeType'])

        current_app.logger.info('[fsm] final info=%s', info)
        return info if info else None
    except Exception as e:
        current_app.logger.error('[fsm] exception: %s', e, exc_info=True)
        return None
    finally:
        if ssh_conn:
            try:
                ssh_conn.close()
            except Exception:
                pass


def api_baseline_collect_fsm_info():
    """POST /api/baseline-data/collect-fsm-info
    Accepts: ip (单个IP), pool_id (存储池ID)
    通过 run_dswaretool 查询存储池和节点信息。
    """
    data = request.get_json(silent=True) or {}
    ip = data.get('ip')
    pool_id = data.get('pool_id')

    if not ip:
        return jsonify({'success': False, 'error': '缺少 ip 参数'}), 400
    if not pool_id:
        return jsonify({'success': False, 'error': '缺少 pool_id 参数'}), 400

    from flask import current_app
    current_app.logger.info(f'collect-fsm-info: ip={ip}, pool_id={pool_id}')

    from models.node import NodeModel

    node_row = NodeModel.get_by_host(ip)
    if not node_row:
        return jsonify({'success': False, 'error': '节点未注册'}), 404
    node = NodeModel.get_by_id(node_row['id'])
    if not node:
        return jsonify({'success': False, 'error': '节点不存在'}), 404

    try:
        info = _collect_fsm_info_from_node(node, pool_id)
        if info:
            return jsonify({'success': True, 'info': info})
        return jsonify({'success': False, 'error': 'SSH 连接失败或 run_dswaretool 无输出'}), 500
    except Exception as e:
        return jsonify({'success': False, 'error': 'collect failed: ' + str(e)[:200]}), 500
