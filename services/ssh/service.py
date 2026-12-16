# -*- coding: utf-8 -*-
"""
SSH 连接与命令执行服务
支持：密码/密钥认证、ssh2nano 环境跳转、su/sudo 切 root
"""
import paramiko
import socket
import time
import re
import io
import os
import logging

logger = logging.getLogger(__name__)


class SSHService:
    """SSH 连接与命令执行类"""

    # shell 提示符匹配（匹配 $ 或 # 结尾，兼容各种主机名格式）
    PROMPT_PATTERN = re.compile(r'[\$#]\s*$')
    # 密码提示匹配
    PASSWORD_PATTERN = re.compile(r'[Pp]assword[:\s]*$')

    def __init__(self, host, username, password='', port=22,
                 auth_type='password', key_file_path='', key_passphrase='',
                 need_ssh2nano=False, root_method='none', root_password='',
                 connect_timeout=30,
                 jump_host=None, jump_port=22, jump_username=None,
                 jump_password=None, jump_auth_type='password',
                 jump_key_file=None, jump_key_passphrase=None):
        """
        初始化 SSH 连接

        Args:
            host: 主机地址
            username: 用户名
            password: SSH 登录密码（密码认证时）
            port: 端口
            auth_type: 认证方式 password / key
            key_file_path: 密钥文件路径（密钥认证时）
            key_passphrase: 密钥密码（可为空）
            need_ssh2nano: 是否需要 ssh2nano 跳转
            root_method: 切 root 方式 none / su / sudo
            root_password: root 密码或用户密码（可为空）
            connect_timeout: 连接超时（秒）
            jump_host: 跳板机地址（可选）
            jump_port: 跳板机端口
            jump_username: 跳板机用户名
            jump_password: 跳板机密码
            jump_auth_type: 跳板机认证方式 password / key
            jump_key_file: 跳板机密钥文件路径
            jump_key_passphrase: 跳板机密钥密码
        """
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.auth_type = auth_type
        self.key_file_path = key_file_path
        self.key_passphrase = key_passphrase
        self.need_ssh2nano = need_ssh2nano
        self.root_method = root_method
        self.root_password = root_password
        self.connect_timeout = connect_timeout

        # 跳板机参数
        self._jump_host = jump_host
        self._jump_port = jump_port
        self._jump_username = jump_username
        self._jump_password = jump_password
        self._jump_auth_type = jump_auth_type
        self._jump_key_file = jump_key_file
        self._jump_key_passphrase = jump_key_passphrase
        self._jump_client = None
        self._jump_channel = None

        self.client = None
        self.shell = None  # invoke_shell 的 channel

        self._full_connect()

    def _ssh_connect(self):
        """建立 SSH 传输层连接（支持跳板机）"""
        self.client = paramiko.SSHClient()
        self.client.set_missing_host_key_policy(paramiko.AutoAddPolicy())

        connect_kwargs = {
            'hostname': self.host,
            'port': self.port,
            'username': self.username,
            'timeout': self.connect_timeout,
            'banner_timeout': self.connect_timeout,
        }

        if self.auth_type == 'key' and self.key_file_path:
            # 密钥认证
            try:
                pkey = paramiko.RSAKey.from_private_key_file(
                    self.key_file_path,
                    password=self.key_passphrase if self.key_passphrase else None
                )
            except Exception:
                # RSA 失败尝试 Ed25519
                try:
                    pkey = paramiko.Ed25519Key.from_private_key_file(
                        self.key_file_path,
                        password=self.key_passphrase if self.key_passphrase else None
                    )
                except Exception:
                    # 再尝试 ECDSA
                    pkey = paramiko.ECDSAKey.from_private_key_file(
                        self.key_file_path,
                        password=self.key_passphrase if self.key_passphrase else None
                    )
            connect_kwargs['pkey'] = pkey
        else:
            # 密码认证
            connect_kwargs['password'] = self.password

        try:
            # 如果有跳板机，先连跳板机再通过隧道连目标
            if self._jump_host:
                print(f'[SSH] {self.host}: 正在连接跳板机 {self._jump_host}')
                self._jump_client = paramiko.SSHClient()
                self._jump_client.set_missing_host_key_policy(paramiko.AutoAddPolicy())

                jump_connect_kwargs = {
                    'hostname': self._jump_host,
                    'port': self._jump_port,
                    'username': self._jump_username,
                    'timeout': 20,
                }
                if self._jump_auth_type == 'key' and self._jump_key_file:
                    jump_connect_kwargs['key_filename'] = self._jump_key_file
                    if self._jump_key_passphrase:
                        jump_connect_kwargs['passphrase'] = self._jump_key_passphrase
                else:
                    jump_connect_kwargs['password'] = self._jump_password

                self._jump_client.connect(**jump_connect_kwargs)

                # 通过跳板机开 TCP 隧道到目标
                transport = self._jump_client.get_transport()
                self._jump_channel = transport.open_channel(
                    'direct-tcpip',
                    dest_addr=(self.host, self.port),
                    src_addr=('127.0.0.1', 0)
                )
                connect_kwargs['sock'] = self._jump_channel
                print(f'[SSH] {self.host} via jump {self._jump_host}: 隧道已建立')

            self.client.connect(**connect_kwargs)
            self.client.get_transport().set_keepalive(30)
        except Exception as e:
            # 连接失败时清理已建立的跳板机连接，避免 TCP 连接泄漏
            self.close()
            error_str = str(e)
            if self._jump_host:
                raise Exception(f'通过跳板机 {self._jump_host} 连接目标 {self.host} 失败: {error_str}')
            else:
                raise Exception(f'SSH 连接失败 {self.host}: {error_str}')

    def _full_connect(self):
        """完整连接流程：SSH连接 → ssh2nano(可选) → 开shell → 切root(可选)"""
        # 步骤1：SSH 连接
        self._ssh_connect()

        # 步骤2：ssh2nano（如果需要）
        if self.need_ssh2nano:
            print(f'[SSH] {self.host}: 执行 ssh2nano 切换到 NanoOS')
            stdin, stdout, stderr = self.client.exec_command('ssh2nano', timeout=10)
            stdout.channel.recv_exit_status()
            time.sleep(2)
            # 关闭当前连接，重新连接（此时会进入 NanoOS）
            self.client.close()
            self.client = None
            time.sleep(3)
            self._ssh_connect()
            print(f'[SSH] {self.host}: ssh2nano 完成，已重新连接')

        # 步骤3：打开交互式 shell
        self.shell = self.client.invoke_shell(width=200, height=50)
        self.shell.settimeout(self.connect_timeout)
        # 等待初始提示符
        self._read_until_prompt(timeout=10)

        # 步骤4：切 root（如果需要）
        if self.root_method == 'su':
            self._switch_to_root_su()
        elif self.root_method == 'sudo':
            self._switch_to_root_sudo()

        if self._jump_host:
            print(f'[SSH] {self.host} via jump {self._jump_host}: 连接就绪 (auth={self.auth_type}, ssh2nano={self.need_ssh2nano}, root={self.root_method})')
        else:
            print(f'[SSH] {self.host}: 连接就绪 (auth={self.auth_type}, ssh2nano={self.need_ssh2nano}, root={self.root_method})')

    def _read_until_prompt(self, timeout=30):
        """
        从 shell 读取输出直到匹配提示符或超时

        Returns:
            读取到的全部输出文本
        """
        output = ''
        end_time = time.time() + timeout

        while time.time() < end_time:
            if self.shell.recv_ready():
                chunk = self.shell.recv(4096).decode('utf-8', errors='replace')
                output += chunk

                # 检查是否到达提示符
                lines = output.strip().split('\n')
                last_line = lines[-1].strip() if lines else ''
                if self.PROMPT_PATTERN.search(last_line):
                    return output
            else:
                time.sleep(0.1)

        return output

    def _drain_shell(self, max_wait=0.5):
        """非阻塞排空 shell 输出缓冲（不等提示符，最多 max_wait 秒）。

        跳板机隧道下 shell 提示符回显经常不出现（PROMPT_PATTERN 匹配不到），
        逐条命令等待提示符会每条固定烧满超时时间（实测 5.2s/次）。
        marker 机制已确认命令完成，这里只需把残余回显排掉即可。
        """
        output = ''
        end_time = time.time() + max_wait
        quiet_rounds = 0
        while time.time() < end_time:
            if self.shell and self.shell.recv_ready():
                chunk = self.shell.recv(4096).decode('utf-8', errors='replace')
                output += chunk
                quiet_rounds = 0
            else:
                quiet_rounds += 1
                if quiet_rounds >= 2:
                    break
                time.sleep(0.05)
        return output

    def _read_until_pattern(self, pattern, timeout=30):
        """
        从 shell 读取输出直到匹配指定 pattern 或提示符

        Args:
            pattern: 要匹配的正则表达式
            timeout: 超时秒数

        Returns:
            读取到的全部输出文本
        """
        output = ''
        end_time = time.time() + timeout

        while time.time() < end_time:
            if self.shell.recv_ready():
                chunk = self.shell.recv(4096).decode('utf-8', errors='replace')
                output += chunk

                last_line = output.strip().split('\n')[-1].strip()
                if pattern.search(last_line) or self.PROMPT_PATTERN.search(last_line):
                    return output
            else:
                time.sleep(0.1)

        return output

    def _switch_to_root_su(self):
        """通过 su - root 切换到 root"""
        print(f'[SSH] {self.host}: 执行 su - root')
        self.shell.send('su - root\n')

        # 等待密码提示或直接成功（空密码情况）
        output = self._read_until_pattern(self.PASSWORD_PATTERN, timeout=10)

        if self.PASSWORD_PATTERN.search(output.strip().split('\n')[-1].strip()):
            # 收到密码提示，发送密码
            self.shell.send(f'{self.root_password}\n')
            output = self._read_until_prompt(timeout=10)

            # 检查是否切换成功（提示符变为 #）
            last_line = output.strip().split('\n')[-1].strip()
            if 'Permission denied' in output or 'Authentication failure' in output:
                raise Exception(f'{self.host}: su - root 认证失败')

        print(f'[SSH] {self.host}: su - root 成功')

    def _switch_to_root_sudo(self):
        """通过 sudo su 切换到 root"""
        print(f'[SSH] {self.host}: 执行 sudo su')
        self.shell.send('sudo su\n')

        # 等待密码提示或直接成功
        output = self._read_until_pattern(self.PASSWORD_PATTERN, timeout=10)

        if self.PASSWORD_PATTERN.search(output.strip().split('\n')[-1].strip()):
            self.shell.send(f'{self.root_password}\n')
            output = self._read_until_prompt(timeout=10)

            if 'incorrect password' in output.lower() or 'not in the sudoers' in output:
                raise Exception(f'{self.host}: sudo su 认证失败')

        # 可能 sudo 免密直接就成功了，等待提示符
        output = self._read_until_prompt(timeout=5)
        print(f'[SSH] {self.host}: sudo su 成功')

    def _ensure_connected(self):
        """确保连接存活，断开则重连"""
        if self.client is None or self.shell is None:
            self._full_connect()
            return

        try:
            transport = self.client.get_transport()
            if transport is None or not transport.is_active():
                raise Exception('transport inactive')
            if self.shell.closed:
                raise Exception('shell closed')
        except Exception:
            # 需要重连
            self.close()
            for attempt in range(3):
                try:
                    self._full_connect()
                    return
                except Exception:
                    if attempt < 2:
                        time.sleep(2)
            raise Exception(f'{self.host}: SSH 重连失败，已尝试 3 次')

    def test_connection(self):
        """测试连接是否正常"""
        try:
            self._ensure_connected()
            # 使用 run_command（独立 channel）而非 exec_command（invoke_shell）
            # invoke_shell 在跳板机隧道场景下可能不工作
            rc, out = self.run_command('echo connection_ok', timeout=10)
            return rc == 0 and 'connection_ok' in out
        except Exception:
            return False

    def exec_command(self, command, timeout=3600):
        """
        在 root shell 中执行命令

        通过 invoke_shell 发送命令，解析输出和返回码。

        Args:
            command: 命令字符串
            timeout: 超时时间（秒），默认 3600

        Returns:
            (return_code, stdout_output)
        """
        self._ensure_connected()

        # 先排空上次命令的残余回显，避免污染本次输出解析
        self._drain_shell(max_wait=0.2)

        # 用唯一标记分隔命令输出
        marker = f'__CMD_DONE_{id(command)}_{int(time.time())}__'

        # 发送命令，紧跟 echo 返回码和标记
        # 如果命令以 & 结尾（后台运行），用 \n 替代 ; 避免语法错误
        if command.rstrip().endswith('&'):
            full_cmd = f'{command}\necho "{marker}_RC_$?"'
        else:
            full_cmd = f'{command}; echo "{marker}_RC_$?"'
        self.shell.send(full_cmd + '\n')

        # 读取输出直到看到标记
        output = ''
        end_time = time.time() + timeout

        while time.time() < end_time:
            if self.shell.recv_ready():
                chunk = self.shell.recv(65536).decode('utf-8', errors='replace')
                output += chunk

                if marker in output:
                    break
            else:
                time.sleep(0.2)
        else:
            raise Exception(f'命令执行超时({timeout}s): {command[:80]}')

        # 解析返回码
        return_code = -1
        lines = output.split('\n')
        clean_lines = []
        for line in lines:
            if marker in line:
                # 提取返回码: __CMD_DONE_xxx_RC_0
                try:
                    rc_str = line.split(f'{marker}_RC_')[1].strip()
                    return_code = int(rc_str.split()[0])  # 去掉可能的尾随字符
                except (IndexError, ValueError):
                    return_code = -1
            elif line.strip() == full_cmd.strip():
                # 跳过命令回显
                continue
            else:
                clean_lines.append(line)

        # 清理输出：去掉首尾空行
        stdout_output = '\n'.join(clean_lines).strip()

        # 短排空残余回显（跳板机下提示符回显常不出现，
        # 不再等 prompt——实测每条命令固定多耗 5s）
        self._drain_shell(max_wait=0.5)

        return return_code, stdout_output

    def send_command_no_wait(self, command):
        """
        通过 shell 发送命令，不等待返回。
        用于执行长时间运行的命令（如 FIO），由调用方自行检测完成。
        """
        self._ensure_connected()
        self.shell.send(command + '\n')

    def run_command(self, command, timeout=30):
        """
        通过独立 channel 执行命令（非交互式）。
        每次调用创建新的 session，不与其他命令互相干扰。

        对于需要 root 的场景，自动包装 sudo/su 前缀。

        Returns:
            tuple: (exit_code, stdout_str)
        """
        if not self.client:
            raise Exception('SSH 未连接')

        # ssh2nano 模式下降级到 shell
        if self.need_ssh2nano:
            return self.exec_command(command, timeout)

        # root 方法处理
        actual_cmd = command
        if self.root_method == 'sudo':
            actual_cmd = f'sudo {command}'
        elif self.root_method == 'su':
            # su 需要交互式 shell，降级到 invoke_shell 方式
            return self.exec_command(command, timeout)

        # 使用 exec_command（独立 channel），遇 SSH 断连/通道超时重试+重连
        # 远端用 timeout 限制命令执行时间，本地用 max_out 限制输出大小
        max_out = 4 * 1024 * 1024  # 4MB 输出上限
        last_error = None
        for attempt in range(3):
            try:
                # 每次尝试前确保连接存活（覆盖 transport 断连场景）
                self._ensure_connected()
                stdin, stdout, stderr = self.client.exec_command(
                    f'timeout {timeout} {actual_cmd}', timeout=timeout)
                try:
                    # 给 channel 的 socket 设超时，防止 VPN 断连后 recv() 永久阻塞
                    stdout.channel.settimeout(timeout)
                    exit_code = stdout.channel.recv_exit_status()
                    output = stdout.read(max_out).decode('utf-8', errors='replace')
                    err_output = stderr.read(max_out).decode('utf-8', errors='replace')
                finally:
                    # 显式关闭 channel，防止 session 泄漏导致 MaxSessions 耗尽
                    for f in (stdin, stdout, stderr):
                        try:
                            f.close()
                        except Exception:
                            pass
                    try:
                        stdout.channel.close()
                    except Exception:
                        pass

                # 合并 stdout 和 stderr
                if err_output and not output:
                    output = err_output

                return exit_code, output.strip()
            except (paramiko.SSHException, paramiko.ChannelException,
                    socket.timeout, EOFError, AttributeError) as e:
                last_error = e
                logger.warning(f'[run_command] SSH 异常 (attempt {attempt+1}/3): {e}')
                if attempt < 2:
                    time.sleep(2 * (attempt + 1))
                    # 重连以清除所有积压的 session / 恢复 transport
                    try:
                        self.close()
                    except Exception:
                        pass
                    try:
                        self._full_connect()
                    except Exception as conn_err:
                        logger.warning(f'[run_command] 重连失败 (attempt {attempt+1}): {conn_err}')
                        if attempt < 2:
                            time.sleep(3)
                    continue
                continue

        raise Exception(f'run_command 通道打开失败(已重试3次): {last_error}')

    def run_command_async(self, command, timeout=None):
        """
        通过独立 channel 执行命令，不等待完成。
        用于 nohup 后台启动 FIO 等场景。

        Returns:
            paramiko.Channel: 可用于后续检查状态
        """
        if not self.client:
            raise Exception('SSH 未连接')

        # ssh2nano 或 su 模式降级到 shell
        if self.need_ssh2nano or self.root_method == 'su':
            self.send_command_no_wait(command)
            return None

        actual_cmd = command
        if self.root_method == 'sudo':
            actual_cmd = f'sudo {command}'

        # open_session 可能因 MaxSessions 耗尽或 transport 断连而失败，增加重试
        channel = None
        last_error = None
        for attempt in range(3):
            try:
                self._ensure_connected()
                transport = self.client.get_transport()
                channel = transport.open_session()
                break
            except (paramiko.SSHException, socket.timeout, AttributeError) as e:
                last_error = e
                logger.warning(f'[run_command_async] open_session 异常 (attempt {attempt+1}/3): {e}')
                if attempt < 2:
                    time.sleep(2 * (attempt + 1))
                    try:
                        self.close()
                    except Exception:
                        pass
                    try:
                        self._full_connect()
                    except Exception as conn_err:
                        logger.warning(f'[run_command_async] 重连失败: {conn_err}')
                    continue
                continue
        if channel is None:
            raise Exception(f'run_command_async open_session 失败(已重试3次): {last_error}')
        if timeout:
            channel.settimeout(timeout)
        channel.exec_command(actual_cmd)

        return channel

    def read_available(self):
        """读取 shell 当前可用的输出（非阻塞）"""
        output = ''
        while self.shell.recv_ready():
            output += self.shell.recv(4096).decode('utf-8', errors='replace')
        return output

    def download_file(self, remote_path, local_path, max_retries=2):
        """通过 SFTP 下载远端文件到本地路径，下载后校验文件大小"""
        if not self.client:
            raise Exception('SSH 未连接')
        for attempt in range(1, max_retries + 1):
            sftp = self.client.open_sftp()
            try:
                remote_stat = sftp.stat(remote_path)
                remote_size = remote_stat.st_size
                if remote_size == 0:
                    raise FileNotFoundError(f'远端文件为空(0字节): {remote_path}')
                sftp.get(remote_path, local_path)
            except FileNotFoundError:
                raise FileNotFoundError(f'远端文件不存在: {remote_path}')
            finally:
                sftp.close()
            local_size = os.path.getsize(local_path)
            if local_size == remote_size:
                return local_size
            else:
                logger.warning(
                    f'[download_file] 大小不匹配: 远端={remote_size}, 本地={local_size}, '
                    f'尝试 {attempt}/{max_retries}')
        raise RuntimeError(
            f'文件下载失败: {remote_path} -> {local_path}, '
            f'远端大小={remote_size}, 本地校验不通过')

    def upload_file(self, local_path, remote_path, max_retries=2):
        """通过 SFTP 上传文件到远程节点，上传后校验文件大小"""
        if not self.client:
            raise Exception('SSH 未连接')
        local_size = os.path.getsize(local_path)
        if local_size == 0:
            raise FileNotFoundError(f'本地文件为空(0字节): {local_path}')
        for attempt in range(1, max_retries + 1):
            sftp = self.client.open_sftp()
            try:
                sftp.put(local_path, remote_path)
                # 确保 Linux 端文件有可读可执行权限（Windows SFTP 上传可能丢失权限）
                try:
                    sftp.chmod(remote_path, 0o755)
                except Exception:
                    pass  # chmod 失败不阻断上传流程
            finally:
                sftp.close()
            rc, size_out = self.run_command(f'stat -c %s {remote_path} 2>/dev/null || echo FAIL', timeout=10)
            if rc == 0 and size_out.strip() != 'FAIL':
                remote_size = int(size_out.strip())
                if remote_size == local_size:
                    return
                else:
                    logger.warning(f'[upload_file] 大小不匹配: 本地={local_size}, 远端={remote_size}, '
                                   f'尝试 {attempt}/{max_retries}')
            else:
                logger.warning(f'[upload_file] 无法获取远端文件大小, 尝试 {attempt}/{max_retries}')
        raise RuntimeError(f'文件上传失败: {local_path} -> {remote_path}, '
                           f'本地大小={local_size}, 远端校验不通过(可能为0字节)')

    def read_file(self, remote_path, max_size=50*1024*1024, chunk_size=1024*1024, return_bytes=False):
        """
        通过 SFTP 读取远端文件内容，支持大文件

        Args:
            remote_path: 远端文件路径
            max_size: 最大允许读取的文件大小（字节），默认 50MB
            chunk_size: 分块大小（字节），默认 1MB
            return_bytes: 是否返回原始字节（用于二进制文件如 tar.gz）

        Returns:
            文件内容字符串（默认）或字节（return_bytes=True）

        Raises:
            Exception: 文件过大或读取失败
        """
        self._ensure_connected()
        sftp = None
        try:
            sftp = self.client.open_sftp()
            stat = sftp.stat(remote_path)
            size = stat.st_size

            if size == 0:
                return b'' if return_bytes else ''

            if max_size is not None and size > max_size:
                raise Exception(f'远端文件过大: {size} bytes > {max_size} bytes, remote_path={remote_path}')

            chunks = []
            with sftp.open(remote_path, 'rb') as f:
                while True:
                    chunk = f.read(chunk_size)
                    if not chunk:
                        break
                    chunks.append(chunk)

            raw = b''.join(chunks)
            return raw if return_bytes else raw.decode('utf-8', errors='replace')

        except FileNotFoundError:
            raise FileNotFoundError(f'远端文件不存在: {remote_path}')
        except IOError as e:
            raise Exception(f'SFTP 读取文件失败: {remote_path}, error={e}')
        finally:
            if sftp is not None:
                try:
                    sftp.close()
                except Exception:
                    pass

    def read_files_batch(self, remote_paths, max_size=50*1024*1024, chunk_size=1024*1024):
        """
        通过单次 SFTP 会话批量读取多个远端文件

        Args:
            remote_paths: 远端文件路径列表
            max_size: 单文件最大允许读取大小（字节），默认 50MB
            chunk_size: 分块大小（字节），默认 1MB

        Returns:
            dict: {remote_path: content_or_None}，文件不存在或读取失败时值为 None
        """
        self._ensure_connected()
        sftp = None
        results = {}
        try:
            sftp = self.client.open_sftp()
            for remote_path in remote_paths:
                try:
                    stat = sftp.stat(remote_path)
                    size = stat.st_size

                    if size == 0:
                        results[remote_path] = ''
                        continue

                    if max_size is not None and size > max_size:
                        results[remote_path] = None
                        continue

                    chunks = []
                    with sftp.open(remote_path, 'rb') as f:
                        while True:
                            chunk = f.read(chunk_size)
                            if not chunk:
                                break
                            chunks.append(chunk)

                    results[remote_path] = b''.join(chunks).decode('utf-8', errors='replace')
                except FileNotFoundError:
                    results[remote_path] = None
                except IOError as e:
                    logger.warning(f'[read_files_batch] SFTP 读取失败: {remote_path}, error={e}')
                    results[remote_path] = None
                except Exception as e:
                    logger.warning(f'[read_files_batch] 读取异常: {remote_path}, error={e}')
                    results[remote_path] = None
        finally:
            if sftp is not None:
                try:
                    sftp.close()
                except Exception:
                    pass
        return results

    def close(self):
        """关闭连接"""
        if self.shell:
            try:
                self.shell.close()
            except Exception:
                pass
            self.shell = None

        if self.client:
            try:
                self.client.close()
            except Exception:
                pass
            self.client = None

        # 清理跳板机连接
        if self._jump_channel:
            try:
                self._jump_channel.close()
            except Exception:
                pass
            self._jump_channel = None
        if self._jump_client:
            try:
                self._jump_client.close()
            except Exception:
                pass
            self._jump_client = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()
        return False
