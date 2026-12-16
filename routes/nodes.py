# -*- coding: utf-8 -*-
"""节点管理路由"""
import os
from flask import Blueprint, render_template, request, redirect, url_for, flash, jsonify
from config import Config
from models import NodeModel, JumpHostModel
from services import SSHService
from services.ssh.utils import build_ssh_from_node

nodes_bp = Blueprint('nodes', __name__)


@nodes_bp.route('/nodes', endpoint='nodes_page')
def nodes_page():
    """节点管理页面"""
    nodes = NodeModel.get_all()
    jump_hosts = JumpHostModel.get_all_brief()
    return render_template('nodes.html', nodes=nodes, jump_hosts=jump_hosts)


@nodes_bp.route('/api/nodes', endpoint='api_nodes_list')
def api_nodes_list():
    """节点列表 JSON API（支持关键字搜索）"""
    keyword = request.args.get('keyword', '').strip()
    nodes = NodeModel.get_all(keyword=keyword if keyword else None)
    return jsonify({'success': True, 'nodes': nodes, 'total': len(nodes)})


@nodes_bp.route('/nodes/add', methods=['POST'], endpoint='nodes_add')
def nodes_add():
    """添加节点"""
    try:
        name = request.form.get('name')
        host = request.form.get('host')
        port = request.form.get('port', 22)
        auth_type = request.form.get('auth_type', 'password')
        username = request.form.get('username')
        password = request.form.get('password', '')
        key_passphrase = request.form.get('key_passphrase', '')
        need_ssh2nano = 1 if request.form.get('need_ssh2nano') else 0
        root_method = request.form.get('root_method', 'none')
        root_password = request.form.get('root_password', '')
        jump_host_id = request.form.get('jump_host_id', '')

        # 处理密钥文件上传
        key_file_path = ''
        if auth_type == 'key':
            key_file = request.files.get('key_file')
            if key_file and key_file.filename:
                keys_dir = os.path.join(Config.DATA_DIR, 'keys')
                os.makedirs(keys_dir, exist_ok=True)
                safe_filename = f'{host.replace(".", "_")}_{key_file.filename}'
                key_file_path = os.path.join(keys_dir, safe_filename)
                key_file.save(key_file_path)

        NodeModel.create(
            name, host, int(port), auth_type, username, password,
            key_file_path, key_passphrase, need_ssh2nano,
            root_method, root_password, jump_host_id=int(jump_host_id) if jump_host_id else None
        )
        flash('节点添加成功', 'success')
    except Exception as e:
        flash(f'节点添加失败: {str(e)}', 'danger')

    return redirect(url_for('nodes.nodes_page'))


@nodes_bp.route('/nodes/edit', methods=['POST'], endpoint='nodes_edit')
def nodes_edit():
    """编辑节点"""
    try:
        node_id = request.form.get('node_id')
        name = request.form.get('name')
        host = request.form.get('host')
        port = request.form.get('port', 22)
        auth_type = request.form.get('auth_type', 'password')
        username = request.form.get('username')
        password = request.form.get('password', '')
        key_passphrase = request.form.get('key_passphrase', '')
        need_ssh2nano = 1 if request.form.get('need_ssh2nano') else 0
        root_method = request.form.get('root_method', 'none')
        root_password = request.form.get('root_password', '')
        jump_host_id = request.form.get('jump_host_id', '')

        existing_node = NodeModel.get_by_id(int(node_id))
        key_file_path = existing_node.get('key_file_path', '') if existing_node else ''

        if auth_type == 'key':
            key_file = request.files.get('key_file')
            if key_file and key_file.filename:
                keys_dir = os.path.join(Config.DATA_DIR, 'keys')
                os.makedirs(keys_dir, exist_ok=True)
                if key_file_path and os.path.exists(key_file_path):
                    try:
                        os.remove(key_file_path)
                    except Exception:
                        pass
                safe_filename = f'{host.replace(".", "_")}_{key_file.filename}'
                key_file_path = os.path.join(keys_dir, safe_filename)
                key_file.save(key_file_path)

        NodeModel.update(
            int(node_id), name, host, int(port), auth_type, username, password,
            key_file_path, key_passphrase, need_ssh2nano,
            root_method, root_password, jump_host_id=int(jump_host_id) if jump_host_id else None
        )
        flash('节点更新成功', 'success')
    except Exception as e:
        flash(f'节点更新失败: {str(e)}', 'danger')

    return redirect(url_for('nodes.nodes_page'))


@nodes_bp.route('/api/nodes/<int:node_id>', methods=['DELETE'], endpoint='api_delete_node')
def api_delete_node(node_id):
    """删除节点 API"""
    try:
        NodeModel.delete(node_id)
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)})


