# -*- coding: utf-8 -*-
"""
性能基线数据导入脚本

扫描 D:\性能数据 目录，将 xlsx 文件中的性能数据导入 baseline_* 表。

目录结构映射：
  顶层目录名 = category (EC/副本/单副本/SDI5.0/SDI5.1/sdi6.0/bcm等)
  第二层 = version (26.3.0/26.6.0等)
  第三层及更深 = env_name (920B+1823v100/AI大带宽/ROCE等)
  xlsx文件名也作为env_name的补充信息

支持的xlsx格式：
  1. Diskbench原始输出：首行含"测试用例"列
  2. 对比表格：首行含"modelName"列
  3. 混合格式：同一文件多个sheet，含环境信息sheet
"""
import os
import sys
import json
import math
import re

# 允许直接运行: python tools/import_baseline_data.py
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from openpyxl import load_workbook
from models.database import get_db_connection

# ========== 常量 ==========
DATA_ROOT = r'D:\性能数据'

# 需要跳过的sheet名
SKIP_SHEET_NAMES = {
    'WpsReserved_CellImgList',
    'Sheet1', 'Sheet2', 'Sheet3',
    '对比', '环境配置对比',
}

# 需要跳过的顶层目录（非分类目录）
SKIP_TOP_DIRS = {
    'hcs环境信息表',
    '性能报告',
    '数据库性能',
    '管控面性能测试',
    '机型性能测试',
}

# 分类名 -> 显示名 映射
CATEGORY_DISPLAY = {
    'EC': 'EC (纠删码)',
    '副本': '副本 (三副本)',
    '单副本': '单副本',
    'SDI5.0': 'SDI 5.0',
    'SDI5.1': 'SDI 5.1',
    'sdi6.0': 'SDI 6.0',
    'bcm': 'BCM',
}


def get_db():
    """获取数据库连接"""
    return get_db_connection()


def ensure_category(conn, name):
    """确保分类存在，返回id"""
    display = CATEGORY_DISPLAY.get(name, name)
    row = conn.execute(
        'SELECT id FROM baseline_categories WHERE name = ?', (name,)
    ).fetchone()
    if row:
        return row['id']
    cursor = conn.execute(
        'INSERT INTO baseline_categories (name, display_name) VALUES (?, ?)',
        (name, display)
    )
    return cursor.lastrowid


def ensure_version(conn, category_id, version):
    """确保版本存在，返回id"""
    row = conn.execute(
        'SELECT id FROM baseline_versions WHERE category_id = ? AND version = ?',
        (category_id, version)
    ).fetchone()
    if row:
        return row['id']
    cursor = conn.execute(
        'INSERT INTO baseline_versions (category_id, version) VALUES (?, ?)',
        (category_id, version)
    )
    return cursor.lastrowid


def ensure_environment(conn, version_id, env_name, source_file, env_info):
    """确保环境存在，返回id。如果已存在则更新env_info"""
    row = conn.execute(
        'SELECT id, env_info FROM baseline_environments WHERE version_id = ? AND env_name = ?',
        (version_id, env_name)
    ).fetchone()
    if row:
        # 如果有新的env_info，始终更新（支持重新导入覆盖）
        if env_info:
            conn.execute(
                'UPDATE baseline_environments SET env_info = ? WHERE id = ?',
                (env_info, row['id'])
            )
        return row['id']
    cursor = conn.execute(
        'INSERT INTO baseline_environments (version_id, env_name, source_file, env_info) VALUES (?, ?, ?, ?)',
        (version_id, env_name, source_file, env_info)
    )
    return cursor.lastrowid


def extract_version_from_dirname(dirname):
    """
    从目录名提取版本号。
    '26.3.0' -> '26.3.0'
    '24.3.0~24.3.2' -> '24.3.0' (取第一个)
    '831版本适配920b服务器(东莞HCC环境三副本池)' -> None
    """
    # 匹配 xx.x.x 格式的版本号
    m = re.match(r'^(\d+\.\d+\.\d+)', dirname)
    if m:
        return m.group(1)
    # 匹配 xx.x.x~xx.x.x 格式
    m = re.match(r'^(\d+\.\d+\.\d+)~', dirname)
    if m:
        return m.group(1)
    return None


