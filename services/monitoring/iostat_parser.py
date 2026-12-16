"""
iostat 输出解析器

职责：
1. 解析 iostat -x 的文本输出为结构化数据
2. 动态列名兼容（新旧 sysstat 版本）
3. 不依赖任何硬编码列索引

输入：iostat -x -d 的文本输出（可能包含多个设备）
输出：[{device: str, metrics: dict}, ...] 每个设备一条

列名兼容表（依据 iostat(1) 官方 man page）：
  新版(sysstat>=12)  旧版(sysstat 10-11)  更旧版(sysstat<10)  说明
  rkB/s              rsec/s               Blk_read/s          读带宽
  wkB/s              wsec/s               Blk_wrtn/s          写带宽
  rMB/s              —                    —                   读带宽(MiB, 需 -m)
  wMB/s              —                    —                   写带宽(MiB, 需 -m)
  r_await            await                await               读延迟（旧版不区分读写）
  w_await            await                await               写延迟（旧版不区分读写）
  aqu-sz             avgqu-sz             avgqu-sz            队列深度
  areq-sz            avgrq-sz             avgrq-sz            平均请求大小
  %util              %util                %util               利用率
  rrqm/s             rrqm/s               rrqm/s              读合并
  wrqm/s             wrqm/s               wrqm/s              写合并

带宽单位转换：
  rkB/s / wkB/s / kB_read/s / kB_wrtn/s  → KiB/s, 直接使用
  rsec/s / wsec/s / Blk_read/s / Blk_wrtn/s → 扇区或块(512B), ×0.5 转 KiB/s
  rMB/s / wMB/s                          → MiB/s, ×1024 转 KiB/s
"""

import json
import re
from typing import List, Dict, Optional, Tuple


def parse_iostat_output(output: str, target_devices: Optional[List[str]] = None) -> List[Dict]:
    """
    解析 iostat -x -d 输出，返回每个设备的指标字典列表。

    Args:
        output: iostat 命令的 stdout
        target_devices: 只保留这些设备（None 表示全部）

    Returns:
        [
            {
                "device": "sdb",
                "source_device": "sdb",
                "r_iops": 3200.5,
                "w_iops": 1100.2,
                "r_bw_kbs": 12800.0,
                "w_bw_kbs": 4400.0,
                "r_await_ms": 0.45,     # 可能为 None（旧版 sysstat）
                "w_await_ms": 0.82,     # 可能为 None
                "await_ms": 0.63,       # 合并 await（始终有值）
                "aqu_sz": 1.2,
                "util_pct": 45.3,
                "tps": 4300.7,
                "raw_json": "{...}",    # 所有原始列
                "collector_status": "ok"
            }
        ]
    """
    lines = [ln for ln in output.strip().split('\n') if ln.strip()]
    header_cols = []

    # 找到最后一个 header 行和其后的数据行（-y 时只有一段，无 -y 时取最后一段）
    last_header_idx = -1
    for i, line in enumerate(lines):
        parts = line.split()
        if parts and parts[0].rstrip(':') == 'Device':
            last_header_idx = i

    if last_header_idx < 0:
        return []

    header_cols = [c.rstrip(':') for c in lines[last_header_idx].split()]
    col_idx = {name: i for i, name in enumerate(header_cols)}

    results = []
    for line in lines[last_header_idx + 1:]:
        parts = line.split()
        if not parts or parts[0].rstrip(':') == 'Device':
            break
        if len(parts) < len(header_cols):
            continue

        source_device = parts[0]
        # 去掉 /dev/ 前缀（如果有）
        device_name = source_device.replace('/dev/', '')

        if target_devices and device_name not in target_devices:
            continue

        def get_val(*candidates, default=None):
            for name in candidates:
                if name in col_idx:
                    idx = col_idx[name]
                    if idx < len(parts):
                        try:
                            return float(parts[idx])
                        except (ValueError, IndexError):
                            pass
            return default

        # 带宽兼容（依据 iostat(1) man page）：
        # 优先级：rkB/s > rMB/s > rsec/s > Blk_read/s > kB_read/s
        # rkB/s / kB_read/s  → KiB/s（直接使用）
        # rMB/s              → MiB/s（×1024 转 KiB/s）
        # rsec/s / Blk_read/s → 扇区或块 512B（×0.5 转 KiB/s）
        r_bw = get_val('rkB/s', 'kB_read/s')
        if r_bw is None:
            r_bw = get_val('rMB/s')
            if r_bw is not None:
                r_bw = r_bw * 1024  # MiB/s → KiB/s
        if r_bw is None:
            rsec = get_val('rsec/s', 'Blk_read/s')
            r_bw = rsec * 0.5 if rsec is not None else 0.0

        w_bw = get_val('wkB/s', 'kB_wrtn/s')
        if w_bw is None:
            w_bw = get_val('wMB/s')
            if w_bw is not None:
                w_bw = w_bw * 1024  # MiB/s → KiB/s
        if w_bw is None:
            wsec = get_val('wsec/s', 'Blk_wrtn/s')
            w_bw = wsec * 0.5 if wsec is not None else 0.0

        # await 兼容
        r_await = get_val('r_await')
        w_await = get_val('w_await')
        await_combined = get_val('await')

        # 如果没有分读写 await，退化到合并值
        if r_await is None and w_await is None and await_combined is not None:
            collector_status = 'degraded'  # 标记降级
        else:
            collector_status = 'ok'

        # 构建原始 JSON
        raw = {}
        for col_name, idx in col_idx.items():
            if col_name != 'Device' and idx < len(parts):
                try:
                    raw[col_name] = float(parts[idx])
                except ValueError:
                    raw[col_name] = parts[idx]

        r_iops_val = get_val('r/s')
        w_iops_val = get_val('w/s')
        tps_val = get_val('tps')
        if tps_val is None or tps_val == 0:
            tps_val = (r_iops_val or 0) + (w_iops_val or 0)

        # is_valid: 解析阶段判定，基于是否成功拿到关键列，不基于结果值
        # 关键列：r/s 或 w/s 至少有一个存在且非 None
        has_iops_cols = r_iops_val is not None or w_iops_val is not None
        has_bw_cols = r_bw is not None or w_bw is not None
        is_valid = has_iops_cols or has_bw_cols

        results.append({
            'device': device_name,
            'source_device': source_device,
            'r_iops': r_iops_val or 0.0,
            'w_iops': w_iops_val or 0.0,
            'r_bw_kbs': r_bw or 0.0,
            'w_bw_kbs': w_bw or 0.0,
            'r_await_ms': r_await,
            'w_await_ms': w_await,
            'await_ms': await_combined if await_combined is not None else None,
            'aqu_sz': get_val('aqu-sz', 'avgqu-sz') or 0.0,
            'util_pct': get_val('%util') or 0.0,
            'tps': tps_val,
            'is_valid': is_valid,
            'raw_json': json.dumps(raw),
            'collector_status': collector_status,
        })

    return results


