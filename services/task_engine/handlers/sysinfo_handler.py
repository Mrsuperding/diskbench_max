# -*- coding: utf-8 -*-
"""
系统信息采集 Handler

参照 Diskbench PreparePerfmonHost + sysinfo.sh:
在任务执行前采集系统拓扑信息（CPU/内存/NUMA/网卡/存储），
用于环境快照和问题定位。
"""
from services.task_engine.handlers.base import Handler, StepStatus
from models.database import get_db_connection


class SysinfoHandler(Handler):
    name = 'sysinfo'
    description = '系统信息采集（CPU/内存/NUMA/网卡/存储）'

    SYSINFO_COMMANDS = {
        'cpu': 'lscpu',
        'memory': 'free -h',
        'numa': 'numactl --hardware 2>/dev/null || echo NUMA_NOT_AVAILABLE',
        'nic': 'ip -o link show | grep -v lo',
        'storage': 'lsblk -d -o NAME,SIZE,TYPE,ROTA,MODEL',
        'kernel': 'uname -a',
        'os': 'cat /etc/os-release 2>/dev/null || cat /etc/redhat-release 2>/dev/null || echo UNKNOWN',
        'interrupts': 'cat /proc/interrupts | head -20',
    }

    def execute(self, ctx):
        sub_tasks = ctx.sub_tasks
        task_id = ctx.task_id
        collected_nodes = set()
        engine = ctx.get('engine')

        for st in sub_tasks:
            node_id = st['node_id']
            if node_id in collected_nodes:
                continue

            ssh = None
            try:
                ssh = engine._build_ssh(st)
                if not ssh or not ssh.test_connection():
                    ctx.log(f'[Sysinfo] 节点 {st["host"]} SSH 失败，跳过系统信息采集')
                    continue

                sysinfo = {}
                for key, cmd in self.SYSINFO_COMMANDS.items():
                    try:
                        rc, out = ssh.run_command(cmd, timeout=15)
                        sysinfo[key] = out.strip() if rc == 0 else f'CMD_FAILED(rc={rc})'
                    except Exception as e:
                        sysinfo[key] = f'ERROR: {str(e)[:80]}'

                self._save_sysinfo(task_id, node_id, st.get('host', ''), sysinfo)
                collected_nodes.add(node_id)
                ctx.log(f'[Sysinfo] 节点 {st["host"]} 系统信息采集完成')
            except Exception as e:
                ctx.log(f'[Sysinfo] 节点 {st.get("host", "?")} 采集异常: {str(e)[:80]}')
            finally:
                if ssh:
                    try:
                        ssh.close()
                    except Exception:
                        pass

    def _save_sysinfo(self, task_id, node_id, host, sysinfo):
        import json
        conn = get_db_connection()
        try:
            conn.execute('''
                INSERT INTO task_sysinfo (task_id, node_id, host, sysinfo_json, collected_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(task_id, node_id) DO UPDATE SET
                    sysinfo_json = excluded.sysinfo_json,
                    collected_at = excluded.collected_at
            ''', (task_id, node_id, host, json.dumps(sysinfo, ensure_ascii=False),
                  __import__('datetime').datetime.now().strftime('%Y-%m-%d %H:%M:%S')))
            conn.commit()
        except Exception:
            pass
        finally:
            conn.close()

    def on_failure(self):
        return 'skip'
