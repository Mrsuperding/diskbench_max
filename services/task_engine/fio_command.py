# -*- coding: utf-8 -*-
"""
FIO 命令构建模块

封装 FIO jobfile 生成、命令行格式化、runner.sh 脚本构建等纯函数逻辑。
从 orchestrator.py 拆出，TaskEngine 保留实例方法作为转发以保持向后兼容。
"""
from services.fio.config import FIO_HIST_COARSENESS


def generate_jobfile(scenario, devices, per_job_reporting=False):
    """生成 FIO job file 内容

    Args:
        scenario: 场景配置
        devices: 设备列表
        per_job_reporting: True 时去掉 group_reporting，每个 job 输出独立结果（多设备合并 FIO 场景）

    Returns:
        job file 字符串
    """
    lines = []

    lines.append('[global]')
    lines.append(f'bs={scenario["bs"]}')
    rw_value = scenario["rw"]
    if ',' in rw_value:
        raise ValueError(
            f'FIO rw 参数不能包含逗号（多值应通过矩阵展开为独立子任务）: {rw_value}'
        )
    lines.append(f'rw={rw_value}')
    # 读写比（仅 randrw/rw 生效）
    if scenario["rw"] in ('randrw', 'rw', 'readwrite'):
        rwmixread = scenario.get('rwmixread', 70) or 70
        lines.append(f'rwmixread={rwmixread}')
    lines.append(f'iodepth={scenario["iodepth"]}')
    lines.append(f'numjobs={scenario.get("numjobs") or 1}')
    runtime_val = int(scenario["runtime"] or 0)
    lines.append(f'runtime={runtime_val}')
    # time_based: 始终启用（确保 FIO 按 runtime 退出）
    lines.append('time_based=1')
    # size: 用户可自定义（如 10G、50%），默认不设置（FIO 默认用整个磁盘）
    # 注意：size=100% + time_based=1 会导致 FIO 在 size 写完后继续运行到 runtime
    # 但如果 size 在 runtime 内写不完，FIO 会一直运行直到写完 size
    # 所以 time_based=1 时不设置 size，让 FIO 按 runtime 运行
    size = scenario.get('size') or ''
    if size:
        lines.append(f'size={size}')
    lines.append(f'ioengine={scenario.get("ioengine", "libaio")}')
    # direct: 从场景/子任务读取，0=缓冲IO，1=直接IO（默认启用）
    direct = scenario.get('direct') if scenario.get('direct') is not None else 1
    lines.append(f'direct={direct}')
    # offset: 用户可自定义偏移量（如 1G），默认不写
    offset = scenario.get('offset') or ''
    if offset:
        lines.append(f'offset={offset}')
    lines.append('invalidate=1')
    if not per_job_reporting:
        lines.append('group_reporting')
    if scenario.get('extra_opts'):
        for opt in scenario['extra_opts'].split():
            clean_opt = opt.lstrip('-')
            if clean_opt:
                lines.append(clean_opt)
    lines.append('')

    for i, device in enumerate(devices):
        lines.append(f'[job{i+1}]')
        lines.append(f'filename={device}')
        lines.append('')

    return '\n'.join(lines)


def format_fio_command(jobfile_content, fio_path='fio', extra_flags=''):
    """将 jobfile 内容转换为可读的 fio 命令行格式，用于日志输出

    Args:
        jobfile_content: generate_jobfile 返回的 jobfile 字符串
        fio_path: fio 二进制路径
        extra_flags: 额外的命令行参数（如 --status-interval=5）

    Returns:
        可读的命令字符串，如: fio --bs=4k --rw=randread --direct=1 ...
    """
    params = []
    devices = []
    for line in jobfile_content.strip().split('\n'):
        line = line.strip()
        if not line or line.startswith('['):
            continue
        if '=' in line:
            key, val = line.split('=', 1)
            key = key.strip()
            val = val.strip()
            if key == 'filename':
                devices.append(val)
            else:
                params.append((key, val))
        else:
            # 无值的参数（如 group_reporting）
            params.append((line, None))

    # 构建命令行
    parts = [fio_path]
    for key, val in params:
        if val is None:
            parts.append(f'--{key}')
        else:
            parts.append(f'--{key}={val}')

    # 设备
    for dev in devices:
        parts.append(f'--filename={dev}')

    if extra_flags:
        parts.append(extra_flags)

    return ' '.join(parts)


