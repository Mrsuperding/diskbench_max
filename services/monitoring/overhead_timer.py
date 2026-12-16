# -*- coding: utf-8 -*-
"""
分阶段耗时度量器
记录子任务执行各阶段耗时，检测额外开销占比并告警
"""
import time
import logging
from typing import Optional, Dict

logger = logging.getLogger(__name__)


class OverheadTimer:
    """子任务执行耗时度量器"""

    def __init__(self, sub_task_id: int, effective_runtime: int):
        self._sub_task_id = sub_task_id
        self._effective_runtime = effective_runtime
        self._phases: Dict[str, float] = {}
        self._current_phase: Optional[str] = None
        self._phase_start: Optional[float] = None
        self._anomalies: list = []

    def start_phase(self, phase_name: str) -> None:
        if self._current_phase is not None:
            self.end_phase(self._current_phase)
        self._current_phase = phase_name
        self._phase_start = time.monotonic()

    def end_phase(self, phase_name: str) -> float:
        if phase_name not in self._phases and self._current_phase != phase_name:
            return 0.0
        if self._current_phase != phase_name:
            return self._phases.get(phase_name, 0.0)
        elapsed = time.monotonic() - self._phase_start
        if elapsed < 0 or elapsed > 3600:
            self._anomalies.append(phase_name)
            logger.warning(f'[OverheadTimer] subtask={self._sub_task_id} 计时异常: {phase_name}={elapsed:.3f}s')
        self._phases[phase_name] = elapsed
        self._current_phase = None
        self._phase_start = None
        return elapsed

    def skip_phase(self, phase_name: str) -> None:
        self._phases[phase_name] = 0.0

    def summary(self) -> str:
        deploy = self._phases.get('deploy_check', 0.0)
        ssh = self._phases.get('ssh_connect', 0.0)
        fio = self._phases.get('fio_run', 0.0)
        collect = self._phases.get('data_collect', 0.0)
        db = self._phases.get('db_write', 0.0)
        total = sum(self._phases.values())
        anomaly_mark = ' [计时异常]' if self._anomalies else ''
        return (f'[耗时统计] subtask={self._sub_task_id} '
                f'部署={deploy:.1f}s SSH={ssh:.1f}s FIO={fio:.1f}s '
                f'采集={collect:.1f}s 入库={db:.1f}s 总开销={total:.1f}s{anomaly_mark}')

    def check_overhead_alert(self) -> Optional[str]:
        total = sum(self._phases.values())
        fio_run = self._phases.get('fio_run', 0.0)
        overhead = total - fio_run
        if self._effective_runtime > 0 and overhead > self._effective_runtime * 0.3:
            pct = overhead / self._effective_runtime * 100
            return (f'[性能告警] 额外开销占比超过30%: 额外={overhead:.1f}s, '
                    f'runtime={self._effective_runtime}s, 占比={pct:.0f}%')
        return None

    def to_dict(self) -> dict:
        return {
            'sub_task_id': self._sub_task_id,
            'deploy_check': round(self._phases.get('deploy_check', 0.0), 3),
            'ssh_connect': round(self._phases.get('ssh_connect', 0.0), 3),
            'fio_run': round(self._phases.get('fio_run', 0.0), 3),
            'data_collect': round(self._phases.get('data_collect', 0.0), 3),
            'db_write': round(self._phases.get('db_write', 0.0), 3),
            'total_overhead': round(sum(self._phases.values()), 3),
        }