@nodes_bp.route('/api/nodes/batch_delete', methods=['POST'], endpoint='api_batch_delete_nodes')
def api_batch_delete_nodes():
    """批量删除节点 API"""
    try:
        data = request.get_json()
        node_ids = data.get('ids', [])
        if not node_ids:
            return jsonify({'success': False, 'message': '未选择节点'})

        for nid in node_ids:
            NodeModel.delete(nid)

        return jsonify({'success': True, 'deleted': len(node_ids)})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)})


@nodes_bp.route('/api/nodes/<int:node_id>/test', methods=['POST'], endpoint='api_test_node')
def api_test_node(node_id):
    """测试节点连接 API"""
    try:
        node = NodeModel.get_by_id(node_id)
        if not node:
            return jsonify({'success': False, 'message': '节点不存在'})

        ssh = build_ssh_from_node(node)
        if ssh.test_connection():
            NodeModel.update_status(node_id, 'online')
            from services.fio.installer import check_and_install_fio
            fio_result = check_and_install_fio(ssh)

            from models.node_device import NodeDeviceModel
            try:
                rc, out = ssh.run_command(
                    "lsblk -b -n -d -o NAME,SIZE,TYPE,SCHED 2>/dev/null || true",
                    timeout=15)
                if out and out.strip():
                    ALLOWED_PREFIXES = ('sd', 'vd', 'nvme', 'xvd')
                    devices_info = []
                    for line in out.strip().split('\n'):
                        parts = line.strip().split()
                        if len(parts) < 3:
                            continue
                        name = parts[0]
                        if not any(name.startswith(p) for p in ALLOWED_PREFIXES):
                            continue
                        if name.startswith('sda'):
                            continue
                        size_bytes = 0
                        try:
                            size_bytes = int(parts[1])
                        except (ValueError, IndexError):
                            pass
                        device_path = f'/dev/{name}'
                        size_gb = round(size_bytes / (1024 ** 3)) if size_bytes else 0
                        devices_info.append({
                            'device_path': device_path,
                            'device_type': parts[2] if len(parts) > 2 else 'disk',
                            'size_gb': size_gb,
                            'scheduler': parts[3] if len(parts) > 3 else '',
                        })
                    if devices_info:
                        NodeDeviceModel.upsert_from_discovery(node_id, devices_info)
            except Exception:
                pass

            ssh.close()
            return jsonify({
                'success': True,
                'message': '连接成功',
                'fio_status': fio_result,
            })
        else:
            NodeModel.update_status(node_id, 'offline')
            ssh.close()
            return jsonify({'success': False, 'message': 'SSH 连接失败'})

    except Exception as e:
        NodeModel.update_status(node_id, 'offline')
        return jsonify({'success': False, 'message': str(e)})


@nodes_bp.route('/api/nodes/batch_test', methods=['POST'], endpoint='api_batch_test_nodes')
def api_batch_test_nodes():
    """批量测试所有节点连接 API"""
    nodes = NodeModel.get_all()
    results = []
    for node in nodes:
        try:
            ssh = build_ssh_from_node(node)
            if ssh.test_connection():
                NodeModel.update_status(node['id'], 'online')
                results.append({'id': node['id'], 'name': node['name'], 'host': node['host'], 'success': True})
            else:
                NodeModel.update_status(node['id'], 'offline')
                results.append({'id': node['id'], 'name': node['name'], 'host': node['host'], 'success': False, 'message': 'SSH 连接失败'})
            ssh.close()
        except Exception as e:
            NodeModel.update_status(node['id'], 'offline')
            results.append({'id': node['id'], 'name': node['name'], 'host': node['host'], 'success': False, 'message': str(e)})

    success_count = sum(1 for r in results if r['success'])
    return jsonify({
        'success': True,
        'total': len(results),
        'success_count': success_count,
        'fail_count': len(results) - success_count,
        'details': results,
    })


