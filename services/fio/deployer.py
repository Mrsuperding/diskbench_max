# -*- coding: utf-8 -*-
"""
FIO 自动部署器（方案 C：静态优先 + 动态回退 + 本地 rpm/deb）

部署流程：
1. 检测远端已有 FIO（系统 fio 或已部署版本）
2. 本地打包 fio_deploy/ 为 tar.gz
3. SFTP 上传到远端
4. 远端解压 + 执行 install_fio.sh
5. 验证部署结果

install_fio.sh 逻辑：
- 优先使用静态编译 FIO（fio-*-static）
- 回退到动态 FIO + 本地 rpm/deb 安装
- 最终回退到 yum/apt-get 在线安装
"""

import os
import re
import tarfile
import tempfile
import logging

from services.fio.config import (
    FIO_EXPECTED_VERSION, FIO_BINARY_DIR, FIO_REMOTE_PATH,
    FIO_DEPLOY_DIR, FIO_REMOTE_DEPLOY_DIR, FIO_REMOTE_DEPLOY_TAR
)

logger = logging.getLogger(__name__)


class FioDeployer:

    @staticmethod
    def _build_deploy_tar(arch_suffix='x86_64'):
        """
        将 fio_deploy/ 中指定架构 + install_fio.sh 打包为 tar.gz。
        install_fio.sh 中的版本号模板替换为实际值。
        只打包目标架构目录，减少上传体积。

        Args:
            arch_suffix: 'x86_64' 或 'aarch64'

        Returns:
            str: tar.gz 临时文件路径
        """
        if not os.path.isdir(FIO_DEPLOY_DIR):
            return None

        install_script = os.path.join(FIO_DEPLOY_DIR, 'install_fio.sh')
        if not os.path.exists(install_script):
            logger.warning(f'[FIO] install_fio.sh not found in {FIO_DEPLOY_DIR}')
            return None

        with open(install_script, 'r', encoding='utf-8') as f:
            script_content = f.read()

        script_content = script_content.replace('__FIO_VERSION__', FIO_EXPECTED_VERSION)

        tmp_fd, tmp_path = tempfile.mkstemp(suffix='.tar.gz', prefix='fio_deploy_')
        try:
            with tarfile.open(tmp_path, 'w:gz') as tar:
                fio_deploy_basename = os.path.basename(FIO_DEPLOY_DIR)

                import io
                data = script_content.encode('utf-8')
                info = tarfile.TarInfo(name=f'{fio_deploy_basename}/install_fio.sh')
                info.size = len(data)
                info.mode = 0o755
                tar.addfile(info, io.BytesIO(data))

                arch_dir = os.path.join(FIO_DEPLOY_DIR, arch_suffix)
                if os.path.isdir(arch_dir):
                    tar.add(arch_dir, arcname=f'{fio_deploy_basename}/{arch_suffix}', recursive=True)
                else:
                    logger.warning(f'[FIO] Arch dir not found: {arch_dir}')
        except Exception:
            os.close(tmp_fd)
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)
            raise

        os.close(tmp_fd)
        tar_size = os.path.getsize(tmp_path)
        logger.info(f'[FIO] Built deploy tar.gz ({arch_suffix}): {tmp_path} ({tar_size} bytes)')
        return tmp_path

    @staticmethod
    def ensure_fio(ssh, task_id=None, log_fn=None):
        """
        确保远端有正确版本的 FIO。

        Args:
            ssh: SSHService 实例（已连接）
            task_id: 任务 ID（用于日志）
            log_fn: 日志函数 log_fn(task_id, message)

        Returns:
            str: FIO 可执行路径（绝对路径，如 '/tmp/fio_platform/fio'）
        """
        def log(msg):
            if log_fn and task_id:
                log_fn(task_id, msg)
            logger.info(msg)

        # 1. 检查平台已部署的 FIO（强制使用平台上传的 fio，不使用系统自带 fio）
        #    即使节点上有版本匹配的系统 fio，也必须用平台部署的，保证二进制一致性
        rc, check_out = ssh.run_command(
            f'{FIO_REMOTE_PATH} --version 2>/dev/null', timeout=10)
        if rc == 0:
            m = re.search(r'fio-(\d+\.\d+)', check_out)
            if m and m.group(1) == FIO_EXPECTED_VERSION:
                log(f'[FIO] 平台已部署版本 {m.group(1)}，使用 {FIO_REMOTE_PATH}')
                return FIO_REMOTE_PATH

        # 3. 使用 fio_deploy 包部署（优先静态 → 动态+本地包 → 在线回退）
        rc, arch_out = ssh.run_command('uname -m', timeout=10)
        arch = arch_out.strip() if rc == 0 else 'x86_64'
        arch_suffix = 'aarch64' if arch == 'aarch64' else 'x86_64'

        deploy_tar = FioDeployer._build_deploy_tar(arch_suffix)
        if deploy_tar is None:
            log('[FIO] fio_deploy 目录不存在或无 install_fio.sh，回退到旧逻辑')
            return FioDeployer._legacy_deploy(ssh, log)

        try:
            tar_size = os.path.getsize(deploy_tar)
            log(f'[FIO] 上传部署包 ({tar_size} bytes) 到 {FIO_REMOTE_DEPLOY_TAR}')

            # 3a. 上传 tar.gz
            ssh.upload_file(deploy_tar, FIO_REMOTE_DEPLOY_TAR)

            # 3b. 远端解压
            ssh.run_command(f'mkdir -p {FIO_REMOTE_DEPLOY_DIR}', timeout=10)
            rc, untar_out = ssh.run_command(
                f'tar xzf {FIO_REMOTE_DEPLOY_TAR} -C {FIO_REMOTE_DEPLOY_DIR}', timeout=60)
            if rc != 0:
                log(f'[FIO] 解压失败: rc={rc}, output={untar_out.strip()}')
                return FioDeployer._legacy_deploy(ssh, log)

            # 3c. 执行 install_fio.sh
            install_script = f'{FIO_REMOTE_DEPLOY_DIR}/fio_deploy/install_fio.sh'
            ssh.run_command(f'chmod +x {install_script}', timeout=10)
            rc, install_out = ssh.run_command(
                f'bash {install_script}', timeout=120)
            install_out = install_out.strip()

            if rc == 0 and install_out and install_out != 'FAILED':
                fio_path = install_out.split('\n')[-1].strip()
                # 验证
                rc2, ver_check = ssh.run_command(
                    f'{fio_path} --version 2>/dev/null', timeout=10)
                if rc2 == 0 and FIO_EXPECTED_VERSION in ver_check:
                    log(f'[FIO] 部署成功: {ver_check.strip()}, 路径: {fio_path}')
                    return fio_path
                else:
                    log(f'[FIO] install_fio.sh 返回路径验证失败: {fio_path}, rc={rc2}, output={ver_check.strip()}')
            else:
                log(f'[FIO] install_fio.sh 执行失败: rc={rc}, output={install_out}')

            # install_fio.sh 失败，回退到旧逻辑
            return FioDeployer._legacy_deploy(ssh, log)

        finally:
            if os.path.exists(deploy_tar):
                os.unlink(deploy_tar)
            # 清理远端临时文件
            ssh.run_command(f'rm -f {FIO_REMOTE_DEPLOY_TAR}', timeout=10)
            ssh.run_command(f'rm -rf {FIO_REMOTE_DEPLOY_DIR}', timeout=10)

    @staticmethod
    def _legacy_deploy(ssh, log):
        """
        旧版部署逻辑：直接上传单个 FIO 二进制文件。
        作为 fio_deploy 包不可用时的回退方案。
        """
        # 1. 检测架构
        rc, arch_out = ssh.run_command('uname -m', timeout=10)
        arch = arch_out.strip() if rc == 0 else 'x86_64'
        arch_suffix = 'aarch64' if arch == 'aarch64' else 'x86_64'

        # 2. 查找本地二进制
        binary_name = f'fio-{FIO_EXPECTED_VERSION}-linux-{arch_suffix}'
        binary_path = os.path.join(FIO_BINARY_DIR, binary_name)

        if not os.path.exists(binary_path):
            log(f'[FIO] 本地二进制 {binary_path} 不存在，无法部署平台 fio')
            raise FileNotFoundError(
                f'平台 FIO 二进制 {binary_path} 不存在，无法部署到远端。'
                f'请将静态二进制放到 {binary_path}')

        # 3. 上传
        local_size = os.path.getsize(binary_path)
        log(f'[FIO] 上传 {binary_name} ({arch}, {local_size} bytes) 到 {FIO_REMOTE_PATH}')
        ssh.run_command(f'mkdir -p {os.path.dirname(FIO_REMOTE_PATH)}', timeout=10)
        ssh.upload_file(binary_path, FIO_REMOTE_PATH)

        rc, _ = ssh.run_command(f'chmod +x {FIO_REMOTE_PATH}', timeout=10)
        if rc != 0:
            raise RuntimeError(f'FIO chmod +x 失败: rc={rc}')

        # 4. 验证 + 动态库修复
        rc, ver_check = ssh.run_command(f'{FIO_REMOTE_PATH} --version', timeout=10)
        if rc != 0:
            rc2, missing = ssh.run_command(
                f'ldd {FIO_REMOTE_PATH} 2>&1 | grep "not found" | awk \'{{print $1}}\'',
                timeout=10)
            if rc2 == 0 and missing.strip():
                missing_libs = [l.strip() for l in missing.strip().split('\n') if l.strip()]
                log(f'[FIO] 缺少动态库: {missing_libs}，尝试安装...')
                # HCE 2.0 / RHEL 8+: libibverbs and librdmacm are provided by rdma-core
                pkg_map = {
                    'libibverbs.so.1': 'rdma-core',
                    'librdmacm.so.1': 'rdma-core',
                    'libnuma.so.1': 'numactl-libs',
                    'libaio.so.1': 'libaio',
                }
                pkgs = []
                for lib in missing_libs:
                    pkg = pkg_map.get(lib)
                    if not pkg:
                        pkg = lib.split('.')[0].replace('lib', '')
                    pkgs.append(pkg)
                # Deduplicate (rdma-core may appear twice for libibverbs + librdmacm)
                pkgs = list(dict.fromkeys(pkgs))
                pkg_str = ' '.join(pkgs)
                # Check if network is available before trying online install
                dns_rc, _ = ssh.run_command(
                    "timeout 3 bash -c 'cat /etc/resolv.conf 2>/dev/null | grep -q nameserver'",
                    timeout=5)
                if dns_rc == 0:
                    install_rc, install_out = ssh.run_command(
                        f'yum install -y {pkg_str} 2>&1 || apt-get install -y {pkg_str} 2>&1',
                        timeout=60)
                    log(f'[FIO] 在线安装结果: rc={install_rc}, output={install_out.strip()[-200:]}')
                else:
                    log('[FIO] 无 DNS 配置，跳过在线安装（离线环境）')
                ssh.run_command('ldconfig 2>/dev/null || true', timeout=10)
                rc, ver_check = ssh.run_command(
                    f'{FIO_REMOTE_PATH} --version', timeout=10)

        # If still failing, try LD_LIBRARY_PATH (ldconfig cache may be stale due to disk-full)
        if rc != 0 or FIO_EXPECTED_VERSION not in ver_check:
            lib_paths = '/usr/lib64:/lib64:/usr/lib:/lib'
            rc3, ver3 = ssh.run_command(
                f'LD_LIBRARY_PATH={lib_paths} {FIO_REMOTE_PATH} --version', timeout=10)
            if rc3 == 0 and FIO_EXPECTED_VERSION in ver3:
                log(f'[FIO] LD_LIBRARY_PATH fallback works! Creating wrapper...')
                # Create wrapper script
                real_bin = FIO_REMOTE_PATH + '.bin'
                ssh.run_command(f'mv {FIO_REMOTE_PATH} {real_bin}', timeout=10)
                wrapper_script = f'''#!/bin/bash
export LD_LIBRARY_PATH={lib_paths}${{LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}}
exec "$(dirname "$0")/fio.bin" "$@"
'''
                ssh.run_command(f"cat > {FIO_REMOTE_PATH} << 'WRAPPER_EOF'\n{wrapper_script}WRAPPER_EOF", timeout=10)
                ssh.run_command(f'chmod +x {FIO_REMOTE_PATH} {real_bin}', timeout=10)
                rc, ver_check = ssh.run_command(f'{FIO_REMOTE_PATH} --version', timeout=10)

        # Source compile fallback: when prebuilt binary is incompatible with CPU
        # (e.g., compiled with -march=knl/AVX-512 but target CPU lacks AVX-512 → rc=132)
        if rc != 0 or FIO_EXPECTED_VERSION not in ver_check:
            src_tarball = os.path.join(FIO_BINARY_DIR, 'fio_deploy', arch_suffix, f'fio-{FIO_EXPECTED_VERSION}-src.tar.gz')
            # Also check top-level bin dir
            if not os.path.exists(src_tarball):
                src_tarball = os.path.join(FIO_BINARY_DIR, f'fio-{FIO_EXPECTED_VERSION}-src.tar.gz')
            if os.path.exists(src_tarball):
                log(f'[FIO] 预编译二进制不兼容(rc={rc})，尝试源码编译回退...')
                # Upload source tarball
                remote_src = '/tmp/fio_platform_src.tar.gz'
                log(f'[FIO] 上传源码 {os.path.basename(src_tarball)} 到 {remote_src}')
                ssh.upload_file(src_tarball, remote_src)
                # Install build deps + compile
                compile_cmd = (
                    'cd /tmp && '
                    'rm -rf fio_build_tmp && mkdir fio_build_tmp && '
                    f'tar xzf {remote_src} -C fio_build_tmp && '
                    'srcdir=$(ls -d fio_build_tmp/fio-fio-*/fio-fio-*/ fio_build_tmp/fio-*/ 2>/dev/null | head -1) && '
                    'if [ -z "$srcdir" ]; then srcdir=$(find fio_build_tmp -name configure -type f | head -1 | xargs dirname); fi && '
                    'echo "Building in $srcdir" && '
                    'cd "$srcdir" && '
                    'if timeout 3 bash -c "cat /etc/resolv.conf 2>/dev/null | grep -q nameserver" 2>/dev/null; then yum install -y libaio-devel libibverbs-devel librdmacm-devel numactl-devel 2>/dev/null; apt-get install -y libaio-dev libibverbs-dev librdmacm-dev numactl-dev 2>/dev/null; fi; true && '
                    'CFLAGS="-march=x86-64 -O2" ./configure 2>&1 | grep -i "Linux AIO" && '
                    f'make -j$(nproc 2>/dev/null || echo 4) 2>&1 | tail -3 && '
                    f'cp fio {FIO_REMOTE_PATH} && chmod +x {FIO_REMOTE_PATH} && '
                    f'{FIO_REMOTE_PATH} --version && '
                    'echo COMPILE_OK || echo COMPILE_FAILED'
                )
                rc4, compile_out = ssh.run_command(compile_cmd, timeout=300)
                if 'COMPILE_OK' in compile_out and FIO_EXPECTED_VERSION in compile_out:
                    log(f'[FIO] 源码编译成功!')
                    rc, ver_check = ssh.run_command(f'{FIO_REMOTE_PATH} --version', timeout=10)
                else:
                    log(f'[FIO] 源码编译失败: {compile_out[-200:]}')
            else:
                log(f'[FIO] 无源码包可回退编译 ({src_tarball})')

        if rc == 0 and FIO_EXPECTED_VERSION in ver_check:
            log(f'[FIO] 部署成功: {ver_check.strip()}')
            return FIO_REMOTE_PATH

        # Enhanced diagnostics for deployment failure
        diag_parts = []
        _, ldd_out = ssh.run_command(
            f'ldd {FIO_REMOTE_PATH} 2>&1 | grep "not found"', timeout=10)
        if ldd_out.strip():
            diag_parts.append(f'缺少动态库: {ldd_out.strip()}')
        # Check for Illegal instruction
        rc_diag, _ = ssh.run_command(f'{FIO_REMOTE_PATH} --version', timeout=10)
        if rc_diag == 132:
            diag_parts.append('CPU指令集不兼容(Illegal instruction): 预编译FIO使用了AVX-512但目标CPU不支持')
        _, df_out = ssh.run_command('df -h /tmp / 2>/dev/null | tail -2', timeout=10)
        if df_out.strip():
            for line in df_out.strip().split('\n'):
                if '100%' in line:
                    diag_parts.append(f'磁盘已满: {line.strip()}')
                    break
        _, ldconfig_out = ssh.run_command('ldconfig -p 2>/dev/null | grep libaio', timeout=10)
        if not ldconfig_out.strip():
            diag_parts.append('ldconfig 缓存中无 libaio (可能 ldconfig 失败)')
        extra = ', ' + ', '.join(diag_parts) if diag_parts else ''
        raise RuntimeError(
            f'FIO 部署验证失败: rc={rc}, output={ver_check.strip()}{extra}')

    @staticmethod
    def detect_ioengine(ssh, fio_path='fio'):
        """探测最佳可用 ioengine：libaio > io_uring > psync"""
        rc, out = ssh.run_command(f'{fio_path} --enghelp 2>/dev/null', timeout=10)
        if rc != 0:
            return 'psync'
        engines = out.strip().split()
        if 'libaio' in engines:
            return 'libaio'
        if 'io_uring' in engines:
            return 'io_uring'
        return 'psync'