def _empty_env_info():
    """返回5大类空结构"""
    return {
        'compute_hardware': {
            'cpu': '', 'kernel': '', 'nic_driver': '', 'nic_model': '',
            'nic_speed': '', 'nic_type': '', 'cpu_cores': '',
        },
        'compute_business': {
            'version': '', 'ip_list': [], 'vbs_config': {},
        },
        'storage_hardware': {
            'cpu': '', 'kernel': '', 'nic_driver': '', 'nic_model': '',
            'nic_speed': '', 'nic_type': '', 'cpu_cores': '',
            'disk_type': '', 'node_count': '',
        },
        'storage_business': {
            'version': '', 'ip_list': [], 'osd_config': {}, 'agent_config': {},
        },
        'storage_pool': {
            'pool_type': '', 'redundancy': '', 'network_type': '',
            'dif_format': '', 'baseline': '', 'remaining_capacity': '',
            'node_count': '', 'disks_per_node': '',
        },
    }


# 3列格式 key → storage_hardware 字段映射
_SH_KEY_MAP = {
    '网卡速率': 'nic_speed', '磁盘类型': 'disk_type', '网络类型': 'nic_type',
    '存储节点个数': 'node_count', '网卡': 'nic_model', '系统': 'kernel',
    '核号数量': 'cpu_cores',
}

# 3列格式 key → storage_pool 字段映射
_SP_KEY_MAP = {
    '配比': 'redundancy', '网络类型': 'network_type', 'dif格式': 'dif_format',
    '存储池类型': 'pool_type', '基线': 'baseline',
}

# 3列格式 key → compute_hardware 字段映射
_CH_KEY_MAP = {
    'CPU核数': 'cpu_cores', '系统': 'kernel',
}

# storage_pool 中需要忽略的 key（属于 storage_hardware 的重复字段）
_SP_IGNORE_KEYS = {'系统', '核号数量'}

# 2列格式关键词 → (大类, 字段) 映射（按优先级匹配）
_TWO_COL_KEYWORD_MAP = [
    (r'存储池配比|配比', 'storage_pool', 'redundancy'),
    (r'磁盘数量', 'storage_hardware', 'disks_per_node'),
    (r'磁盘类型', 'storage_hardware', 'disk_type'),
    (r'网卡类型', 'storage_hardware', 'nic_model'),
    (r'网卡速率', 'storage_hardware', 'nic_speed'),
    (r'网卡$', 'storage_hardware', 'nic_model'),
    (r'存储节点个数|节点个数', 'storage_hardware', 'node_count'),
    (r'存储节点', 'storage_hardware', 'nic_type'),
    (r'CPU核数|核数|核号', 'compute_hardware', 'cpu_cores'),
    (r'系统|内核', 'storage_hardware', 'kernel'),
    (r'存储池类型', 'storage_pool', 'pool_type'),
    (r'网络类型', 'storage_pool', 'network_type'),
    (r'dif格式', 'storage_pool', 'dif_format'),
    (r'基线', 'storage_pool', 'baseline'),
    (r'剩余容量|使用率', 'storage_pool', 'remaining_capacity'),
    (r'存储池节点', 'storage_pool', 'node_count'),
]


def parse_env_sheet(ws):
    """
    解析"环境"sheet，返回5大类结构的JSON字符串。
    支持3列格式（分类, key, value）和2列格式（key, value）。
    """
    env = _empty_env_info()

    # 读取所有行，保留原始列位置（不压缩None）
    all_rows = []
    for row in ws.iter_rows(min_row=1, values_only=True):
        row_list = list(row)
        # 检查是否全是 None 或 DISPIMG
        non_none = [v for v in row_list if v is not None]
        if not non_none:
            continue
        if all('DISPIMG' in str(v) for v in non_none):
            continue
        all_rows.append(row_list)

    if not all_rows:
        return None

    # 判断格式：3列 or 2列
    # 检查前几行是否有3列以上有值（注意第1列可能是None）
    max_cols = max(len(r) for r in all_rows[:10])
    has_3col = max_cols >= 3

    if has_3col:
        _parse_env_sheet_3col(all_rows, env)
    else:
        _parse_env_sheet_2col(all_rows, env)

    return json.dumps(env, ensure_ascii=False)