@nodes_bp.route('/api/nodes/<int:node_id>/discover_devices', methods=['POST'], endpoint='api_discover_devices')
def api_discover_devices(node_id):
    """SSH 连接节点，执行 lsblk 发现块设备，注册到 node_devices 表"""
    import logging
    from models.node_device import NodeDeviceModel
    logger = logging.getLogger(__name__)
    try:
        node = NodeModel.get_by_id(node_id)
        if not node:
            return jsonify({'success': False, 'message': '节点不存在'})

        ssh = build_ssh_from_node(node)
        if not ssh.test_connection():
            ssh.close()
            return jsonify({'success': False, 'message': 'SSH 连接失败'})

        rc, out = ssh.run_command(
            "lsblk -b -n -d -o NAME,SIZE,TYPE,ROTA,SCHED 2>/dev/null | grep -v '│├─└─' || true",
            timeout=15)

        devices_info = []
        if out and out.strip():
            ALLOWED_PREFIXES = ('sd', 'vd', 'nvme', 'xvd')
            for line in out.strip().split('\n'):
                line = line.strip()
                if not line:
                    continue
                parts = line.split()
                if len(parts) < 3:
                    continue
                name = parts[0]
                if not any(name.startswith(p) for p in ALLOWED_PREFIXES):
                    continue
                if name.startswith('sda'):
                    continue
                size_bytes = 0
                try:
                    size_bytes = int(parts[1])
                except (ValueError, IndexError):
                    pass
                dev_type = parts[2] if len(parts) > 2 else 'disk'
                scheduler = parts[4] if len(parts) > 4 else ''
                device_path = f'/dev/{name}'
                size_gb = round(size_bytes / (1024 ** 3)) if size_bytes else 0
                devices_info.append({
                    'device_path': device_path,
                    'device_type': dev_type,
                    'size_gb': size_gb,
                    'scheduler': scheduler,
                })

        ssh.close()

        NodeDeviceModel.upsert_from_discovery(node_id, devices_info)
        active_devices = NodeDeviceModel.get_by_node_id(node_id)

        return jsonify({
            'success': True,
            'devices': active_devices,
            'discovered_count': len(devices_info),
        })
    except Exception as e:
        logger.warning(f'discover_devices node={node_id} failed: {e}')
        return jsonify({'success': False, 'message': str(e)})


@nodes_bp.route('/api/nodes/<int:node_id>/devices', endpoint='api_node_devices')
def api_node_devices(node_id):
    """获取节点已注册的设备列表"""
    from models.node_device import NodeDeviceModel
    devices = NodeDeviceModel.get_by_node_id(node_id)
    return jsonify({'success': True, 'devices': devices})


@nodes_bp.route('/api/nodes/<int:node_id>/health_check', methods=['POST'], endpoint='api_node_health_check')
def api_node_health_check(node_id):
    """手动触发单节点健康检查 API"""
    from services.monitoring.node_health import node_health_service
    result = node_health_service.check_node_now(node_id)
    return jsonify(result)


@nodes_bp.route('/api/nodes/add', methods=['POST'], endpoint='api_add_node')
def api_add_node():
    """JSON API：添加节点"""
    try:
        data = request.get_json()
        if not data:
            return jsonify({'success': False, 'message': '请求体为空'}), 400

        name = data.get('name', '').strip()
        host = data.get('host', '').strip()
        username = data.get('username', '').strip()

        if not name or not host or not username:
            return jsonify({'success': False, 'message': '名称、主机和用户名为必填'}), 400

        node_id = NodeModel.create(
            name, host, int(data.get('port', 22)),
            data.get('auth_type', 'password'), username,
            data.get('password', ''), data.get('key_file_path', ''),
            data.get('key_passphrase', ''), 1 if data.get('need_ssh2nano') else 0,
            data.get('root_method', 'none'), data.get('root_password', ''),
            jump_host_id=int(data['jump_host_id']) if data.get('jump_host_id') else None
        )
        return jsonify({'success': True, 'id': node_id})
    except ValueError as e:
        return jsonify({'success': False, 'message': str(e)}), 409
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500


@nodes_bp.route('/api/nodes/edit', methods=['POST'], endpoint='api_edit_node')
def api_edit_node():
    """JSON API：编辑节点"""
    try:
        data = request.get_json()
        if not data or not data.get('node_id'):
            return jsonify({'success': False, 'message': '缺少 node_id'}), 400

        node_id = int(data['node_id'])
        existing = NodeModel.get_by_id(node_id)
        if not existing:
            return jsonify({'success': False, 'message': '节点不存在'}), 404

        key_file_path = existing.get('key_file_path', '')

        NodeModel.update(
            node_id,
            data.get('name', existing['name']),
            data.get('host', existing['host']),
            int(data.get('port', existing.get('port', 22))),
            data.get('auth_type', existing.get('auth_type', 'password')),
            data.get('username', existing['username']),
            data.get('password', ''),  # 空密码不更新
            data.get('key_file_path', key_file_path),
            data.get('key_passphrase', existing.get('key_passphrase', '')),
            1 if data.get('need_ssh2nano') else 0,
            data.get('root_method', existing.get('root_method', 'none')),
            data.get('root_password', existing.get('root_password', '')),
            jump_host_id=int(data['jump_host_id']) if data.get('jump_host_id') else None
        )
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500
