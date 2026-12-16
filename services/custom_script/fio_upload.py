# -*- coding: utf-8 -*-
"""
FIO 工具上传服务 — 在自定义脚本执行前可选上传 FIO 到远端节点
"""
import os
import hashlib
import logging

from services.fio.config import FIO_EXPECTED_VERSION, FIO_BINARY_DIR, FIO_REMOTE_PATH

logger = logging.getLogger(__name__)

ARCH_MAP = {
    'x86_64': 'x86_64',
    'amd64': 'x86_64',
    'aarch64': 'aarch64',
    'arm64': 'aarch64',
}


def get_fio_binary_path(arch_suffix):
    """根据架构获取本地 FIO 二进制路径，不存在返回 None"""
    binary_name = f'fio-{FIO_EXPECTED_VERSION}-linux-{arch_suffix}'
    binary_path = os.path.join(FIO_BINARY_DIR, binary_name)
    if os.path.isfile(binary_path):
        return binary_path
    return None


def check_fio_binaries_available():
    """检查 FIO 二进制文件可用性，返回 {fio_version, available_archs}"""
    available_archs = []
    for arch in ('x86_64', 'aarch64'):
        if get_fio_binary_path(arch):
            available_archs.append(arch)
    return {
        'fio_version': FIO_EXPECTED_VERSION,
        'available_archs': available_archs,
    }


def detect_remote_arch(ssh):
    """检测远端架构，返回标准化的架构后缀（x86_64/aarch64）"""
    rc, output = ssh.run_command('uname -m', timeout=10)
    if rc != 0 or not output.strip():
        raise Exception(f'检测远端架构失败: rc={rc}, output={output[:200]}')
    raw_arch = output.strip().split('\n')[-1].lower()
    arch = ARCH_MAP.get(raw_arch)
    if not arch:
        raise Exception(f'不支持的远端架构: {raw_arch}')
    return arch


def get_local_md5(file_path):
    """计算本地文件 MD5"""
    md5 = hashlib.md5()
    with open(file_path, 'rb') as f:
        while True:
            chunk = f.read(8192)
            if not chunk:
                break
            md5.update(chunk)
    return md5.hexdigest()


def upload_fio_to_canonical_path(ssh, node_name):
    """上传 FIO 到远端固定约定路径（FIO_REMOTE_PATH）

    流程：
    1. 检测远端 FIO 版本 → 版本一致则跳过上传
    2. 检测架构 → 选择本地二进制
    3. mkdir -p 父目录
    4. SFTP 上传到临时文件 (.tmp)
    5. chmod 755
    6. MD5 校验（失败重试 1 次）
    7. mv 临时文件 → FIO_REMOTE_PATH（原子性）
    8. fio --version 验证

    Returns:
        tuple: (fio_remote_path, was_uploaded)
    """
    # 步骤 1：远端版本检测
    rc, output = ssh.run_command(f'{FIO_REMOTE_PATH} --version 2>/dev/null | head -1', timeout=10)
    if rc == 0 and FIO_EXPECTED_VERSION in output:
        logger.info(f'节点 {node_name}: 远端 FIO 版本一致 ({output.strip()})，跳过上传: {FIO_REMOTE_PATH}')
        return FIO_REMOTE_PATH, False

    # 步骤 2：架构检测
    arch = detect_remote_arch(ssh)
    local_path = get_fio_binary_path(arch)
    if not local_path:
        raise Exception(f'节点 {node_name}: 架构 {arch} 的 FIO 二进制文件不存在')

    # 步骤 3：父目录创建
    fio_parent_dir = os.path.dirname(FIO_REMOTE_PATH)
    rc, output = ssh.run_command(f'mkdir -p {fio_parent_dir}', timeout=10)
    if rc != 0:
        raise Exception(f'节点 {node_name}: 创建 FIO 目录 {fio_parent_dir} 失败: {output[:200]}')
    ssh.run_command(f'chmod 755 {fio_parent_dir}', timeout=10)

    # 步骤 4-7：原子上传
    remote_tmp = f'{FIO_REMOTE_PATH}.tmp'
    try:
        ssh._ensure_connected()
        ssh.upload_file(local_path, remote_tmp)
    except Exception as e:
        ssh.run_command(f'rm -f {remote_tmp}', timeout=10)
        raise Exception(f'节点 {node_name}: FIO 二进制上传到临时文件失败: {e}')

    # chmod
    rc, output = ssh.run_command(f'chmod 755 {remote_tmp}', timeout=10)
    if rc != 0:
        ssh.run_command(f'rm -f {remote_tmp}', timeout=10)
        raise Exception(f'节点 {node_name}: FIO chmod 失败: {output[:200]}')

    # MD5 校验（复用 get_local_md5 + 重试 1 次）
    local_md5 = get_local_md5(local_path)
    md5_ok = False
    try:
        ssh._ensure_connected()
        rc, output = ssh.run_command(f'md5sum {remote_tmp} 2>/dev/null | cut -d" " -f1', timeout=30)
        remote_md5 = output.strip().split('\n')[-1] if output.strip() else ''
        if remote_md5 == local_md5:
            md5_ok = True
        else:
            logger.warning(f'节点 {node_name}: FIO MD5 不匹配 (local={local_md5}, remote={remote_md5})，重试上传')
            try:
                ssh.run_command(f'rm -f {remote_tmp}', timeout=10)
                ssh._ensure_connected()
                ssh.upload_file(local_path, remote_tmp)
                ssh.run_command(f'chmod 755 {remote_tmp}', timeout=10)
                rc, output = ssh.run_command(f'md5sum {remote_tmp} 2>/dev/null | cut -d" " -f1', timeout=30)
                remote_md5 = output.strip().split('\n')[-1] if output.strip() else ''
                if remote_md5 == local_md5:
                    md5_ok = True
            except Exception as e:
                raise Exception(f'节点 {node_name}: FIO 重试上传失败: {e}')
            if not md5_ok:
                ssh.run_command(f'rm -f {remote_tmp}', timeout=10)
                raise Exception(f'节点 {node_name}: FIO MD5 重试后仍不匹配 (local={local_md5}, remote={remote_md5})')
    except Exception as e:
        if 'MD5' in str(e):
            raise
        logger.warning(f'节点 {node_name}: FIO MD5 校验跳过（md5sum 不可用）: {e}')
        md5_ok = True

    # 原子性 mv
    rc, output = ssh.run_command(f'mv {remote_tmp} {FIO_REMOTE_PATH}', timeout=15)
    if rc != 0:
        raise Exception(f'节点 {node_name}: 原子性替换 FIO 失败 (mv {remote_tmp} → {FIO_REMOTE_PATH}): {output[:200]}')

    # 步骤 8：版本验证
    rc, output = ssh.run_command(f'{FIO_REMOTE_PATH} --version 2>&1 | head -1', timeout=10)
    if rc != 0 or FIO_EXPECTED_VERSION not in output:
        raise Exception(f'节点 {node_name}: FIO 版本验证失败: {output[:200]}')

    logger.info(f'节点 {node_name}: FIO {FIO_EXPECTED_VERSION} ({arch}) 上传成功 → {FIO_REMOTE_PATH}')
    return FIO_REMOTE_PATH, True