def _parse_env_sheet_3col(rows, env):
    """解析3列格式（分类, key, value），使用原始列位置"""
    current_section = None  # 'storage_hardware' / 'storage_pool' / 'compute_hardware'

    for row_list in rows:
        col1 = str(row_list[0]).strip() if row_list[0] is not None else ''
        key = str(row_list[1]).strip() if len(row_list) > 1 and row_list[1] is not None else ''
        value = str(row_list[2]).strip() if len(row_list) > 2 and row_list[2] is not None else ''

        # 跳过图片占位
        if 'DISPIMG' in key or 'DISPIMG' in value:
            continue
        # 跳过纯数字key
        if re.match(r'^\d+$', key):
            continue
        # 跳过测试用例名
        if re.match(r'^\d+k?_\d+R\d+W_', value):
            continue
        if not key:
            continue

        # 判断是否切换分类段
        if col1:
            if '存储节点' in col1:
                current_section = 'storage_hardware'
            elif '存储池' in col1:
                current_section = 'storage_pool'
            elif '计算节点' in col1:
                current_section = 'compute_hardware'

        # 按当前分类段映射
        if current_section == 'storage_hardware':
            if key in _SH_KEY_MAP:
                env['storage_hardware'][_SH_KEY_MAP[key]] = value
        elif current_section == 'storage_pool':
            if key in _SP_IGNORE_KEYS:
                # storage_pool 段中的 系统/核号数量 属于 storage_hardware
                if key == '系统':
                    env['storage_hardware']['kernel'] = value
                elif key == '核号数量':
                    env['storage_hardware']['cpu_cores'] = value
            elif key in _SP_KEY_MAP:
                env['storage_pool'][_SP_KEY_MAP[key]] = value
            else:
                env['storage_pool'][key] = value
        elif current_section == 'compute_hardware':
            if key in _CH_KEY_MAP:
                env['compute_hardware'][_CH_KEY_MAP[key]] = value


def _parse_env_sheet_2col(rows, env):
    """解析2列格式（key, value），使用原始列位置"""
    for row_list in rows:
        key = str(row_list[0]).strip() if row_list[0] is not None else ''
        value = str(row_list[1]).strip() if len(row_list) > 1 and row_list[1] is not None else ''
        if 'DISPIMG' in key or 'DISPIMG' in value:
            continue
        if re.match(r'^\d+$', key):
            continue
        if key:
            _apply_2col_mapping(key, value, env)


def _apply_2col_mapping(key, value, env):
    """2列格式关键词映射"""
    for pattern, category, field in _TWO_COL_KEYWORD_MAP:
        if re.search(pattern, key):
            env[category][field] = value
            return
    # 未匹配，存到 storage_hardware 作为额外字段
    env['storage_hardware'][key] = value


def parse_cfg_file(filepath):
    """解析 cfg 配置文件，返回 dict。格式：INI-like key=value，支持 [section]"""
    config = {}
    current_section = None
    try:
        with open(filepath, 'r', encoding='utf-8', errors='ignore') as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith('#'):
                    continue
                if line.startswith('[') and line.endswith(']'):
                    current_section = line[1:-1]
                    continue
                if '=' in line:
                    k, _, v = line.partition('=')
                    k = k.strip()
                    v = v.strip().strip('"')
                    if current_section:
                        config[f"{current_section}.{k}"] = v
                    else:
                        config[k] = v
    except Exception as e:
        print(f'    [WARN] 解析 cfg 文件失败 {filepath}: {e}')
    return config


def find_cfg_files(directory):
    """在目录及子目录中查找 cfg 配置文件，按类型分类返回"""
    cfg_files = {
        'vbs': [],
        'osd': [],
        'agent': [],
        'network': [],
        'other': [],
    }
    if not os.path.isdir(directory):
        return cfg_files
    for root, dirs, files in os.walk(directory):
        for f in files:
            filepath = os.path.join(root, f)
            if re.match(r'vbs_.*_conf\.cfg', f):
                cfg_files['vbs'].append(filepath)
            elif re.match(r'osd_.*_conf\.cfg', f):
                cfg_files['osd'].append(filepath)
            elif f == 'dsware_agent_conf':
                cfg_files['agent'].append(filepath)
            elif f == 'network.cfg':
                cfg_files['network'].append(filepath)
            elif f.endswith('.cfg'):
                cfg_files['other'].append(filepath)
    return cfg_files


