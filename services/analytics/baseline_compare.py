# -*- coding: utf-8 -*-
"""
基线性能对比服务

提供当前任务性能数据与基线性能数据的对比功能。
"""
from models.database import get_db_connection
from models.task import TaskModel
from models.sub_task import SubTaskModel


THRESHOLD_TREND = 5.0
THRESHOLD_PASS = 10.0

METRICS = ['iops', 'iops_read', 'iops_write', 'bw', 'bw_read', 'bw_write',
           'lat_avg', 'lat_99', 'lat_999', 'lat_9999', 'lat_max']

LATENCY_METRICS = {'lat_avg', 'lat_99', 'lat_999', 'lat_9999', 'lat_max'}

VALID_PERF_LEVELS = ['单卷', '单节点', '存储池']

LATENCY_UNIT_MULTIPLIER = 1000

FIELD_MAPPING = {
    'iops': 'iops',
    'iops_read': 'read_iops',
    'iops_write': 'write_iops',
    'bw': 'bw_mbs',
    'bw_read': 'read_bw_mbs',
    'bw_write': 'write_bw_mbs',
    'lat_avg': 'lat_ms',
    'lat_99': 'lat_99_ms',
    'lat_999': 'lat_999_ms',
    'lat_9999': 'lat_p9999_ms',
    'lat_max': 'lat_max_ms',
}


class BaselineCompareError(Exception):
    pass


class TaskNotFoundError(BaselineCompareError):
    pass


class BaselineEnvNotFoundError(BaselineCompareError):
    pass


class InvalidPerfLevelError(BaselineCompareError):
    pass


