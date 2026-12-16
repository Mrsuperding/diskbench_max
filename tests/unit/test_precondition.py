# -*- coding: utf-8 -*-
"""
_run_precondition 方法单元测试

覆盖：
- UT-01: precondition=0 时直接返回
- UT-02: 继承 scenario 的 iodepth/numjobs/size/direct/ioengine
- UT-03: time_based=1 + runtime>0 时 jobfile 包含 runtime + time_based
- UT-04: time_based=0 时 jobfile 不包含 runtime/time_based，保留 size 驱动
- UT-05: SSH 超时随 runtime * passes + 300 调整
- UT-06: 无 runtime 时 SSH 超时保持 7200
- UT-07: precondition_bs 优先于 scenario bs
- UT-08: randwrite 模式 + rwmixread 继承
- UT-09: offset 和 extra_opts 继承
- UT-10: 多 passes 正确循环
"""
import unittest
from unittest.mock import MagicMock, patch
import base64


class TestRunPrecondition(unittest.TestCase):
    """_run_precondition 方法测试"""

    def _make_engine(self):
        """创建 TaskEngine 实例（mock 掉 __init__）"""
        with patch.object(
            __import__('services.task_engine.orchestrator', fromlist=['TaskEngine']).TaskEngine,
            '__init__', lambda self: None
        ):
            from services.task_engine.orchestrator import TaskEngine
            engine = TaskEngine()
            engine._log = MagicMock()
            return engine

    def _capture_jobfile(self, ssh_mock):
        """从 ssh.exec_command 调用中提取上传的 jobfile 内容"""
        # 第一次 exec_command 是 echo <base64> | base64 -d > path
        upload_call = ssh_mock.exec_command.call_args_list[0]
        cmd_str = upload_call[0][0]
        # 提取 base64 部分
        parts = cmd_str.split()
        b64_str = parts[1]  # echo <b64> | ...
        decoded = base64.b64decode(b64_str).decode()
        return decoded

    # ---- UT-01 ----
    def test_precondition_zero_returns_immediately(self):
        """UT-01: precondition=0 时直接返回，不执行任何 SSH 命令"""
        engine = self._make_engine()
        ssh = MagicMock()
        scenario = {'precondition': 0}

        engine._run_precondition(1, '/dev/sdb', scenario, ssh)

        ssh.exec_command.assert_not_called()

    # ---- UT-02 ----
    def test_inherits_scenario_io_params(self):
        """UT-02: precondition jobfile 继承 scenario 的 iodepth/numjobs/size/direct/ioengine"""
        engine = self._make_engine()
        ssh = MagicMock()
        ssh.exec_command.return_value = (0, 'PRECOND_DONE\n')
        scenario = {
            'precondition': 1,
            'precondition_bs': '1M',
            'precondition_passes': 1,
            'iodepth': 64,
            'numjobs': 4,
            'size': '50%',
            'direct': 0,
            'ioengine': 'io_uring',
            'time_based': 0,
            'runtime': 0,
        }

        engine._run_precondition(1, '/dev/sdb', scenario, ssh)

        jobfile = self._capture_jobfile(ssh)
        self.assertIn('iodepth=64', jobfile)
        self.assertIn('numjobs=4', jobfile)
        self.assertIn('size=50%', jobfile)
        self.assertIn('direct=0', jobfile)
        self.assertIn('ioengine=io_uring', jobfile)
        # 不应有硬编码的 iodepth=32
        self.assertNotIn('iodepth=32', jobfile)
        self.assertNotIn('numjobs=1', jobfile)

    # ---- UT-03 ----
    def test_time_based_with_runtime_in_jobfile(self):
        """UT-03: time_based=1 + runtime>0 时 jobfile 包含 runtime 和 time_based"""
        engine = self._make_engine()
        ssh = MagicMock()
        ssh.exec_command.return_value = (0, 'PRECOND_DONE\n')
        scenario = {
            'precondition': 1,
            'precondition_bs': '1M',
            'precondition_passes': 1,
            'iodepth': 32,
            'numjobs': 1,
            'size': '100%',
            'direct': 1,
            'ioengine': 'libaio',
            'time_based': 1,
            'runtime': 3600,
        }

        engine._run_precondition(1, '/dev/sdb', scenario, ssh)

        jobfile = self._capture_jobfile(ssh)
        self.assertIn('runtime=3600', jobfile)
        self.assertIn('time_based=1', jobfile)

    # ---- UT-04 ----
    def test_no_time_based_keeps_size_driven(self):
        """UT-04: time_based=0 时 jobfile 不包含 runtime/time_based，保留 size 驱动"""
        engine = self._make_engine()
        ssh = MagicMock()
        ssh.exec_command.return_value = (0, 'PRECOND_DONE\n')
        scenario = {
            'precondition': 1,
            'precondition_bs': '1M',
            'precondition_passes': 1,
            'iodepth': 32,
            'numjobs': 1,
            'size': '100%',
            'direct': 1,
            'ioengine': 'libaio',
            'time_based': 0,
            'runtime': 3600,  # 即使有 runtime，time_based=0 也不加
        }

        engine._run_precondition(1, '/dev/sdb', scenario, ssh)

        jobfile = self._capture_jobfile(ssh)
        self.assertNotIn('runtime=3600', jobfile)
        self.assertNotIn('time_based=1', jobfile)
        self.assertIn('size=100%', jobfile)

    # ---- UT-05 ----
    def test_ssh_timeout_with_runtime(self):
        """UT-05: time_based=1 + runtime>0 时 SSH 超时 = runtime * passes + 300"""
        engine = self._make_engine()
        ssh = MagicMock()
        ssh.exec_command.return_value = (0, 'PRECOND_DONE\n')
        scenario = {
            'precondition': 1,
            'precondition_bs': '1M',
            'precondition_passes': 3,
            'iodepth': 32,
            'numjobs': 1,
            'size': '100%',
            'direct': 1,
            'ioengine': 'libaio',
            'time_based': 1,
            'runtime': 600,
        }

        engine._run_precondition(1, '/dev/sdb', scenario, ssh)

        # 找到 fio 执行命令的调用（第二次 exec_command，含 PRECOND_DONE）
        fio_call = ssh.exec_command.call_args_list[1]
        timeout = fio_call[1]['timeout']
        self.assertEqual(timeout, 600 * 3 + 300)  # 2100

    # ---- UT-06 ----
    def test_ssh_timeout_without_runtime(self):
        """UT-06: 无 time_based 时 SSH 超时保持 7200"""
        engine = self._make_engine()
        ssh = MagicMock()
        ssh.exec_command.return_value = (0, 'PRECOND_DONE\n')
        scenario = {
            'precondition': 1,
            'precondition_bs': '1M',
            'precondition_passes': 1,
            'iodepth': 32,
            'numjobs': 1,
            'size': '100%',
            'direct': 1,
            'ioengine': 'libaio',
            'time_based': 0,
            'runtime': 0,
        }

        engine._run_precondition(1, '/dev/sdb', scenario, ssh)

        fio_call = ssh.exec_command.call_args_list[1]
        timeout = fio_call[1]['timeout']
        self.assertEqual(timeout, 7200)

    # ---- UT-07 ----
    def test_precondition_bs_overrides_scenario_bs(self):
        """UT-07: precondition_bs 优先于 scenario bs"""
        engine = self._make_engine()
        ssh = MagicMock()
        ssh.exec_command.return_value = (0, 'PRECOND_DONE\n')
        scenario = {
            'precondition': 1,
            'precondition_bs': '4k',   # 预写用 4k
            'bs': '128k',               # 场景 bs 是 128k
            'precondition_passes': 1,
            'iodepth': 32,
            'numjobs': 1,
            'size': '100%',
            'direct': 1,
            'ioengine': 'libaio',
            'time_based': 0,
            'runtime': 0,
        }

        engine._run_precondition(1, '/dev/sdb', scenario, ssh)

        jobfile = self._capture_jobfile(ssh)
        self.assertIn('bs=4k', jobfile)
        self.assertNotIn('bs=128k', jobfile)

    # ---- UT-08 ----
    def test_randwrite_with_rwmixread(self):
        """UT-08: randwrite 模式（precondition=2）不添加 rwmixread（randwrite 不是 randrw）"""
        engine = self._make_engine()
        ssh = MagicMock()
        ssh.exec_command.return_value = (0, 'PRECOND_DONE\n')
        scenario = {
            'precondition': 2,  # randwrite
            'precondition_bs': '1M',
            'precondition_passes': 1,
            'iodepth': 32,
            'numjobs': 1,
            'size': '100%',
            'direct': 1,
            'ioengine': 'libaio',
            'rwmixread': 70,
            'time_based': 0,
            'runtime': 0,
        }

        engine._run_precondition(1, '/dev/sdb', scenario, ssh)

        jobfile = self._capture_jobfile(ssh)
        self.assertIn('rw=randwrite', jobfile)
        # randwrite 不是 randrw/rw/readwrite，不应有 rwmixread
        self.assertNotIn('rwmixread', jobfile)

    # ---- UT-09 ----
    def test_offset_and_extra_opts_inherited(self):
        """UT-09: offset 和 extra_opts 从 scenario 继承"""
        engine = self._make_engine()
        ssh = MagicMock()
        ssh.exec_command.return_value = (0, 'PRECOND_DONE\n')
        scenario = {
            'precondition': 1,
            'precondition_bs': '1M',
            'precondition_passes': 1,
            'iodepth': 32,
            'numjobs': 1,
            'size': '100%',
            'direct': 1,
            'ioengine': 'libaio',
            'offset': '1G',
            'extra_opts': '--norandommap --invalidate=0',
            'time_based': 0,
            'runtime': 0
        }

        engine._run_precondition(1, '/dev/sdb', scenario, ssh)

        jobfile = self._capture_jobfile(ssh)
        self.assertIn('offset=1G', jobfile)
        self.assertIn('norandommap', jobfile)
        self.assertIn('invalidate=0', jobfile)

    # ---- UT-10 ----
    def test_multiple_passes_loops_correctly(self):
        """UT-10: 多 passes 正确循环，每轮上传+执行+清理"""
        engine = self._make_engine()
        ssh = MagicMock()
        ssh.exec_command.return_value = (0, 'PRECOND_DONE\n')
        scenario = {
            'precondition': 1,
            'precondition_bs': '1M',
            'precondition_passes': 3,
            'iodepth': 32,
            'numjobs': 1,
            'size': '100%',
            'direct': 1,
            'ioengine': 'libaio',
            'time_based': 0,
            'runtime': 0,
        }

        engine._run_precondition(1, '/dev/sdb', scenario, ssh)

        # 每轮 3 次 exec_command: upload + fio + cleanup
        # 3 passes = 9 calls
        self.assertEqual(ssh.exec_command.call_count, 9)

        # 验证每轮的 jobfile 路径不同
        upload_calls = [ssh.exec_command.call_args_list[i * 3] for i in range(3)]
        for i, call in enumerate(upload_calls):
            cmd = call[0][0]
            self.assertIn(f'precond_p{i}.job', cmd)

    # ---- UT-11: default values when scenario lacks params ----
    def test_defaults_when_scenario_lacks_params(self):
        """UT-11: scenario 缺少 IO 参数时使用合理默认值"""
        engine = self._make_engine()
        ssh = MagicMock()
        ssh.exec_command.return_value = (0, 'PRECOND_DONE\n')
        scenario = {
            'precondition': 1,
            'precondition_bs': '1M',
            'precondition_passes': 1,
            # 不提供 iodepth/numjobs/size/direct/ioengine
            'time_based': 0,
            'runtime': 0,
        }

        engine._run_precondition(1, '/dev/sdb', scenario, ssh)

        jobfile = self._capture_jobfile(ssh)
        self.assertIn('iodepth=32', jobfile)   # default
        self.assertIn('numjobs=1', jobfile)    # default
        self.assertIn('size=100%', jobfile)    # default
        self.assertIn('direct=1', jobfile)     # default
        self.assertIn('ioengine=libaio', jobfile)  # default

    # ---- UT-12: log message includes all params ----
    def test_log_includes_all_params(self):
        """UT-12: 开始日志包含所有实际使用的 IO 参数"""
        engine = self._make_engine()
        ssh = MagicMock()
        ssh.exec_command.return_value = (0, 'PRECOND_DONE\n')
        scenario = {
            'precondition': 1,
            'precondition_bs': '1M',
            'precondition_passes': 2,
            'iodepth': 64,
            'numjobs': 4,
            'size': '50%',
            'direct': 1,
            'ioengine': 'io_uring',
            'time_based': 1,
            'runtime': 1800,
        }

        engine._run_precondition(1, '/dev/sdb', scenario, ssh)

        # 检查日志中包含所有参数
        log_calls = [str(c) for c in engine._log.call_args_list]
        start_log = log_calls[0]
        self.assertIn('iodepth=64', start_log)
        self.assertIn('numjobs=4', start_log)
        self.assertIn('size=50%', start_log)
        self.assertIn('ioengine=io_uring', start_log)
        self.assertIn('runtime=1800', start_log)
        self.assertIn('time_based=1', start_log)
        self.assertIn('passes=2', start_log)


if __name__ == '__main__':
    unittest.main()