def parse_env_txt_file(filepath):
    """解析 环境配置文件.txt，合并到5大类结构"""
    env = _empty_env_info()
    try:
        with open(filepath, 'r', encoding='utf-8', errors='ignore') as f:
            content = f.read()
    except Exception as e:
        print(f'    [WARN] 读取环境配置txt失败 {filepath}: {e}')
        return env

    # 逐行解析
    for line in content.split('\n'):
        line = line.strip()
        if not line:
            continue
        # 去掉行首数字序号如 "1：" "2："
        line = re.sub(r'^\d+[：:]\s*', '', line)

        if '存储节点' in line:
            # 提取 CPU 核数
            m = re.search(r'(\d+)\s*核', line)
            if m:
                env['storage_hardware']['cpu_cores'] = m.group(1)
            # 提取网卡信息
            m = re.search(r'(\d+)\*?(\d*GE|GE)', line)
            if m:
                env['storage_hardware']['nic_speed'] = m.group(0)
            # 提取网卡型号
            m = re.search(r'(CX\d+|1822|1823)', line)
            if m:
                env['storage_hardware']['nic_model'] = m.group(1)
            # 提取架构
            if 'arm' in line.lower():
                env['storage_hardware']['cpu'] = 'ARM'
            elif 'x86' in line.lower():
                env['storage_hardware']['cpu'] = 'x86'
        elif '网络类型' in line:
            val = re.sub(r'^网络类型[：:]\s*', '', line)
            env['storage_pool']['network_type'] = val
        elif '存储池使用率' in line:
            m = re.search(r'(\d+)%', line)
            if m:
                env['storage_pool']['remaining_capacity'] = f'{100 - int(m.group(1))}%'
        elif '存储池类型' in line or '配比' in line:
            val = re.sub(r'^存储池类型[：:]\s*', '', line)
            env['storage_pool']['redundancy'] = val
    return env


def merge_env_info(base, extra):
    """
    合并两个5大类结构。extra 的非空值补充到 base 中。
    嵌套 dict (vbs_config/osd_config/agent_config) 直接合并。
    ip_list (数组) 追加去重合并。
    """
    for category in base:
        if category not in extra:
            continue
        for field, value in extra[category].items():
            if isinstance(value, dict):
                # 嵌套 dict 直接合并
                if field not in base[category] or not isinstance(base[category][field], dict):
                    base[category][field] = {}
                base[category][field].update(value)
            elif isinstance(value, list):
                # ip_list 等数组字段：追加去重
                if field not in base[category] or not isinstance(base[category].get(field), list):
                    base[category][field] = []
                for item in value:
                    if item and item not in base[category][field]:
                        base[category][field].append(item)
            elif value and not base[category].get(field):
                base[category][field] = value
    return base


def find_column(headers, *keywords):
    """
    在表头中查找匹配关键词的列索引。
    大小写不敏感，包含关键词即可。
    返回 (col_index, col_name) 或 None。
    """
    for kw in keywords:
        for i, h in enumerate(headers):
            if h is None:
                continue
            h_lower = str(h).lower().strip()
            if kw.lower() in h_lower:
                return (i, str(h).strip())
    return None


def is_perf_data_sheet(headers):
    """判断表头是否属于性能数据sheet"""
    headers_str = ' '.join(str(h) for h in headers if h is not None).lower()
    # 必须包含测试用例/modelName 和 至少一个性能指标
    has_test_case = any(kw in headers_str for kw in ['测试用例', 'modelname', 'model_name'])
    has_metric = any(kw in headers_str for kw in ['iops', '带宽', 'bw', '时延', 'lat'])
    return has_test_case and has_metric


def is_env_sheet(sheet_name, headers):
    """判断是否为环境信息sheet"""
    env_keywords = ['环境', '环境信息', '节点配置']
    return any(kw in sheet_name for kw in env_keywords)


def classify_perf_level(sheet_name, test_case):
    """根据 sheet_name 和 test_case 自动分类性能层级
    
    分类规则：
    - 存储池：2VM 及以上
    - 单节点：1VM + 5VOL 及以上
    - 单卷：1VM + 1VOL，或无 VM/VOL 信息（默认）
    """
    # 1. 从 test_case 提取 VM 数和 VOL 数
    if test_case:
        vm_match = re.search(r'(\d+)VM', test_case)
        vol_match = re.search(r'(\d+)VOL', test_case)
        if vm_match:
            vm_count = int(vm_match.group(1))
            if vm_count >= 2:
                return '存储池'
            if vol_match:
                vol_count = int(vol_match.group(1))
                if vol_count >= 5:
                    return '单节点'
            return '单卷'
    # 2. 再看 sheet_name
    if sheet_name:
        sn = sheet_name.lower()
        if any(kw in sn for kw in ['存储池', 'mulvbsmulvol', 'mulvbs']):
            return '存储池'
        if any(kw in sn for kw in ['单节点', 'singlevbsmulvol']):
            return '单节点'
        if any(kw in sn for kw in ['单卷', 'singlevbssinglevol', 'singlevbssingleevol']):
            return '单卷'
    # 3. 默认
    return '单卷'


