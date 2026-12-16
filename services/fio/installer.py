# -*- coding: utf-8 -*-
"""FIO 自动安装服务"""
import os
import logging

logger = logging.getLogger(__name__)

# FIO 二进制路径（相对于项目根目录）
FIO_BINARIES = {
    'x86_64': 'diskbench/x86_64/fio',
    'aarch64': 'diskbench/aarch64/fio',
}

# libaio 依赖包
LIBAIO_PACKAGES = {
    'x86_64': 'diskbench/x86_64/libaio-0.3.107-10.el6.x86_64.rpm',
}

# 远程安装路径
REMOTE_FIO_PATH = '/usr/local/bin/fio'


def get_project_root():
    """获取项目根目录"""
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def check_and_install_fio(ssh_service):
    """
    检查节点是否已安装 FIO，未安装则自动安装。

    Args:
        ssh_service: 已连接的 SSHService 实例

    Returns:
        dict: {
            'installed': bool,  # 是否安装成功
            'version': str,     # FIO 版本
            'arch': str,        # 节点架构
            'action': str,      # 执行的动作：already_installed / installed / failed
            'message': str,     # 详细信息
        }
    """
    result = {
        'installed': False,
        'version': '',
        'arch': '',
        'action': 'failed',
        'message': '',
    }

    try:
        # 1. 检测节点架构
        rc, arch_output = ssh_service.run_command('uname -m', timeout=10)
        arch = arch_output.strip()
        result['arch'] = arch

        # 标准化架构名称
        if arch in ('x86_64', 'amd64'):
            arch_key = 'x86_64'
        elif arch in ('aarch64', 'arm64'):
            arch_key = 'aarch64'
        else:
            result['message'] = f'不支持的架构: {arch}'
            return result

        # 2. 检查 FIO 是否已安装
        rc, fio_check = ssh_service.run_command('which fio 2>/dev/null || echo NOT_FOUND', timeout=10)
        if 'NOT_FOUND' not in fio_check and fio_check.strip():
            # FIO 已安装，获取版本
            rc, version = ssh_service.run_command('fio --version 2>/dev/null || echo unknown', timeout=10)
            result['installed'] = True
            result['version'] = version.strip()
            result['action'] = 'already_installed'
            result['message'] = f'FIO 已安装: {version.strip()}'
            return result

        # 3. FIO 未安装，开始安装
        project_root = get_project_root()
        fio_binary = os.path.join(project_root, FIO_BINARIES.get(arch_key, ''))

        if not os.path.exists(fio_binary):
            result['message'] = f'FIO 二进制文件不存在: {fio_binary}'
            return result

        # 4. 先安装 libaio 依赖（如果有）
        libaio_pkg = LIBAIO_PACKAGES.get(arch_key)
        if libaio_pkg:
            libaio_path = os.path.join(project_root, libaio_pkg)
            if os.path.exists(libaio_path):
                # 检查 libaio 是否已安装
                rc, libaio_check = ssh_service.run_command(
                    'ldconfig -p 2>/dev/null | grep libaio || echo NOT_FOUND', timeout=10)
                if 'NOT_FOUND' in libaio_check:
                    # 上传并安装 libaio
                    remote_pkg = '/tmp/libaio.rpm'
                    ssh_service.upload_file(libaio_path, remote_pkg)
                    ssh_service.run_command(f'rpm -ivh {remote_pkg} 2>/dev/null || true', timeout=30)
                    ssh_service.run_command(f'rm -f {remote_pkg}', timeout=10)

        # 5. 上传 FIO 二进制
        ssh_service.upload_file(fio_binary, REMOTE_FIO_PATH)
        ssh_service.run_command(f'chmod +x {REMOTE_FIO_PATH}', timeout=10)

        # 6. 验证安装
        rc, version = ssh_service.run_command('fio --version 2>/dev/null || echo FAILED', timeout=10)
        if 'FAILED' in version:
            result['message'] = 'FIO 上传成功但无法执行，可能缺少依赖库'
            # 检查缺少什么库
            rc, ldd_out = ssh_service.run_command(
                f'ldd {REMOTE_FIO_PATH} 2>&1 | grep "not found"', timeout=10)
            if ldd_out.strip():
                result['message'] += f': {ldd_out.strip()}'
            return result

        result['installed'] = True
        result['version'] = version.strip()
        result['action'] = 'installed'
        result['message'] = f'FIO 安装成功: {version.strip()} ({arch_key})'
        return result

    except Exception as e:
        result['message'] = f'安装异常: {str(e)}'
        return result
