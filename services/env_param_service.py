# -*- coding: utf-8 -*-
"""
环境参数匹配服务层

职责：
1. Excel 导入解析（openpyxl）—— 单元格值类型识别（fixed/conditional/formula）
2. 节点硬件信息 SSH 采集与解析
3. 匹配规则自动推断（从环境类型名称推断硬件条件）
4. 条件取值表达式求值
5. 匹配结果按精确度排序
6. 跨环境对比
"""
import json
import re
import logging
from datetime import datetime, timedelta

from models.env_param import EnvParamModel
from models.node import NodeModel
from models.node_device import NodeDeviceModel
from services.ssh.utils import build_ssh_from_node

_logger = logging.getLogger(__name__)


class EnvParamService:
    """环境参数匹配服务层"""

    HARDWARE_COMMANDS = {
        'cpu_arch': "lscpu | grep 'Architecture' | awk '{print $2}'",
        'cpu_cores': "lscpu | grep '^CPU(s)' | awk '{print $2}'",
        'memory_gb': "free -g | awk '/^Mem:/ {print $2}'",
        'nic_speed': "nic=$(ip -o link show | grep -v lo | awk '{print $2}' | tr -d ':' | head -1) && ethtool $nic 2>/dev/null | grep Speed | awk '{print $2}'",
        'nic_count': "ip -o link show | grep -v lo | wc -l",
    }

    RULE_PATTERNS = [
        (re.compile(r'arm', re.IGNORECASE), 'cpu_arch', '=', 'aarch64'),
        (re.compile(r'x86', re.IGNORECASE), 'cpu_arch', '=', 'x86_64'),
        (re.compile(r'(\d+)\s*核'), 'cpu_cores', '>=', None),
        (re.compile(r'内存大于\s*(\d+)\s*G', re.IGNORECASE), 'memory_gb', '>', None),
        (re.compile(r'\bSSD\b', re.IGNORECASE), 'disk_type', '=', 'SSD'),
        (re.compile(r'\bHDD\b', re.IGNORECASE), 'disk_type', '=', 'HDD'),
        (re.compile(r'\bNVMe\b', re.IGNORECASE), 'disk_type', '=', 'NVMe'),
        (re.compile(r'(\d+)\s*GE', re.IGNORECASE), 'nic_speed', '=', None),
    ]

    # =========================
    # Excel 导入
    # =========================

    @staticmethod
    def import_excel(file_storage, operator):
        """解析 Excel 文件并导入参数表

        Args:
            file_storage: werkzeug FileStorage 对象
            operator: 操作人标识

        Returns:
            dict: {new_env_types, updated_env_types, new_items, updated_items, skipped_cells, total_env_types}

        Raises:
            ValueError: 文件格式或结构不符合预期
        """
        try:
            import openpyxl
        except ImportError:
            raise ValueError('openpyxl 未安装，无法解析 Excel 文件')

        filename = file_storage.filename or ''
        if not filename.lower().endswith('.xlsx'):
            raise ValueError('仅支持 .xlsx 格式')

        try:
            wb = openpyxl.load_workbook(file_storage, data_only=True)
        except Exception as e:
            raise ValueError(f'文件格式无效或损坏: {e}')

        if '性能配置' not in wb.sheetnames:
            raise ValueError("缺少'性能配置'Sheet")

        ws = wb['性能配置']
        rows = list(ws.iter_rows(values_only=True))
        if not rows or len(rows) < 2:
            raise ValueError('Excel 结构不符合预期：列头不匹配')

        header = rows[0]
        env_type_names = []
        for col_idx in range(2, len(header)):
            val = header[col_idx]
            if val is not None and str(val).strip():
                env_type_names.append((col_idx, str(val).strip()))
        if not env_type_names:
            raise ValueError('Excel 结构不符合预期：列头不匹配')

        env_types = []
        type_name_to_obj = {}
        for col_idx, name in env_type_names:
            rule_json, rule_desc = EnvParamService._infer_matching_rules(name)
            et = {
                'name': name,
                'match_rule_json': rule_json,
                'rule_source': 'auto',
                'rule_description': rule_desc,
            }
            env_types.append(et)
            type_name_to_obj[name] = et

        items = []
        skipped_cells = 0
        current_category = ''
        for row in rows[1:]:
            if not row:
                continue
            col0 = row[0] if len(row) > 0 else None
            col1 = row[1] if len(row) > 1 else None

            if col0 is not None and str(col0).strip():
                current_category = EnvParamService._clean_category_name(str(col0))

            if col1 is None or not str(col1).strip():
                continue
            param_name = str(col1).strip()

            for col_idx, env_name in env_type_names:
                if col_idx >= len(row):
                    continue
                raw_value = row[col_idx]
                if raw_value is None:
                    continue
                raw_str = str(raw_value).strip()
                if not raw_str:
                    continue

                try:
                    parsed = EnvParamService._parse_cell_value(raw_str)
                except Exception:
                    parsed = {
                        'value_type': 'fixed',
                        'param_value': raw_str,
                        'condition_expr': None,
                        'default_value': None,
                    }
                    skipped_cells += 1

                items.append({
                    'env_type_id': None,
                    '_env_type_name': env_name,
                    'category': current_category,
                    'param_name': param_name,
                    'param_value': parsed['param_value'],
                    'value_type': parsed['value_type'],
                    'condition_expr': parsed['condition_expr'],
                    'default_value': parsed['default_value'],
                })

        result = EnvParamModel.import_parameters(env_types, [], operator)

        type_name_to_id = {}
        for et in env_types:
            type_obj = EnvParamModel.get_type_by_name(et['name'])
            if type_obj:
                type_name_to_id[et['name']] = type_obj['id']
                et['id'] = type_obj['id']

        for item in items:
            env_name = item.pop('_env_type_name', None)
            item['env_type_id'] = type_name_to_id.get(env_name)

        valid_items = [it for it in items if it.get('env_type_id') is not None]
        item_result = EnvParamModel.import_parameters([], valid_items, operator)

        result['new_items'] = item_result['new_items']
        result['updated_items'] = item_result['updated_items']
        result['skipped_cells'] = skipped_cells
        result['total_env_types'] = len(env_type_names)
        return result

    @staticmethod
    def _parse_cell_value(raw_value):
        """解析 Excel 单元格原始值为结构化参数值

        返回: {value_type, param_value, condition_expr, default_value}
        """
        value = raw_value.strip()

        parts = value.split('\n')
        if ' (' in parts[0] and parts[0].rstrip().endswith(')'):
            cond_part = parts[0].strip()
            default_part = parts[1].strip() if len(parts) > 1 else ''
            match = re.match(r'^(.+?)\s*\((.+)\)\s*$', cond_part)
            if match:
                return {
                    'value_type': 'conditional',
                    'param_value': match.group(1).strip(),
                    'condition_expr': match.group(2).strip(),
                    'default_value': default_part if default_part else None,
                }

        if '=' in value and ('${' in value or ('(' in value and ' (' not in value)):
            return {
                'value_type': 'formula',
                'param_value': value.replace('\n', ' ').strip(),
                'condition_expr': None,
                'default_value': None,
            }

        return {
            'value_type': 'fixed',
            'param_value': value.replace('\n', ' ').strip(),
            'condition_expr': None,
            'default_value': None,
        }

    @staticmethod
    def _clean_category_name(raw):
        """去除大类名中的换行符"""
        return raw.replace('\n', '').replace('\r', '').strip()

    # =========================
    # 硬件信息采集
    # =========================

    @staticmethod
    def collect_hardware_info(node_ip):
        """采集节点硬件信息，24h 内复用缓存"""
        node = NodeModel.get_by_host(node_ip)
        if not node:
            return {'status': 'failed', 'error': f'未找到 IP 为 {node_ip} 的节点记录'}

        full_node = NodeModel.get_by_id(node['id'])
        if not full_node:
            return {'status': 'failed', 'error': f'节点 ID={node["id"]} 的完整信息查询失败'}

        hw_cache = EnvParamModel.get_hardware_info(node['id'])
        if hw_cache and EnvParamService._is_cache_valid(hw_cache.get('collected_at'), hours=24):
            hw_cache['status'] = 'success'
            return hw_cache

        try:
            ssh = build_ssh_from_node(full_node)
        except Exception as e:
            return {'status': 'failed', 'error': f'SSH 构建失败: {e}'}

        try:
            if not ssh.test_connection():
                return {'status': 'failed', 'error': '节点 SSH 连接失败'}

            hardware = {}
            raw_outputs = {}
            for field, cmd in EnvParamService.HARDWARE_COMMANDS.items():
                try:
                    rc, out = ssh.run_command(cmd, timeout=15)
                    raw_outputs[field] = out
                    if rc == 0:
                        hardware[field] = EnvParamService._parse_hardware_field(field, out)
                    else:
                        hardware[field] = None
                except Exception as e:
                    hardware[field] = None
                    raw_outputs[field] = f'ERROR: {str(e)[:80]}'

            devices = NodeDeviceModel.get_by_node_id(node['id'])
            hardware['disk_type'] = EnvParamService._infer_disk_type(devices)

            EnvParamModel.upsert_hardware_info(
                node['id'], node_ip, hardware,
                json.dumps(raw_outputs, ensure_ascii=False))

            status = 'success' if all(
                v is not None for k, v in hardware.items()
                if k != 'disk_type') else 'partial'
            hardware['status'] = status
            hardware['collected_at'] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            return hardware
        except Exception as e:
            _logger.error('collect_hardware_info failed: %s', e)
            return {'status': 'failed', 'error': str(e)[:120]}
        finally:
            try:
                ssh.close()
            except Exception:
                pass

    @staticmethod
    def _parse_hardware_field(field, output):
        """解析单条 SSH 命令输出为结构化硬件字段值"""
        output = (output or '').strip()
        if not output:
            return None
        try:
            if field == 'cpu_arch':
                low = output.lower()
                if 'aarch64' in low or 'arm' in low:
                    return 'aarch64'
                if 'x86' in low or 'x64' in low:
                    return 'x86_64'
                return output.split('\n')[0].strip()

            if field == 'cpu_cores':
                return int(output.split('\n')[0].strip())

            if field == 'memory_gb':
                return int(output.split('\n')[0].strip())

            if field == 'nic_speed':
                line = output.split('\n')[0].strip()
                m = re.search(r'(\d+)\s*Mb/s', line, re.IGNORECASE)
                if m:
                    mbps = int(m.group(1))
                    if mbps >= 100000:
                        return '100GE'
                    elif mbps >= 25000:
                        return '25GE'
                    elif mbps >= 10000:
                        return '10GE'
                    return f'{mbps}Mb/s'
                return line

            if field == 'nic_count':
                return int(output.split('\n')[0].strip())
        except (ValueError, IndexError):
            return None
        return None

    @staticmethod
    def _infer_disk_type(devices):
        """从 NodeDeviceModel 设备列表推断磁盘类型"""
        if not devices:
            return None
        types = set()
        for dev in devices:
            dt = (dev.get('device_type') or '').upper()
            if 'NVME' in dt:
                types.add('NVMe')
            elif 'SSD' in dt:
                types.add('SSD')
            elif 'HDD' in dt or 'SAS' in dt or 'SATA' in dt:
                types.add('HDD')
        if not types:
            return None
        if len(types) > 1:
            return '混合'
        return types.pop()

    @staticmethod
    def _is_cache_valid(collected_at, hours=24):
        """判断硬件信息缓存是否在有效期内"""
        if not collected_at:
            return False
        try:
            if isinstance(collected_at, str):
                dt_collected = datetime.strptime(collected_at, '%Y-%m-%d %H:%M:%S')
            else:
                dt_collected = collected_at
            return datetime.now() - dt_collected < timedelta(hours=hours)
        except (ValueError, TypeError):
            return False

    # =========================
    # 环境匹配引擎
    # =========================

    @staticmethod
    def match_environment(node_ip):
        """执行节点环境匹配全流程"""
        hw_result = EnvParamService.collect_hardware_info(node_ip)
        if hw_result.get('status') == 'failed':
            return {
                'hardware_info': hw_result,
                'matched_types': [],
                'unmatched_types': [],
                'params_by_type': {},
                'message': '硬件信息不完整，无法自动匹配，请手动选择环境类型',
            }

        hardware_info = hw_result
        env_types = EnvParamModel.get_all_types()
        matched_types = []
        unmatched_types = []

        for et in env_types:
            rule_json_str = None
            type_detail = EnvParamModel.get_type_by_id(et['id'])
            if type_detail:
                rule_json_str = type_detail.get('match_rule_json')

            rules = []
            if rule_json_str:
                try:
                    rules = json.loads(rule_json_str)
                except (json.JSONDecodeError, TypeError):
                    rules = []

            if not rules:
                matched_types.append({
                    'env_type_id': et['id'],
                    'env_type_name': et['name'],
                    'match_status': 'universal',
                    'matched_conditions': 0,
                    'total_conditions': 0,
                    'accuracy_score': 0.0,
                    'unmatched_reasons': [],
                })
                continue

            matched = 0
            unmatched_reasons = []
            for rule in rules:
                field = rule.get('field')
                operator = rule.get('operator')
                threshold = rule.get('value')
                hw_val = hardware_info.get(field)
                if hw_val is None:
                    unmatched_reasons.append(f'{field} 信息缺失')
                    continue
                if EnvParamService._evaluate_condition(hw_val, operator, threshold):
                    matched += 1
                else:
                    unmatched_reasons.append(
                        f'{field}={hw_val} 不满足 {operator}{threshold}')

            total = len(rules)
            if matched == total:
                status = 'exact'
            else:
                status = 'partial'
            score = matched / total if total > 0 else 0.0

            if status == 'exact':
                matched_types.append({
                    'env_type_id': et['id'],
                    'env_type_name': et['name'],
                    'match_status': status,
                    'matched_conditions': matched,
                    'total_conditions': total,
                    'accuracy_score': score,
                    'unmatched_reasons': [],
                })
            else:
                unmatched_types.append({
                    'env_type_id': et['id'],
                    'env_type_name': et['name'],
                    'match_status': status,
                    'matched_conditions': matched,
                    'total_conditions': total,
                    'accuracy_score': score,
                    'unmatched_reasons': unmatched_reasons,
                })

        status_order = {'exact': 0, 'partial': 1, 'universal': 2}
        matched_types.sort(key=lambda r: (status_order.get(r['match_status'], 9),
                                          -r['matched_conditions']))

        params_by_type = {}
        for mt in matched_types:
            items = EnvParamModel.get_items_by_type(mt['env_type_id'])
            evaluated_items = []
            for it in items:
                item_copy = dict(it)
                if it.get('value_type') == 'conditional' and it.get('condition_expr'):
                    is_satisfied, eval_error = EnvParamService._evaluate_conditional_value(
                        it['condition_expr'], hardware_info)
                    if eval_error:
                        item_copy['evaluated_value'] = it.get('param_value')
                        item_copy['is_condition_satisfied'] = False
                        item_copy['eval_error'] = eval_error
                    else:
                        item_copy['evaluated_value'] = it.get('param_value') if is_satisfied else it.get('default_value')
                        item_copy['is_condition_satisfied'] = is_satisfied
                else:
                    item_copy['evaluated_value'] = it.get('param_value')
                    item_copy['is_condition_satisfied'] = None
                evaluated_items.append(item_copy)
            params_by_type[str(mt['env_type_id'])] = evaluated_items

        return {
            'hardware_info': hardware_info,
            'matched_types': matched_types,
            'unmatched_types': unmatched_types,
            'params_by_type': params_by_type,
        }

    @staticmethod
    def _infer_matching_rules(env_type_name):
        """从环境类型名称自动推断匹配规则

        返回: (match_rule_json: str | None, rule_description: str)
        """
        rules = []
        descriptions = []
        for pattern, field, operator, fixed_value in EnvParamService.RULE_PATTERNS:
            m = pattern.search(env_type_name)
            if m:
                if fixed_value is not None:
                    rules.append({'field': field, 'operator': operator, 'value': fixed_value})
                    desc_val = fixed_value
                else:
                    extracted = m.group(1) if m.groups() else None
                    if extracted is None:
                        continue
                    if field in ('cpu_cores', 'memory_gb'):
                        try:
                            extracted = int(extracted)
                        except ValueError:
                            continue
                    if field == 'nic_speed':
                        extracted = f'{extracted}GE'
                    rules.append({'field': field, 'operator': operator, 'value': extracted})
                    desc_val = extracted
                op_desc = {'=': '=', '>=': '≥', '>': '>', '<': '<', '<=': '≤'}.get(operator, operator)
                descriptions.append(f'{field}{op_desc}{desc_val}')

        if not rules:
            return None, '无条件匹配'

        rule_json = json.dumps(rules, ensure_ascii=False)
        rule_desc = ' 且 '.join(descriptions)
        return rule_json, rule_desc

    @staticmethod
    def _evaluate_condition(hw_value, operator, threshold):
        """评估单个匹配条件"""
        if hw_value is None:
            return False
        try:
            if operator == '=':
                return str(hw_value) == str(threshold)
            if operator == '>=':
                return float(hw_value) >= float(threshold)
            if operator == '<=':
                return float(hw_value) <= float(threshold)
            if operator == '>':
                return float(hw_value) > float(threshold)
            if operator == '<':
                return float(hw_value) < float(threshold)
        except (ValueError, TypeError):
            return False
        return False

    @staticmethod
    def _evaluate_conditional_value(condition_expr, hardware_info):
        """根据节点硬件信息求值条件取值表达式

        返回: (is_satisfied: bool, eval_error: str | None)
        """
        conditions = condition_expr.split('&')
        for cond in conditions:
            cond = cond.strip()
            if not cond:
                continue
            result, error = EnvParamService._evaluate_single_condition(cond, hardware_info)
            if error:
                return False, error
            if not result:
                return False, None
        return True, None

    @staticmethod
    def _evaluate_single_condition(cond, hardware_info):
        """求值单个条件

        支持格式:
          - "arm" → cpu_arch == aarch64
          - "cpu_core>=128" → cpu_cores >= 128
          - "内存大于300G" → memory_gb > 300
        """
        cond = cond.strip()

        if cond.lower() in ('arm', 'aarch64'):
            return (hardware_info.get('cpu_arch') == 'aarch64'), None

        if cond.lower() in ('x86', 'x86_64'):
            return (hardware_info.get('cpu_arch') == 'x86_64'), None

        m = re.match(r'^cpu_core\s*(>=|<=|>|<|=)\s*(\d+)$', cond, re.IGNORECASE)
        if m:
            op = m.group(1)
            val = int(m.group(2))
            hw = hardware_info.get('cpu_cores')
            if hw is None:
                return False, 'cpu_cores 信息缺失'
            return EnvParamService._evaluate_condition(hw, op, val), None

        m = re.match(r'^内存大于\s*(\d+)\s*G$', cond, re.IGNORECASE)
        if m:
            val = int(m.group(1))
            hw = hardware_info.get('memory_gb')
            if hw is None:
                return False, 'memory_gb 信息缺失'
            return EnvParamService._evaluate_condition(hw, '>', val), None

        return False, f'无法识别的条件: {cond}'

    # =========================
    # 跨环境对比
    # =========================

    @staticmethod
    def compare_env_types(type_ids):
        """跨环境类型参数对比"""
        if not type_ids or len(type_ids) < 2:
            return {'env_types': [], 'rows': []}

        all_items = EnvParamModel.get_items_for_comparison(type_ids)

        type_names = {}
        for it in all_items:
            if it['env_type_id'] not in type_names:
                type_names[it['env_type_id']] = it['env_type_name']

        ordered_type_ids = [tid for tid in type_ids if tid in type_names]
        env_type_names = [type_names[tid] for tid in ordered_type_ids]

        param_map = {}
        param_order = []
        for it in all_items:
            key = (it['category'], it['param_name'])
            if key not in param_map:
                param_map[key] = {'category': it['category'], 'param_name': it['param_name'], 'values': {}}
                param_order.append(key)
            param_map[key]['values'][it['env_type_id']] = it.get('param_value')

        rows = []
        for key in param_order:
            entry = param_map[key]
            values = [entry['values'].get(tid) for tid in ordered_type_ids]
            non_none = [v for v in values if v is not None]
            is_different = len(set(non_none)) > 1 if len(non_none) > 1 else False
            rows.append({
                'category': entry['category'],
                'param_name': entry['param_name'],
                'values': values,
                'is_different': is_different,
            })

        return {'env_types': env_type_names, 'rows': rows}