def parse_perf_sheet(ws, sheet_name):
    """
    解析性能数据sheet，返回数据行列表。
    每行是一个 dict，包含 test_case, iops, bw_mbs, lat_ms 等字段。
    """
    rows_iter = ws.iter_rows(values_only=True)
    
    # 找到表头行（含"测试用例"或"modelName"的行）
    headers = None
    header_row_idx = 0
    for row_idx, row in enumerate(rows_iter):
        row_list = list(row)
        row_str = ' '.join(str(v) for v in row_list if v is not None).lower()
        if any(kw in row_str for kw in ['测试用例', 'modelname', 'model_name']):
            headers = row_list
            header_row_idx = row_idx
            break
        # 最多检查前5行
        if row_idx >= 5:
            return []
    
    if headers is None:
        return []
    
    # 列映射
    col_test_case = find_column(headers, '测试用例', 'modelname', 'model_name')
    col_iops = find_column(headers, 'IOPS', 'iops')
    col_bw = find_column(headers, '带宽', 'bw')
    col_lat = find_column(headers, '平均时延', 'lat')  # 平均时延优先
    col_lat_90 = find_column(headers, '90%时延')
    col_lat_99 = find_column(headers, '99%时延')
    col_lat_max = find_column(headers, '最大时延')
    col_iodepth = find_column(headers, 'iodepth')
    col_stability = find_column(headers, '稳定性')
    col_jitter = find_column(headers, '波动率')
    col_lat_stddev = find_column(headers, '均方差时延')
    col_read_iops = find_column(headers, 'Read_IOPS', 'read_iops', '读IOPS')
    col_read_bw = find_column(headers, 'Read_BW', 'read_bw', '读带宽', '读BW')
    col_write_iops = find_column(headers, 'Write_IOPS', 'write_iops', '写IOPS')
    col_write_bw = find_column(headers, 'Write_BW', 'write_bw', '写带宽', '写BW')
    col_lat_p9999 = find_column(headers, 'P99.99', 'p9999', '99.99%时延', 'Lat_p9999')
    
    # 检查是否为对比格式（含两个版本的数据列）
    # 对比格式的特征：表头行上方有版本号行，且数据列成对出现
    is_compare_format = False
    # 检查是否有 "对比" 列
    col_compare = find_column(headers, '对比')
    if col_compare and col_test_case:
        # 简单检测：如果有"对比"列，说明是对比格式
        # 我们需要提取的是当前版本数据（第一个 iops/bw/lat 列组）
        is_compare_format = True
    
    # 收集已映射的列索引，用于 extra_data
    mapped_indices = set()
    for col in [col_test_case, col_iops, col_bw, col_lat, col_lat_90, col_lat_99,
                col_lat_max, col_iodepth, col_stability, col_jitter, col_lat_stddev,
                col_read_iops, col_read_bw, col_write_iops, col_write_bw, col_lat_p9999]:
        if col:
            mapped_indices.add(col[0])
    
    results = []
    for row in rows_iter:
        row_list = list(row)
        if len(row_list) == 0:
            continue
        
        # 获取测试用例名
        if not col_test_case:
            continue
        test_case = row_list[col_test_case[0]] if col_test_case[0] < len(row_list) else None
        if test_case is None:
            continue
        test_case = str(test_case).strip()
        if not test_case or test_case in ('测试用例', 'modelName', 'model_name'):
            continue
        # 规范化 test_case：R/W 比例 ×10，无 VM/VOL 前缀补 1VM_1VOL_
        test_case = re.sub(r'(?<!\d)10R0W(?!\d)', '100R0W', test_case)
        test_case = re.sub(r'(?<!\d)0R10W(?!\d)', '0R100W', test_case)
        test_case = re.sub(r'(?<!\d)7R3W(?!\d)', '70R30W', test_case)
        if not re.match(r'\d+VM_\d+VOL_', test_case):
            test_case = '1VM_1VOL_' + test_case
        # 跳过汇总行
        if '汇总' in test_case or '合计' in test_case or '平均' in test_case:
            continue
        
        def safe_float(idx):
            if idx is None or idx >= len(row_list):
                return None
            v = row_list[idx]
            if v is None:
                return None
            try:
                f = float(v)
                if math.isnan(f) or math.isinf(f):
                    return None
                return f
            except (ValueError, TypeError):
                return None
        
        def safe_int(idx):
            v = safe_float(idx)
            if v is not None:
                return int(v)
            return None
        
        iops = safe_float(col_iops[0]) if col_iops else None
        bw = safe_float(col_bw[0]) if col_bw else None
        lat = safe_float(col_lat[0]) if col_lat else None
        lat_90 = safe_float(col_lat_90[0]) if col_lat_90 else None
        lat_99 = safe_float(col_lat_99[0]) if col_lat_99 else None
        lat_max = safe_float(col_lat_max[0]) if col_lat_max else None
        iodepth = safe_int(col_iodepth[0]) if col_iodepth else None
        stability = safe_float(col_stability[0]) if col_stability else None
        jitter = safe_float(col_jitter[0]) if col_jitter else None
        lat_stddev = safe_float(col_lat_stddev[0]) if col_lat_stddev else None
        read_iops = safe_float(col_read_iops[0]) if col_read_iops else None
        read_bw = safe_float(col_read_bw[0]) if col_read_bw else None
        write_iops = safe_float(col_write_iops[0]) if col_write_iops else None
        write_bw = safe_float(col_write_bw[0]) if col_write_bw else None
        lat_p9999 = safe_float(col_lat_p9999[0]) if col_lat_p9999 else None
        
        # 如果没有iops和bw，跳过（可能是空行或标题行）
        if iops is None and bw is None and lat is None:
            continue
        
        # 收集额外数据（资源列等）
        extra = {}
        for i, h in enumerate(headers):
            if h is not None and i not in mapped_indices and i < len(row_list):
                val = row_list[i]
                if val is not None and str(val).strip():
                    extra[str(h).strip()] = val
        extra_data = json.dumps(extra, ensure_ascii=False, default=str) if extra else None
        
        results.append({
            'sheet_name': sheet_name,
            'test_case': test_case,
            'iops': iops,
            'bw_mbs': bw,
            'lat_ms': lat,
            'lat_90_ms': lat_90,
            'lat_99_ms': lat_99,
            'lat_max_ms': lat_max,
            'iodepth': iodepth,
            'stability': stability,
            'jitter_rate': jitter,
            'lat_stddev_ms': lat_stddev,
            'extra_data': extra_data,
            'read_iops': read_iops,
            'read_bw_mbs': read_bw,
            'write_iops': write_iops,
            'write_bw_mbs': write_bw,
            'lat_p9999_ms': lat_p9999,
            'perf_level': classify_perf_level(sheet_name, test_case),
        })
    
    return results


