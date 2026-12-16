# -*- coding: utf-8 -*-
"""
SSH 公共工具函数
从 routes/nodes.py 提取 build_ssh_from_node，供 nodes.py 和 execution_engine.py 共用
（教训 #45：同一逻辑不要多份实现）
"""
from services import SSHService
from models.jump_host import JumpHostModel


def build_ssh_from_node(node_dict):
    """从节点字典构建 SSHService

    Args:
        node_dict: 节点信息字典，需包含 host/username 等字段

    Returns:
        SSHService 实例
    """
    jump_kwargs = {}
    jump_host_id = node_dict.get('jump_host_id')
    if jump_host_id:
        jh = JumpHostModel.get_credentials(jump_host_id)
        if jh:
            jump_kwargs = {
                'jump_host': jh['host'],
                'jump_port': jh.get('port', 22),
                'jump_username': jh['username'],
                'jump_password': jh.get('password', ''),
                'jump_auth_type': jh.get('auth_type', 'password'),
                'jump_key_file': jh.get('key_file_path', ''),
                'jump_key_passphrase': jh.get('key_passphrase', ''),
            }
    return SSHService(
        host=node_dict['host'],
        username=node_dict['username'],
        password=node_dict.get('password', ''),
        port=node_dict.get('port', 22),
        auth_type=node_dict.get('auth_type', 'password'),
        key_file_path=node_dict.get('key_file_path', ''),
        key_passphrase=node_dict.get('key_passphrase', ''),
        need_ssh2nano=bool(node_dict.get('need_ssh2nano', 0)),
        root_method=node_dict.get('root_method', 'none'),
        root_password=node_dict.get('root_password', ''),
        **jump_kwargs,
    )
