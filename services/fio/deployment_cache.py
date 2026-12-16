# -*- coding: utf-8 -*-
"""
部署状态缓存
缓存 FIO 部署检查结果（fio_path, version, ioengine），同节点后续子任务跳过部署检查
"""
from dataclasses import dataclass, field
from typing import Optional, Dict, List, Tuple


@dataclass
class NodeDeployInfo:
    """节点部署信息"""
    fio_path: str
    fio_version: Tuple[int, int]
    ioengine: str
    checked_at: str
    devices_ok: List[str] = field(default_factory=list)


class DeploymentCache:
    """节点级部署状态缓存"""

    def __init__(self):
        self._cache: Dict[int, NodeDeployInfo] = {}

    def save(self, node_id: int, info: NodeDeployInfo) -> None:
        self._cache[node_id] = info

    def get(self, node_id: int) -> Optional[NodeDeployInfo]:
        return self._cache.get(node_id)

    def has(self, node_id: int) -> bool:
        return node_id in self._cache

    def invalidate(self, node_id: int) -> None:
        self._cache.pop(node_id, None)