def _augment_env_from_cfg(env_dict, xlsx_dir):
    """从 xlsx 所在目录及子目录查找 cfg/txt 文件，补充 env_info 5大类结构"""
    cfg_files = find_cfg_files(xlsx_dir)

    # 解析 vbs config → compute_business.vbs_config
    for fp in cfg_files['vbs']:
        vbs_cfg = parse_cfg_file(fp)
        if vbs_cfg:
            env_dict['compute_business']['vbs_config'].update(vbs_cfg)
            # 从文件名提取 VBS IP: vbs_{ip}_conf.cfg
            m = re.search(r'vbs_(.+)_conf\.cfg', os.path.basename(fp))
            if m and m.group(1) not in env_dict['compute_business'].get('ip_list', []):
                if 'ip_list' not in env_dict['compute_business']:
                    env_dict['compute_business']['ip_list'] = []
                env_dict['compute_business']['ip_list'].append(m.group(1))

    # 解析 osd config → storage_business.osd_config
    for fp in cfg_files['osd']:
        osd_cfg = parse_cfg_file(fp)
        if osd_cfg:
            env_dict['storage_business']['osd_config'].update(osd_cfg)
            # 从 osd 配置提取存储节点 IP
            for k, v in osd_cfg.items():
                if 'g_local_storage_ip' in k:
                    ip_val = v.split('@')[0]
                    if 'ip_list' not in env_dict['storage_business']:
                        env_dict['storage_business']['ip_list'] = []
                    if ip_val not in env_dict['storage_business']['ip_list']:
                        env_dict['storage_business']['ip_list'].append(ip_val)

    # 解析 dsware_agent_conf → storage_business.agent_config
    for fp in cfg_files['agent']:
        agent_cfg = parse_cfg_file(fp)
        if agent_cfg:
            env_dict['storage_business']['agent_config'].update(agent_cfg)

    # 解析 network.cfg → 补充 network_type/nic_driver 等
    for fp in cfg_files['network']:
        net_cfg = parse_cfg_file(fp)
        if net_cfg:
            network_type = net_cfg.get('network_type', '')
            if network_type:
                env_dict['storage_pool']['network_type'] = network_type
                env_dict['storage_hardware']['nic_type'] = network_type
                env_dict['compute_hardware']['nic_type'] = network_type
            # 可选：提取更多信息
            net_name = net_cfg.get('network_name', '')
            if net_name:
                if not env_dict['storage_hardware'].get('nic_driver'):
                    env_dict['storage_hardware']['nic_driver'] = net_name

    # 查找 环境配置文件.txt
    for root, dirs, files in os.walk(xlsx_dir):
        for f in files:
            if f.startswith('环境配置文件') and f.endswith('.txt'):
                txt_env = parse_env_txt_file(os.path.join(root, f))
                merge_env_info(env_dict, txt_env)
                break  # 只取第一个