class BaselineCompareService:
    """基线对比服务类"""

    def get_available_versions(self, category=None):
        """
        查询可选基线版本列表（按 perf_level 分组）

        Args:
            category: 分类名称过滤（可选）

        Returns:
            {
                'success': True,
                'categories': [{
                    'name': str,
                    'display_name': str,
                    'versions': [{
                        'id': int,
                        'version': str,
                        'env_count': int,
                        'data_count': int,
                        'perf_levels': [str, ...]
                    }]
                }]
            }
        """
        conn = get_db_connection()
        try:
            cursor = conn.cursor()

            if category:
                sql = '''
                    SELECT c.id, c.name, c.display_name,
                           v.id as version_id, v.version,
                           COUNT(DISTINCT e.id) as env_count,
                           COUNT(p.id) as data_count,
                           GROUP_CONCAT(DISTINCT p.perf_level) as perf_levels_raw
                    FROM baseline_categories c
                    LEFT JOIN baseline_versions v ON v.category_id = c.id
                    LEFT JOIN baseline_environments e ON e.version_id = v.id
                    LEFT JOIN baseline_perf_data p ON p.env_id = e.id
                    WHERE c.name = %s
                    GROUP BY c.id, v.id
                    ORDER BY v.version DESC
                '''
                cursor.execute(sql, (category,))
            else:
                sql = '''
                    SELECT c.id, c.name, c.display_name,
                           v.id as version_id, v.version,
                           COUNT(DISTINCT e.id) as env_count,
                           COUNT(p.id) as data_count,
                           GROUP_CONCAT(DISTINCT p.perf_level) as perf_levels_raw
                    FROM baseline_categories c
                    LEFT JOIN baseline_versions v ON v.category_id = c.id
                    LEFT JOIN baseline_environments e ON e.version_id = v.id
                    LEFT JOIN baseline_perf_data p ON p.env_id = e.id
                    GROUP BY c.id, v.id
                    ORDER BY c.name, v.version DESC
                '''
                cursor.execute(sql)

            rows = cursor.fetchall()

            version_ids = [r['version_id'] for r in rows if r['version_id']]

            env_map = {}
            if version_ids:
                placeholders = ','.join(['%s'] * len(version_ids))
                cursor.execute(f'''
                    SELECT e.id, e.version_id, e.env_name,
                           GROUP_CONCAT(DISTINCT p.perf_level) as env_perf_levels
                    FROM baseline_environments e
                    LEFT JOIN baseline_perf_data p ON p.env_id = e.id
                    WHERE e.version_id IN ({placeholders})
                    GROUP BY e.id
                    ORDER BY e.env_name
                ''', version_ids)
                for er in cursor.fetchall():
                    vid = er['version_id']
                    if vid not in env_map:
                        env_map[vid] = []
                    env_perf = []
                    if er['env_perf_levels']:
                        env_perf = [p.strip() for p in er['env_perf_levels'].split(',') if p.strip()]
                    env_map[vid].append({
                        'id': er['id'],
                        'env_name': er['env_name'],
                        'perf_levels': env_perf
                    })

            category_map = {}
            for r in rows:
                cat_name = r['name']
                if cat_name not in category_map:
                    category_map[cat_name] = {
                        'name': cat_name,
                        'display_name': r['display_name'],
                        'versions': []
                    }

                perf_levels = []
                if r['perf_levels_raw']:
                    perf_levels = [p.strip() for p in r['perf_levels_raw'].split(',') if p.strip()]

                category_map[cat_name]['versions'].append({
                    'id': r['version_id'],
                    'version': r['version'],
                    'env_count': r['env_count'] or 0,
                    'data_count': r['data_count'] or 0,
                    'perf_levels': perf_levels,
                    'environments': env_map.get(r['version_id'], [])
                })

            return {
                'success': True,
                'categories': list(category_map.values())
            }
        finally:
            conn.close()

    def compare_task_with_baseline(self, task_id, baseline_env_id, perf_level):
        """
        执行基线对比主流程

        Args:
            task_id: 当前任务ID
            baseline_env_id: 基线环境ID
            perf_level: 对比维度（单卷/单节点/存储池）

        Returns:
            {
                'success': bool,
                'summary': {'total': int, 'passed': int, 'failed': int, 'pass_rate': float},
                'data': [{test_case, current, baseline, diff, trend, status, match_method}, ...],
                'task_info': {'id': int, 'name': str},
                'baseline_info': {'env_id': int, 'env_name': str, 'version': str, 'perf_level': str}
            }
        """
        task = TaskModel.get_by_id(task_id)
        if not task:
            raise TaskNotFoundError(f'任务 {task_id} 不存在')

        if perf_level not in VALID_PERF_LEVELS:
            raise InvalidPerfLevelError(f'无效的对比维度: {perf_level}，可选值: {VALID_PERF_LEVELS}')

        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute('''
                SELECT e.*, v.version
                FROM baseline_environments e
                JOIN baseline_versions v ON v.id = e.version_id
                WHERE e.id = %s
            ''', (baseline_env_id,))
            env_row = cursor.fetchone()
            if not env_row:
                raise BaselineEnvNotFoundError(f'基线环境 {baseline_env_id} 不存在')

            baseline_info = {
                'env_id': env_row['id'],
                'env_name': env_row['env_name'],
                'version': env_row['version'],
                'perf_level': perf_level
            }
        finally:
            conn.close()

        current_subs = SubTaskModel.get_by_task_id(task_id)
        if not current_subs:
            # Diskbench 模式：数据在 task_nodes 表，sub_tasks 为空时回退
            current_subs = self._get_diskbench_task_data(task_id)
        baseline_data = self._query_baseline_data(baseline_env_id, perf_level)

        matches = self._match_test_cases(current_subs, baseline_data, perf_level)

        results = []
        for match in matches:
            diff_pcts = {}
            baseline_normalized = {}
            for metric in METRICS:
                curr_val = match['current'].get(metric)
                baseline_col = FIELD_MAPPING.get(metric, metric)
                base_val = match['baseline'].get(baseline_col)
                if base_val is not None and metric in LATENCY_METRICS:
                    base_val = base_val * LATENCY_UNIT_MULTIPLIER
                baseline_normalized[metric] = base_val
                if curr_val is not None and base_val is not None and base_val != 0:
                    diff_pcts[metric] = self._compute_diff(curr_val, base_val, metric)
                else:
                    diff_pcts[metric] = None

            trend = self._determine_trend_with_all_metrics(diff_pcts)
            status = self._determine_status(diff_pcts)

            results.append({
                'test_case': match['test_case'],
                'current': match['current'],
                'baseline': baseline_normalized,
                'diff': diff_pcts,
                'trend': trend,
                'status': status,
                'match_method': match['match_method']
            })

        total = len(results)
        passed = sum(1 for r in results if r['status'] == 'passed')
        failed = total - passed
        pass_rate = (passed / total * 100) if total > 0 else 0.0

        return {
            'success': True,
            'summary': {
                'total': total,
                'passed': passed,
                'failed': failed,
                'pass_rate': round(pass_rate, 1)
            },
            'data': results,
            'task_info': {'id': task['id'], 'name': task['name']},
            'baseline_info': baseline_info
        }

    def _match_test_cases(self, current_subs, baseline_data, perf_level):
        """
        测试用例匹配：先按 IO 模型聚合子任务（计算 VM/VOL 数），
        构建完整 test_case 名称（{vm}VM_{vol}VOL_{bs}_{rw}_{iodepth}D），
        然后与基线 test_case 精确匹配。

        Args:
            current_subs: 当前任务子任务列表
            baseline_data: 基线性能数据列表
            perf_level: 对比维度

        Returns:
            [{test_case, current, baseline, match_method}, ...]
        """
        if not current_subs or not baseline_data:
            return []

        # 1. 基线 test_case 索引
        baseline_by_test_case = {}
        for b in baseline_data:
            tc = b.get('test_case', '')
            if tc and tc not in baseline_by_test_case:
                baseline_by_test_case[tc] = b

        # 2. 按 IO 模型分组聚合子任务
        from collections import defaultdict
        groups = defaultdict(list)
        for sub in current_subs:
            if sub.get('status') != 'completed':
                continue
            bs = sub.get('fio_bs') or sub.get('bs') or '?'
            rw = sub.get('fio_rw') or sub.get('rw') or '?'
            iodepth = sub.get('fio_iodepth') or sub.get('iodepth') or 1
            key = (bs, rw, iodepth)
            groups[key].append(sub)

        # 3. 为每个 IO 模型组构建完整 test_case 名称并匹配
        matched = []
        for (bs, rw, iodepth), subs_in_group in groups.items():
            # 计算 VM 数（不同 node_id）和 VOL 数（不同 node_id:device 或 node_id:device_id）
            nodes = set()
            devices = set()
            for s in subs_in_group:
                nid = s.get('node_id')
                # device 字段可能是单设备 '/dev/sdb' 或多设备 '/dev/sdb,/dev/sdc'
                dev_str = s.get('device') or s.get('devices') or ''
                if nid:
                    nodes.add(nid)
                if nid and dev_str:
                    for dev in dev_str.split(','):
                        dev = dev.strip().replace('/dev/', '')
                        if dev:
                            devices.add(f'{nid}:{dev}')
                elif nid and s.get('device_id'):
                    # devices 为空时用 device_id 作为唯一标识
                    devices.add(f'{nid}:dev{s["device_id"]}')
            vm_count = len(nodes) or 1
            vol_count = len(devices) or 1

            # 构建 rw_pattern 和 rand_pct
            rwmixread = subs_in_group[0].get('rwmixread', 100)
            if rwmixread is None:
                rwmixread = 100
            rw_lower = str(rw).lower()
            if rw_lower in ('read', 'randread'):
                rw_pattern = '100R0W'
            elif rw_lower in ('write', 'randwrite'):
                rw_pattern = '0R100W'
            elif rw_lower in ('randrw', 'rw'):
                rw_pattern = f'{rwmixread}R{100 - rwmixread}W'
            else:
                rw_pattern = '100R0W'
            if rw_lower in ('randread', 'randwrite', 'randrw'):
                rand_pct = '100%Rand'
            else:
                rand_pct = '0%Rand'

            # 完整 test_case: {vm}VM_{vol}VOL_{bs}_{rw_pattern}_{rand_pct}_{iodepth}D
            full_tc = f'{vm_count}VM_{vol_count}VOL_{bs}_{rw_pattern}_{rand_pct}_{iodepth}D'

            # 聚合当前组的性能数据（IOPS/BW 取总和，时延取均值）
            agg_sub = {
                'iops': sum(s.get('iops') or 0 for s in subs_in_group),
                'bw': sum(s.get('bw') or 0 for s in subs_in_group),
                'lat_avg': sum(s.get('lat_avg') or 0 for s in subs_in_group) / len(subs_in_group),
                'lat_99': sum(s.get('lat_99') or 0 for s in subs_in_group) / len(subs_in_group),
                'lat_999': sum(s.get('lat_999') or 0 for s in subs_in_group) / len(subs_in_group),
                'lat_9999': sum(s.get('lat_9999') or 0 for s in subs_in_group) / len(subs_in_group),
                'lat_max': max((s.get('lat_max') or 0) for s in subs_in_group),
                'fio_bs': bs,
                'fio_rw': rw,
                'fio_iodepth': iodepth,
                'count': len(subs_in_group),
            }

            # 精确匹配
            matched_baseline = baseline_by_test_case.get(full_tc)
            if matched_baseline:
                matched.append({
                    'test_case': full_tc,
                    'current': agg_sub,
                    'baseline': matched_baseline,
                    'match_method': 'exact'
                })
                continue

            # 后缀匹配（忽略 VM/VOL 数量）
            suffix = f'{bs}_{rw_pattern}_{rand_pct}_{iodepth}D'
            for tc, b in baseline_by_test_case.items():
                if tc.endswith(suffix):
                    matched.append({
                        'test_case': full_tc,
                        'current': agg_sub,
                        'baseline': b,
                        'match_method': 'suffix'
                    })
                    break

        return matched

    def _fuzzy_match(self, s1, s2):
        """模糊匹配：去除 _j1 后缀后比较"""
        s1_clean = s1.replace('_j1', '') if s1 else ''
        s2_clean = s2.replace('_j1', '') if s2 else ''
        return s1_clean == s2_clean

    def _param_match(self, sub, baseline_data):
        """参数匹配：基于 bs + rw + iodepth 匹配（bs/rw 为必需参数）"""
        sub_bs = sub.get('fio_bs') or sub.get('bs') or sub.get('scenario_bs')
        sub_rw = sub.get('fio_rw') or sub.get('rw') or sub.get('scenario_rw')
        sub_iodepth = sub.get('fio_iodepth') or sub.get('iodepth') or sub.get('scenario_iodepth')

        if not sub_bs or not sub_rw:
            return None

        for b in baseline_data:
            b_bs = b.get('bs')
            b_rw = b.get('rw')
            b_iodepth = b.get('iodepth')

            if b_bs is None or b_rw is None:
                continue

            if sub_bs != b_bs or sub_rw != b_rw:
                continue

            if b_iodepth is not None and sub_iodepth is not None and str(sub_iodepth) != str(b_iodepth):
                continue

            return b

        return None

    def _compute_diff(self, current_value, baseline_value, metric_name):
        """计算偏差百分比"""
        if baseline_value == 0:
            return None
        return (current_value - baseline_value) / baseline_value * 100

    def _determine_trend(self, metric_name, diff_pct):
        """
        判定变化趋势（up/down/flat）

        对于 IOPS/BW：上升为 up
        对于延迟：下降为 up（lat 越低越好）
        """
        if diff_pct is None:
            return 'N/A'

        if abs(diff_pct) < THRESHOLD_TREND:
            return 'flat'

        if metric_name in LATENCY_METRICS:
            return 'up' if diff_pct < 0 else 'down'
        else:
            return 'up' if diff_pct > 0 else 'down'

    def _determine_trend_with_all_metrics(self, diff_pcts):
        """基于所有指标综合判定趋势"""
        trends = []
        for metric in METRICS:
            dp = diff_pcts.get(metric)
            if dp is not None:
                trend = self._determine_trend(metric, dp)
                if trend != 'N/A':
                    trends.append(trend)

        if not trends:
            return 'N/A'

        up_count = sum(1 for t in trends if t == 'up')
        down_count = sum(1 for t in trends if t == 'down')

        if up_count > down_count:
            return 'up'
        elif down_count > up_count:
            return 'down'
        else:
            return 'flat'

    def _determine_status(self, diff_pcts):
        """判定通过/未通过（所有指标偏差均在 ±10% 以内）"""
        for metric in METRICS:
            dp = diff_pcts.get(metric)
            if dp is None:
                continue
            if abs(dp) > THRESHOLD_PASS:
                return 'failed'
        return 'passed'

    def _query_current_task_data(self, task_id):
        """查询当前任务性能数据（sub_tasks 表）"""
        return SubTaskModel.get_by_task_id(task_id)

    def _get_diskbench_task_data(self, task_id):
        """从 task_nodes 表获取 Diskbench 模式任务数据（sub_tasks 为空时回退）"""
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute('''
                SELECT tn.id, tn.task_id, tn.node_id, tn.devices, tn.device_id, tn.status,
                       tn.iops, tn.iops_read, tn.iops_write,
                       tn.bw, tn.bw_read, tn.bw_write,
                       tn.lat_avg, tn.lat_99, tn.lat_999, tn.lat_9999, tn.lat_max,
                       tn.read_lat, tn.write_lat,
                       tn.fio_bs, tn.fio_rw, tn.fio_iodepth, tn.numjobs,
                       tn.rwmixread, tn.exec_order,
                       s.name as scenario_name
                FROM task_nodes tn
                LEFT JOIN scenarios s ON s.id = tn.scenario_id
                WHERE tn.task_id = %s AND tn.status = 'completed'
                  AND tn.scenario_id != 0
                ORDER BY tn.exec_order, tn.id
            ''', (task_id,))
            return [dict(r) for r in cursor.fetchall()]
        finally:
            conn.close()

    def _build_test_case_from_diskbench(self, task_node):
        """从 Diskbench task_node 构建基线 test_case 格式的名称

        基线 test_case 格式：{VM}VM_{VOL}VOL_{bs}_{rw_pattern}_{rand_pct}_{iodepth}D
        例：2VM_10VOL_4k_100R0W_100%Rand_128D

        VM/VOL 数量不影响匹配，匹配时只比较 {bs}_{rw_pattern}_{rand_pct}_{iodepth}D 部分。
        """
        bs = task_node.get('fio_bs', '')
        rw = task_node.get('fio_rw', '')
        iodepth = task_node.get('fio_iodepth', 1) or 1
        rwmixread = task_node.get('rwmixread', 100)
        if rwmixread is None:
            rwmixread = 100

        # RW pattern mapping
        if rw in ('read', 'randread'):
            rw_pattern = '100R0W'
        elif rw in ('write', 'randwrite'):
            rw_pattern = '0R100W'
        elif rw in ('randrw', 'rw'):
            rw_pattern = f'{rwmixread}R{100 - rwmixread}W'
        else:
            rw_pattern = '100R0W'  # default

        # Rand% mapping
        if rw in ('randread', 'randwrite', 'randrw'):
            rand_pct = '100%Rand'
        else:
            rand_pct = '0%Rand'

        # Build test_case suffix: {bs}_{rw_pattern}_{rand_pct}_{iodepth}D
        # VM/VOL prefix is not needed for matching, use _match_suffix for comparison
        return f'{bs}_{rw_pattern}_{rand_pct}_{iodepth}D'

    @staticmethod
    def _extract_suffix(test_case):
        """从 test_case 中提取 {bs}_{rw_pattern}_{rand_pct}_{iodepth}D 后缀

        例：'2VM_10VOL_32k_0R100W_0%Rand_128D' -> '32k_0R100W_0%Rand_128D'
        """
        if not test_case:
            return ''
        parts = test_case.split('_')
        # 找到第一个包含 'R' 和 'W' 的部分（rw_pattern），取从它前一个（bs）开始
        for i, p in enumerate(parts):
            if 'R' in p and 'W' in p and p.endswith('W'):
                # bs is at i-1, rw_pattern at i, rand_pct at i+1, iodepth at i+2
                if i >= 1 and i + 2 < len(parts):
                    return '_'.join(parts[i-1:])
        # fallback: 去掉前两段（VM和VOL）
        if len(parts) > 2:
            return '_'.join(parts[2:])
        return test_case

    def _query_baseline_data(self, env_id, perf_level):
        """查询基线性能数据（baseline_perf_data 表）"""
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute('''
                SELECT * FROM baseline_perf_data
                WHERE env_id = %s AND perf_level = %s
            ''', (env_id, perf_level))
            rows = cursor.fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def _format_compare_result(self, matches):
        """格式化对比结果"""
        results = []
        for m in matches:
            diff_pcts = {}
            baseline_normalized = {}
            for metric in METRICS:
                curr_val = m['current'].get(metric)
                baseline_col = FIELD_MAPPING.get(metric, metric)
                base_val = m['baseline'].get(baseline_col)
                if base_val is not None and metric in LATENCY_METRICS:
                    base_val = base_val * LATENCY_UNIT_MULTIPLIER
                baseline_normalized[metric] = base_val
                if curr_val is not None and base_val is not None and base_val != 0:
                    diff_pcts[metric] = self._compute_diff(curr_val, base_val, metric)
                else:
                    diff_pcts[metric] = None

            trend = self._determine_trend_with_all_metrics(diff_pcts)
            status = self._determine_status(diff_pcts)

            results.append({
                'test_case': m['test_case'],
                'current': m['current'],
                'baseline': baseline_normalized,
                'diff': diff_pcts,
                'trend': trend,
                'status': status,
                'match_method': m['match_method']
            })
        return results