def build_runner_script(fio_path, jobfile_path, subtask_dir, is_v3,
                        done_file, rc_file, log_file, interval_file,
                        json_file, stderr_file, status_file, pid_file,
                        iostat_devices=None, iostat_log=None):
    """生成 runner.sh bash 脚本内容（统一 4 种变体）

    v3 模式：iostat 先于 FIO 启动（trap EXIT kill）+ JSON output + status-interval
            + hist logs + manifest.json + awk 提取 + log 合并 + tar 预打包
            + 精确时间戳（fio_start_ts/fio_end_ts/done_ts）
    v2 模式：iostat + status-interval=1 + lat_log only

    runner.sh 自包含 iostat 启停，平台无需单独启动 iostat。
    FIO 结束后在远端预打包 tar，平台发现 done 后只需一次 SFTP 拉取。

    Args:
        fio_path: FIO 二进制路径
        jobfile_path: job.fio 路径
        subtask_dir: 子任务目录（用于 log 前缀路径）
        is_v3: 是否为 FIO 3.x 模式
        done_file, rc_file, log_file, interval_file, json_file,
        stderr_file, status_file, pid_file: 各文件路径
        iostat_devices: iostat 监控设备列表（如 ['sdb', 'sdc']）
        iostat_log: iostat 日志路径

    Returns:
        str: runner.sh 脚本内容
    """
    if is_v3:
        coarseness = FIO_HIST_COARSENESS
        # iostat 启动/停止（trap EXIT 确保清理）
        iostat_block = ''
        if iostat_devices and iostat_log:
            dev_str = ' '.join(iostat_devices)
            iostat_block = f"""
# === iostat 先于 FIO 启动，消除前几秒数据缺口 ===
IOSTAT_BIN=$(which iostat 2>/dev/null || echo /usr/bin/iostat)
$IOSTAT_BIN -x -y -d {dev_str} 1 > "{iostat_log}" 2>/dev/null &
IOSTAT_PID=$!
echo "$(date '+%F %T') iostat started, pid=$IOSTAT_PID" >> "{log_file}"
trap 'kill $IOSTAT_PID 2>/dev/null; true' EXIT
"""
        runner_content = f'''#!/bin/bash
set -o pipefail
rm -f "{done_file}" "{done_file}.tmp" "{rc_file}" "{log_file}" "{interval_file}" "{json_file}" "{stderr_file}" "{status_file}" "{pid_file}" "{subtask_dir}/started"
echo "$(date '+%F %T') runner start, pid=$$" > "{log_file}"
{iostat_block}
# === FIO 启动 ===
echo "$(date +%s.%N)" > "{subtask_dir}/fio_start_ts"
{fio_path} "{jobfile_path}" \\
    --output-format=json \\
    --status-interval=1 \\
    --write_iops_log="{subtask_dir}/fio_log" \\
    --write_lat_log="{subtask_dir}/fio_log" \\
    --write_bw_log="{subtask_dir}/fio_log" \\
    --write_hist_log="{subtask_dir}/fio_log" \\
    --log_hist_msec=1000 \\
    --log_hist_coarseness={coarseness} \\
    --log_avg_msec=1000 \\
    --log_window_value=both \\
    > "{status_file}" 2>"{stderr_file}" &
fio_pid=$!
echo "$(date '+%F %T') fio started, pid=$fio_pid" >> "{log_file}"
echo "$fio_pid" > "{pid_file}"
touch "{subtask_dir}/started"

# === SIGTERM trap: 收到信号时 kill FIO + 运行后处理 ===
# 背景：pkill -15 杀 runner.sh 时，FIO 会变孤儿继续运行（log 不 flush）。
# trap 确保 runner.sh 收到 SIGTERM 后：kill FIO → 等 FIO 退出 → 运行后处理。
_term() {{
    echo "$(date '+%F %T') received SIGTERM, killing FIO pid=$fio_pid" >> "{log_file}"
    kill -15 $fio_pid 2>/dev/null
    # 等待 FIO 退出（最多 30 秒），让 FIO flush 所有 log 文件和 JSON 汇总
    for _i in $(seq 1 30); do
        kill -0 $fio_pid 2>/dev/null || break
        sleep 1
    done
    # FIO 仍在运行则 SIGKILL
    if kill -0 $fio_pid 2>/dev/null; then
        echo "$(date '+%F %T') FIO still running after 30s, SIGKILL" >> "{log_file}"
        kill -9 $fio_pid 2>/dev/null
    fi
    wait $fio_pid 2>/dev/null
}}
trap '_term' SIGTERM

wait "$fio_pid" 2>/dev/null
rc=$?
trap - SIGTERM  # 清除 trap，后处理不再需要

echo "$(date +%s.%N)" > "{subtask_dir}/fio_end_ts"
# Write manifest for parser/collector (single source of truth)
cat > "{subtask_dir}/manifest.json" << MANIFEST_EOF
{{"fio_version": "$({fio_path} --version)", "log_window_value": "both", "log_avg_msec": 1000, "log_hist_msec": 1000, "log_hist_coarseness": {coarseness}, "parser_version": "fio_v3_log"}}
MANIFEST_EOF
echo "$rc" > "{rc_file}"
echo "$(date '+%F %T') fio done, rc=$rc" >> "{log_file}"
# 合并多 job log 文件为单文件（numjobs>1 时 FIO 生成 .1.log ~ .N.log）
for _prefix in iops clat bw hist; do
    _files=$(ls "{subtask_dir}"/fio_log_${{_prefix}}.*.log 2>/dev/null | sort -t. -k2 -n)
    _count=$(echo "$_files" | grep -c . 2>/dev/null || echo 0)
    if [ "$_count" -gt 1 ]; then
        _merged=$(mktemp)
        cat $_files > "$_merged" 2>/dev/null || true
        rm -f $_files 2>/dev/null || true
        mv "$_merged" "{subtask_dir}/fio_log_${{_prefix}}.1.log" 2>/dev/null || true
    fi
done
# 从 status_interval.log 提取最后一个 JSON 块到 fio_json.txt
awk 'BEGIN{{found=0}} /^\\{{/{{found=1; block=""}} found{{block=block "\\n" $0}} /^\\}}/ && found{{last=block; found=0}} END{{print last}}' "{status_file}" > "{json_file}" 2>/dev/null || true
# === 远端预打包 tar（平台发现 done 后只需一次 SFTP 拉取）===
tar czf "{subtask_dir}/_collect.tar.gz" -C "{subtask_dir}" \\
    fio_log_iops.1.log fio_log_clat.1.log fio_log_bw.1.log fio_log_clat_hist.1.log \\
    fio_json.txt manifest.json 2>/dev/null || true
sync
echo "$(date +%s.%N)" > "{subtask_dir}/done_ts"
touch "{done_file}.tmp"
mv "{done_file}.tmp" "{done_file}"
exit "$rc"
'''
    else:
        iostat_block = ''
        if iostat_devices and iostat_log:
            dev_str = ' '.join(iostat_devices)
            iostat_block = f"""
IOSTAT_BIN=$(which iostat 2>/dev/null || echo /usr/bin/iostat)
$IOSTAT_BIN -x -y -d {dev_str} 1 > "{iostat_log}" 2>/dev/null &
IOSTAT_PID=$!
trap 'kill $IOSTAT_PID 2>/dev/null; true' EXIT
"""
        runner_content = f'''#!/bin/bash
rm -f "{done_file}" "{done_file}.tmp" "{rc_file}" "{log_file}" "{interval_file}" "{json_file}" "{stderr_file}" "{pid_file}" "{subtask_dir}/started"
echo "$(date '+%F %T') runner start, pid=$$" > "{log_file}"
{iostat_block}
echo "$(date +%s.%N)" > "{subtask_dir}/fio_start_ts"
{fio_path} "{jobfile_path}" --status-interval=1 --percentile_list=99:99.9:99.99 --write_lat_log="{subtask_dir}/fio_log" --log_avg_msec=1000 > "{interval_file}" 2>"{stderr_file}" &
fio_pid=$!
echo "$(date '+%F %T') fio started, pid=$fio_pid" >> "{log_file}"
echo "$fio_pid" > "{pid_file}"
touch "{subtask_dir}/started"

# === SIGTERM trap: 收到信号时 kill FIO + 运行后处理 ===
_term() {{
    echo "$(date '+%F %T') received SIGTERM, killing FIO pid=$fio_pid" >> "{log_file}"
    kill -15 $fio_pid 2>/dev/null
    for _i in $(seq 1 30); do
        kill -0 $fio_pid 2>/dev/null || break
        sleep 1
    done
    if kill -0 $fio_pid 2>/dev/null; then
        echo "$(date '+%F %T') FIO still running after 30s, SIGKILL" >> "{log_file}"
        kill -9 $fio_pid 2>/dev/null
    fi
    wait $fio_pid 2>/dev/null
}}
trap '_term' SIGTERM

wait "$fio_pid" 2>/dev/null
rc=$?
trap - SIGTERM

echo "$(date +%s.%N)" > "{subtask_dir}/fio_end_ts"
echo "$rc" > "{rc_file}"
echo "$(date '+%F %T') fio done, rc=$rc" >> "{log_file}"
sync
echo "$(date +%s.%N)" > "{subtask_dir}/done_ts"
touch "{done_file}.tmp"
mv "{done_file}.tmp" "{done_file}"
exit "$rc"
'''
    return runner_content