# -*- coding: utf-8 -*-
"""跳板机管理路由"""
from flask import Blueprint, render_template, request, redirect, url_for, flash, jsonify
from models.jump_host import JumpHostModel
from services.ssh.service import SSHService

jump_hosts_bp = Blueprint('jump_hosts', __name__)


@jump_hosts_bp.route('/jump_hosts')
def jump_host_list():
    """跳板机管理页面"""
    jump_hosts = JumpHostModel.get_all()
    # 每个跳板机附加关联节点数
    for jh in jump_hosts:
        jh['node_count'] = JumpHostModel.get_associated_node_count(jh['id'])
    return render_template('jump_hosts.html', jump_hosts=jump_hosts)


def _extract_jump_host_fields():
    """从 request 中提取跳板机字段，兼容 JSON 和 FormData"""
    if request.is_json:
        data = request.get_json()
    else:
        data = request.form
    return {
        'name': data.get('name'),
        'host': data.get('host'),
        'port': int(data.get('port', 22)),
        'username': data.get('username'),
        'password': data.get('password', ''),
        'auth_type': data.get('auth_type', 'password'),
        'key_file_path': data.get('key_file_path', ''),
        'key_passphrase': data.get('key_passphrase', ''),
        'description': data.get('description', ''),
        'max_concurrent_sessions': int(data.get('max_concurrent_sessions', 20)),
        'is_active': int(data.get('is_active', 1)),
    }


@jump_hosts_bp.route('/jump_hosts/create', methods=['POST'])
def jump_host_create():
    """创建跳板机"""
    try:
        f = _extract_jump_host_fields()
        JumpHostModel.create(
            name=f['name'], host=f['host'], port=f['port'], username=f['username'],
            password=f['password'], auth_type=f['auth_type'],
            key_file_path=f['key_file_path'], key_passphrase=f['key_passphrase'],
            description=f['description'], max_concurrent_sessions=f['max_concurrent_sessions']
        )
        if request.is_json or request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return jsonify({'success': True, 'message': '跳板机添加成功'})
        flash('跳板机添加成功', 'success')
    except Exception as e:
        if request.is_json or request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return jsonify({'success': False, 'message': str(e)}), 400
        flash(f'跳板机添加失败: {str(e)}', 'danger')

    return redirect(url_for('jump_hosts.jump_host_list'))


@jump_hosts_bp.route('/jump_hosts/<int:jh_id>/update', methods=['POST'])
def jump_host_update(jh_id):
    """更新跳板机（password 为空时不更新）"""
    try:
        existing = JumpHostModel.get_by_id(jh_id)
        if not existing:
            return jsonify({'success': False, 'message': 'jumphost not found'}), 404
        f = _extract_jump_host_fields()
        JumpHostModel.update(
            jh_id, name=f['name'], host=f['host'], port=f['port'], username=f['username'],
            password=f['password'], auth_type=f['auth_type'],
            key_file_path=f['key_file_path'], key_passphrase=f['key_passphrase'],
            description=f['description'], max_concurrent_sessions=f['max_concurrent_sessions'],
            is_active=f['is_active']
        )
        if request.is_json or request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return jsonify({'success': True, 'message': '跳板机更新成功'})
        flash('跳板机更新成功', 'success')
    except Exception as e:
        if request.is_json or request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return jsonify({'success': False, 'message': str(e)}), 400
        flash(f'跳板机更新失败: {str(e)}', 'danger')

    return redirect(url_for('jump_hosts.jump_host_list'))


@jump_hosts_bp.route('/jump_hosts/<int:jh_id>/delete', methods=['POST'])
def jump_host_delete(jh_id):
    """删除跳板机（有关联节点时拒绝）"""
    success, message = JumpHostModel.delete(jh_id)
    if success:
        # 如果是 AJAX 请求，返回 JSON；否则 flash + redirect
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or \
           request.content_type == 'application/json':
            return jsonify({'success': True, 'message': '删除成功'})
        flash('跳板机删除成功', 'success')
        return redirect(url_for('jump_hosts.jump_host_list'))
    else:
        # 删除失败：返回 400 错误
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or \
           request.content_type == 'application/json':
            return jsonify({'success': False, 'message': message}), 400
        flash(message, 'danger')
        return redirect(url_for('jump_hosts.jump_host_list'))


