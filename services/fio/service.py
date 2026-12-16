# -*- coding: utf-8 -*-
"""
FIO 命令构建与结果解析服务
"""
import json


class FioService:
    """FIO 命令构建与结果解析类"""

    @staticmethod
    def build_command(scenario, device, output_path='/tmp/fio_result.json'):
        """
        根据场景配置构建 FIO 命令

        Args:
            scenario: 场景配置字典，包含 bs, rw, iodepth, numjobs, runtime, extra_opts 等
            device: 设备路径，如 /dev/sdk
            output_path: 结果输出文件路径

        Returns:
            可直接 SSH 执行的命令字符串
        """
        cmd = (
            'fio'
            ' --name={name}'
            ' --filename={device}'
            ' --bs={bs}'
            ' --rw={rw}'
            ' --iodepth={iodepth}'
            ' --numjobs={numjobs}'
            ' --runtime={runtime}'
            ' --size=100%'
            ' --ioengine=libaio'
            ' --direct=1'
            ' --group_reporting'
            ' --output-format=json'
            ' --output={output}'
        ).format(
            name=scenario.get('name', 'fio_test'),
            device=device,
            bs=scenario['bs'],
            rw=scenario['rw'],
            iodepth=scenario['iodepth'],
            numjobs=scenario.get('numjobs', 1),
            runtime=scenario.get('runtime', 60),
            output=output_path,
        )

        # 追加额外参数
        if scenario.get('extra_opts'):
            for opt in scenario['extra_opts'].split():
                clean_opt = opt.lstrip('-')
                if clean_opt:
                    cmd += ' --' + clean_opt

        return cmd

    @staticmethod
    def _parse_single_job(job):
        """
        解析单个 FIO job 的 JSON，提取关键指标

        Args:
            job: FIO JSON 中的单个 job 对象

        Returns:
            包含 iops, bw, lat_avg, lat_99, lat_max 的字典（不含 fio_json）
        """
        read_iops = 0
        write_iops = 0
        read_lat_avg = 0
        write_lat_avg = 0
        read_lat_99 = 0
        write_lat_99 = 0
        read_lat_max = 0
        write_lat_max = 0

        # 先收集读写各方向的指标
        if 'read' in job:
            read_data = job['read']
            read_iops = read_data.get('iops', 0)
            if read_iops > 0:
                read_lat_avg = read_data['lat_ns']['mean'] / 1000.0 if read_data['lat_ns']['mean'] > 0 else 0
                clat_pct = read_data['clat_ns'].get('percentile', {})
                read_lat_99 = clat_pct.get('99.000000', 0) / 1000.0
                read_lat_max = read_data['lat_ns']['max'] / 1000.0

        if 'write' in job:
            write_data = job['write']
            write_iops = write_data.get('iops', 0)
            if write_iops > 0:
                write_lat_avg = write_data['lat_ns']['mean'] / 1000.0 if write_data['lat_ns']['mean'] > 0 else 0
                clat_pct = write_data['clat_ns'].get('percentile', {})
                write_lat_99 = clat_pct.get('99.000000', 0) / 1000.0
                write_lat_max = write_data['lat_ns']['max'] / 1000.0

        # IOPS 和 BW 求和
        iops = read_iops + write_iops

        # 使用 bw_bytes 计算 BW（更可靠）
        read_bw = job.get('read', {}).get('bw_bytes', 0)
        write_bw = job.get('write', {}).get('bw_bytes', 0)
        bw = (read_bw + write_bw) / 1024.0 / 1024.0  # bytes -> MB/s

        total_iops = read_iops + write_iops

        if total_iops > 0:
            # 混合读写场景：lat_avg 按 IOPS 占比加权平均
            lat_avg = (read_iops * read_lat_avg + write_iops * write_lat_avg) / total_iops
            # lat_99 和 lat_max 取两个方向中较大的（最坏情况）
            lat_99 = max(read_lat_99, write_lat_99)
            lat_max = max(read_lat_max, write_lat_max)
        elif read_iops > 0:
            # 纯读
            lat_avg = read_lat_avg
            lat_99 = read_lat_99
            lat_max = read_lat_max
        elif write_iops > 0:
            # 纯写
            lat_avg = write_lat_avg
            lat_99 = write_lat_99
            lat_max = write_lat_max
        else:
            lat_avg = 0
            lat_99 = 0
            lat_max = 0

        result = {
            'iops': iops,
            'bw': bw,
            'lat_avg': lat_avg,
            'lat_99': lat_99,
            'lat_max': lat_max,
        }

        # 对所有数值做 round(x, 2)
        result['iops'] = round(result['iops'], 2)
        result['bw'] = round(result['bw'], 2)
        result['lat_avg'] = round(result['lat_avg'], 2)
        result['lat_99'] = round(result['lat_99'], 2)
        result['lat_max'] = round(result['lat_max'], 2)

        return result

    @staticmethod
    def parse_result(fio_json_str):
        """
        解析 FIO JSON 输出，提取关键指标

        FIO JSON 结构: {"jobs": [{"read": {...}, "write": {...}}]}

        Args:
            fio_json_str: FIO JSON 输出字符串

        Returns:
            包含 iops, bw, lat_avg, lat_99, lat_max, fio_json 的字典
        """
        data = json.loads(fio_json_str)
        job = data['jobs'][0]
        result = FioService._parse_single_job(job)
        result['fio_json'] = fio_json_str
        return result

    @staticmethod
    def parse_multi_device_result(fio_json_str, devices):
        """
        解析多设备 FIO JSON 输出，提取每个设备的指标

        FIO job file 模式下，jobs 数组中每个 job 对应一个设备

        Args:
            fio_json_str: FIO JSON 输出字符串
            devices: 设备列表，用于关联 job 顺序

        Returns:
            [(device, result_dict), ...] 列表
        """
        data = json.loads(fio_json_str)
        results = []

        for i, device in enumerate(devices):
            if i >= len(data['jobs']):
                continue
            job = data['jobs'][i]
            result = FioService._parse_single_job(job)
            result['fio_json'] = json.dumps({'jobs': [job]})
            results.append((device, result))

        return results