def upload_fio_to_remote(ssh, remote_dir, execution_id, node_name):
    """上传 FIO 二进制到远端节点，返回远端 FIO 路径

    .. deprecated::
        调用方应迁移至 upload_fio_to_canonical_path()，该函数使用固定约定路径并支持版本检测跳过

    流程：检测架构 → 选择二进制 → SFTP 上传 → chmod → MD5 校验 → fio --version 验证
    """
    # 1. 检测架构
    arch = detect_remote_arch(ssh)
    local_path = get_fio_binary_path(arch)
    if not local_path:
        raise Exception(f'节点 {node_name}: 架构 {arch} 的 FIO 二进制文件不存在')

    # 2. 上传
    remote_fio = f'{remote_dir}/fio'
    try:
        ssh._ensure_connected()
        ssh.upload_file(local_path, remote_fio)
    except Exception as e:
        raise Exception(f'节点 {node_name}: FIO 二进制上传失败: {e}')

    # 3. chmod
    rc, output = ssh.run_command(f'chmod 755 {remote_fio}', timeout=10)
    if rc != 0:
        raise Exception(f'节点 {node_name}: FIO chmod 失败: {output[:200]}')

    # 4. MD5 校验
    local_md5 = get_local_md5(local_path)
    try:
        ssh._ensure_connected()
        rc, output = ssh.run_command(f'md5sum {remote_fio} 2>/dev/null | cut -d" " -f1', timeout=30)
        remote_md5 = output.strip().split('\n')[-1] if output.strip() else ''
        if remote_md5 != local_md5:
            # 重试一次
            logger.warning(f'节点 {node_name}: FIO MD5 不匹配 (local={local_md5}, remote={remote_md5})，重试上传')
            try:
                ssh._ensure_connected()
                ssh.upload_file(local_path, remote_fio)
                ssh.run_command(f'chmod 755 {remote_fio}', timeout=10)
                rc, output = ssh.run_command(f'md5sum {remote_fio} 2>/dev/null | cut -d" " -f1', timeout=30)
                remote_md5 = output.strip().split('\n')[-1] if output.strip() else ''
            except Exception as e:
                raise Exception(f'节点 {node_name}: FIO 重试上传失败: {e}')
            if remote_md5 != local_md5:
                raise Exception(f'节点 {node_name}: FIO MD5 重试后仍不匹配 (local={local_md5}, remote={remote_md5})')
    except Exception as e:
        if 'MD5' in str(e):
            raise
        logger.warning(f'节点 {node_name}: FIO MD5 校验跳过（md5sum 不可用）: {e}')

    # 5. fio --version 验证
    rc, output = ssh.run_command(f'{remote_fio} --version 2>&1 | head -1', timeout=10)
    if rc != 0 or FIO_EXPECTED_VERSION not in output:
        raise Exception(f'节点 {node_name}: FIO 版本验证失败: {output[:200]}')

    logger.info(f'节点 {node_name}: FIO {FIO_EXPECTED_VERSION} ({arch}) 上传成功 → {remote_fio}')
    return remote_fio