def process_xlsx(filepath, category_id, version_id, env_path_hint):
    """
    处理单个xlsx文件，返回 (env_id, perf_data_list)
    """
    filename = os.path.basename(filepath)
    
    try:
        wb = load_workbook(filepath, read_only=True, data_only=True)
    except Exception as e:
        print(f'  [ERROR] 无法打开文件 {filename}: {e}')
        return None, []
    
    # 构建env_name：目录路径提示 + 文件名（去掉.xlsx）
    file_basename = os.path.splitext(filename)[0]
    if env_path_hint:
        env_name = f'{env_path_hint}/{file_basename}'
    else:
        env_name = file_basename
    
    # 限制env_name长度
    if len(env_name) > 200:
        env_name = file_basename
    
    env_info_json = None
    perf_data_list = []
    
    for sn in wb.sheetnames:
        # 跳过非数据sheet
        if sn in SKIP_SHEET_NAMES:
            continue
        if 'DISPIMG' in sn:
            continue
        
        ws = wb[sn]
        
        # 读取前几行判断sheet类型
        preview_rows = list(ws.iter_rows(max_row=5, values_only=True))
        if not preview_rows:
            continue
        
        first_row = preview_rows[0]
        first_row_str = ' '.join(str(v) for v in first_row if v is not None)
        
        # 如果整行都是DISPIMG，跳过（图片sheet）
        if all(v is None or 'DISPIMG' in str(v) for v in first_row):
            continue
        
        # 环境信息sheet
        if is_env_sheet(sn, first_row):
            env_info_json = parse_env_sheet(ws)
            continue
        
        # 找到表头行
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
        
        # 解析性能数据
        rows = parse_perf_sheet(ws, sn)
        perf_data_list.extend(rows)
    
    wb.close()
    
    if not perf_data_list and not env_info_json:
        return None, []
    
    # 从 cfg/txt 文件补充环境信息
    if env_info_json:
        try:
            env_dict = json.loads(env_info_json)
        except Exception:
            env_dict = _empty_env_info()
    else:
        env_dict = _empty_env_info()
        env_info_json = json.dumps(env_dict, ensure_ascii=False)
    
    xlsx_dir = os.path.dirname(filepath)
    _augment_env_from_cfg(env_dict, xlsx_dir)
    env_info_json = json.dumps(env_dict, ensure_ascii=False)
    
    # 创建环境记录
    conn = get_db()
    try:
        env_id = ensure_environment(conn, version_id, env_name, filename, env_info_json)
        conn.commit()
    finally:
        conn.close()
    
    return env_id, perf_data_list


def insert_perf_data(env_id, perf_data_list):
    """批量插入性能数据"""
    if not perf_data_list:
        return 0
    
    conn = get_db()
    try:
        # 先清除该环境的旧数据（支持重新导入）
        conn.execute('DELETE FROM baseline_perf_data WHERE env_id = ?', (env_id,))
        
        count = 0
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
            count += 1
        
        conn.commit()
        return count
    finally:
        conn.close()


def build_env_path_hint(rel_path_parts, start_from=2):
    """
    从相对路径部分构建env_path_hint。
    start_from=2 表示从第3层开始（跳过 category 和 version）。
    """
    parts = rel_path_parts[start_from:]
    if not parts:
        return ''
    # 去掉最后的文件名，只保留目录路径
    if parts and parts[-1].endswith('.xlsx'):
        parts = parts[:-1]
    return '/'.join(parts)