def detect_iostat_capabilities(iostat_output: str, version_output: str = '') -> Dict:
    """
    探测 iostat 能力。

    Args:
        iostat_output: iostat -x 1 1 的输出（用于列名探测）
        version_output: iostat -V 的输出（用于版本号）

    Returns:
        {
            "available": True,
            "version": (12, 7),
            "supports_y": True,
            "has_r_await": True,
            "has_aqu_sz": True,     # vs avgqu-sz
            "has_rkb": True,        # vs rsec/s
            "columns": ["Device", "r/s", "w/s", ...]
        }
    """
    result = {
        'available': False,
        'version': (0, 0),
        'supports_y': False,
        'has_r_await': False,
        'has_aqu_sz': False,
        'has_rkb': False,
        'has_rsec': False,
        'has_blk_read': False,
        'has_rmb': False,
        'has_areq_sz': False,
        'columns': [],
    }

    if not iostat_output or not iostat_output.strip():
        return result

    result['available'] = True

    # 版本号
    m = re.search(r'(\d+)\.(\d+)', version_output)
    if m:
        result['version'] = (int(m.group(1)), int(m.group(2)))
        # sysstat >= 10.0 支持 -y
        result['supports_y'] = result['version'] >= (10, 0)

    # 列名
    for line in iostat_output.strip().split('\n'):
        parts = line.split()
        if parts and parts[0].rstrip(':') == 'Device':
            result['columns'] = [c.rstrip(':') for c in parts]
            break

    cols = result['columns']
    result['has_r_await'] = 'r_await' in cols
    result['has_aqu_sz'] = 'aqu-sz' in cols
    result['has_rkb'] = 'rkB/s' in cols
    result['has_rsec'] = 'rsec/s' in cols
    result['has_blk_read'] = 'Blk_read/s' in cols
    result['has_rmb'] = 'rMB/s' in cols
    result['has_areq_sz'] = 'areq-sz' in cols  # 新版 vs avgrq-sz

    return result