@jump_hosts_bp.route('/jump_hosts/<int:jh_id>/test', methods=['POST'])
def jump_host_test(jh_id):
    """测试跳板机 SSH 连接"""
    try:
        creds = JumpHostModel.get_credentials(jh_id)
        if not creds:
            return jsonify({'success': False, 'message': '跳板机不存在'})

        ssh = SSHService(
            host=creds['host'],
            username=creds['username'],
            password=creds.get('password', ''),
            port=creds.get('port', 22),
            auth_type=creds.get('auth_type', 'password'),
            key_file_path=creds.get('key_file_path', ''),
            key_passphrase=creds.get('key_passphrase', ''),
        )

        # 用原生 exec_command 测试（兼容 Windows OpenSSH）
        try:
            chan = ssh.client.get_transport().open_session()
            chan.exec_command('echo ok')
            chan.settimeout(10)
            _out = chan.makefile().read().decode('utf-8', errors='replace')
            rc = chan.recv_exit_status()
            chan.close()
            out = _out
        except Exception:
            rc, out = -1, ''
        ssh.close()

        if rc == 0 and 'ok' in out:
            JumpHostModel.update_status(jh_id, 'online')
            return jsonify({'success': True, 'message': '连接成功'})
        else:
            JumpHostModel.update_status(jh_id, 'offline', last_error='命令执行失败')
            return jsonify({'success': False, 'message': '命令执行失败'})

    except Exception as e:
        JumpHostModel.update_status(jh_id, 'offline', last_error=str(e))
        return jsonify({'success': False, 'message': str(e)})


@jump_hosts_bp.route('/api/jump_hosts')
def api_jump_host_list():
    """JSON 格式返回跳板机列表（供节点编辑页下拉用）
    不返回 password 字段"""
    jump_hosts = JumpHostModel.get_all()
    return jsonify(jump_hosts)


def api_jump_host_create():
    """创建跳板机 API（只返回 JSON）"""
    try:
        f = _extract_jump_host_fields()
        jh_id = JumpHostModel.create(
            name=f['name'], host=f['host'], port=f['port'], username=f['username'],
            password=f['password'], auth_type=f['auth_type'],
            key_file_path=f['key_file_path'], key_passphrase=f['key_passphrase'],
            description=f['description'], max_concurrent_sessions=f['max_concurrent_sessions']
        )
        return jsonify({'success': True, 'message': '跳板机添加成功', 'id': jh_id})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 400


def api_jump_host_update(jh_id):
    """更新跳板机 API（只返回 JSON）"""
    try:
        existing = JumpHostModel.get_by_id(jh_id)
        if not existing:
            return jsonify({'success': False, 'message': 'jumphost not found'}), 404
        f = _extract_jump_host_fields()
        JumpHostModel.update(
            jh_id, name=f['name'], host=f['host'], port=f['port'], username=f['username'],
            password=f['password'], auth_type=f['auth_type'],
            key_file_path=f['key_file_path'], key_passphrase=f['key_passphrase'],
            description=f['description'], max_concurrent_sessions=f['max_concurrent_sessions'],
            is_active=f['is_active']
        )
        return jsonify({'success': True, 'message': '跳板机更新成功'})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 400


def api_jump_host_delete(jh_id):
    """删除跳板机 API（只返回 JSON）"""
    success, message = JumpHostModel.delete(jh_id)
    if success:
        return jsonify({'success': True, 'message': '删除成功'})
    return jsonify({'success': False, 'message': message}), 400


def api_jump_host_test(jh_id):
    """测试跳板机 SSH 连接 API（只返回 JSON）"""
    try:
        creds = JumpHostModel.get_credentials(jh_id)
        if not creds:
            return jsonify({'success': False, 'message': '跳板机不存在'})

        ssh = SSHService(
            host=creds['host'],
            username=creds['username'],
            password=creds.get('password', ''),
            port=creds.get('port', 22),
            auth_type=creds.get('auth_type', 'password'),
            key_file_path=creds.get('key_file_path', ''),
            key_passphrase=creds.get('key_passphrase', ''),
        )

        rc, out = ssh.run_command('echo ok', timeout=10)
        ssh.close()

        if rc == 0 and 'ok' in out:
            JumpHostModel.update_status(jh_id, 'online')
            return jsonify({'success': True, 'message': '连接成功'})
        else:
            JumpHostModel.update_status(jh_id, 'offline', last_error='命令执行失败')
            return jsonify({'success': False, 'message': '命令执行失败'})

    except Exception as e:
        JumpHostModel.update_status(jh_id, 'offline', last_error=str(e))
        return jsonify({'success': False, 'message': str(e)})