def scan_and_import():
    """扫描目录并导入所有数据"""
    conn = get_db()
    
    # 清空旧数据，支持重新导入
    print('正在清空旧数据...')
    conn.execute('DELETE FROM baseline_perf_data')
    conn.execute('DELETE FROM baseline_environments')
    conn.execute('DELETE FROM baseline_versions')
    conn.execute('DELETE FROM baseline_categories')
    conn.commit()
    print('旧数据已清空')
    
    total_files = 0
    total_rows = 0
    skipped_files = 0
    error_files = 0
    
    # 遍历顶层目录
    for category_name in sorted(os.listdir(DATA_ROOT)):
        category_path = os.path.join(DATA_ROOT, category_name)
        if not os.path.isdir(category_path):
            continue
        if category_name in SKIP_TOP_DIRS:
            print(f'[SKIP] 分类: {category_name} (在跳过列表中)')
            continue
        
        print(f'\n=== 分类: {category_name} ===')
        category_id = ensure_category(conn, category_name)
        conn.commit()
        
        # 递归遍历该分类下的所有xlsx文件
        for root, dirs, files in os.walk(category_path):
            # 计算相对路径
            rel_path = os.path.relpath(root, DATA_ROOT)
            rel_parts = rel_path.replace('\\', '/').split('/')
            
            # 提取版本号（从第二层目录名）
            version = None
            if len(rel_parts) >= 2:
                version = extract_version_from_dirname(rel_parts[1])
            
            # 如果第二层没有版本号，尝试从更深层或文件名提取
            if version is None and len(rel_parts) >= 3:
                for part in rel_parts[2:]:
                    v = extract_version_from_dirname(part)
                    if v:
                        version = v
                        break
            
            # 如果仍无版本号，尝试从xlsx文件名提取
            if version is None:
                for f in files:
                    if f.endswith('.xlsx') and not f.startswith('~'):
                        v = extract_version_from_dirname(os.path.splitext(f)[0])
                        if v:
                            version = v
                            break
            
            if version is None:
                # 没有版本号的目录，用目录名作为版本
                version = rel_parts[1] if len(rel_parts) >= 2 else 'unknown'
            
            version_id = ensure_version(conn, category_id, version)
            conn.commit()
            
            # 构建环境路径提示
            env_hint = build_env_path_hint(rel_parts)
            
            for filename in sorted(files):
                if not filename.endswith('.xlsx'):
                    continue
                if filename.startswith('~'):
                    continue
                if '空白' in filename:
                    skipped_files += 1
                    continue
                
                filepath = os.path.join(root, filename)
                total_files += 1
                
                try:
                    env_id, perf_data = process_xlsx(
                        filepath, category_id, version_id, env_hint
                    )
                    
                    if env_id and perf_data:
                        count = insert_perf_data(env_id, perf_data)
                        total_rows += count
                        print(f'  ✅ {filename}: {count} 条数据')
                    elif env_id:
                        print(f'  ⚠️  {filename}: 只有环境信息，无性能数据')
                    else:
                        skipped_files += 1
                        print(f'  ⏭️  {filename}: 无可导入数据')
                except Exception as e:
                    error_files += 1
                    print(f'  ❌ {filename}: 导入失败 - {e}')
    
    conn.close()
    
    print(f'\n{"="*60}')
    print(f'导入完成！')
    print(f'  处理文件: {total_files}')
    print(f'  成功导入: {total_rows} 条性能数据')
    print(f'  跳过文件: {skipped_files}')
    print(f'  失败文件: {error_files}')
    
    # 打印统计
    conn = get_db()
    def _count(table):
        r = conn.execute(f'SELECT COUNT(*) as cnt FROM {table}').fetchone()
        return r['cnt'] if isinstance(r, dict) else r[0]
    cats = _count('baseline_categories')
    vers = _count('baseline_versions')
    envs = _count('baseline_environments')
    rows = _count('baseline_perf_data')
    print(f'\n数据库统计:')
    print(f'  分类: {cats}')
    print(f'  版本: {vers}')
    print(f'  环境: {envs}')
    print(f'  性能数据: {rows} 条')
    
    # 列出各分类数据量
    print(f'\n各分类数据量:')
    cat_rows = conn.execute('''
        SELECT c.name, COUNT(p.id) as cnt
        FROM baseline_categories c
        LEFT JOIN baseline_versions v ON v.category_id = c.id
        LEFT JOIN baseline_environments e ON e.version_id = v.id
        LEFT JOIN baseline_perf_data p ON p.env_id = e.id
        GROUP BY c.id
        ORDER BY cnt DESC
    ''').fetchall()
    for r in cat_rows:
        name = r['name'] if isinstance(r, dict) else r[0]
        cnt = r['cnt'] if isinstance(r, dict) else r[1]
        print(f'  {name}: {cnt} 条')
    conn.close()


if __name__ == '__main__':
    scan_and_import()
