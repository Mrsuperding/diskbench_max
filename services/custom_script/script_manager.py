# -*- coding: utf-8 -*-
"""
脚本管理服务 — 脚本 CRUD、版本管理、文件存储
"""
import os
import hashlib
import json
import shutil
import logging
from datetime import datetime

from config import SCRIPTS_DIR
from models.custom_script import CustomScriptModel
from models.script_version import ScriptVersionModel
from services.custom_script.param_validator import validate_script_name, validate_params

logger = logging.getLogger(__name__)

MAX_SCRIPT_SIZE = 1 * 1024 * 1024  # 1MB


class ScriptManager:
    """脚本管理服务"""

    @staticmethod
    def create_script(name, description, file_content, input_params, output_params, workspace_id=None):
        """创建脚本

        Args:
            name: 脚本名称
            description: 脚本描述
            file_content: 脚本文件内容(bytes)
            input_params: 输入参数定义 list
            output_params: 输出参数定义 list
            workspace_id: 所属工作空间ID（可选）

        Returns:
            (script_id, version) 或 (None, error_msg)
        """
        # 1. 校验名称
        err = validate_script_name(name)
        if err:
            return None, err

        # 2. 唯一性校验
        existing = CustomScriptModel.get_by_name(name)
        if existing:
            return None, f'脚本名称已存在: {name}'

        # 3. 校验文件
        if isinstance(file_content, str):
            file_content = file_content.encode('utf-8')
        if not file_content:
            return None, '脚本文件内容不能为空'
        if len(file_content) > MAX_SCRIPT_SIZE:
            return None, '脚本文件大小超过 1MB 限制'

        # 4. 校验参数定义
        err = validate_params(input_params, output_params)
        if err:
            return None, err

        # 5. 创建 DB 记录
        script_id = CustomScriptModel.create(name, description or '', workspace_id=workspace_id)

        # 6. 保存文件
        script_dir = os.path.join(SCRIPTS_DIR, str(script_id))
        file_path = os.path.join(script_dir, 'v1.sh')
        try:
            os.makedirs(script_dir, exist_ok=True)
            with open(file_path, 'wb') as f:
                f.write(file_content)
        except Exception as e:
            # 文件写入失败 → 回滚 DB 记录
            CustomScriptModel.delete(script_id)
            return None, f'脚本保存失败: {e}'

        # 7. 计算 hash + 创建版本记录
        content_hash = hashlib.sha256(file_content).hexdigest()
        if input_params is None:
            input_params = []
        if output_params is None:
            output_params = []

        version_info = ScriptVersionModel.create(
            script_id, file_path, content_hash, input_params, output_params
        )

        return script_id, version_info['version']

    @staticmethod
    def update_script(script_id, file_content=None, description=None, input_params=None, output_params=None, workspace_id=None, name=None):
        """更新脚本

        Returns:
            (script_id, new_version) 或 (None, error_msg)
        """
        script = CustomScriptModel.get_by_id(script_id)
        if not script:
            return None, '脚本不存在'

        version_changed = False

        # 文件内容变更 → 新增版本
        if file_content is not None:
            if isinstance(file_content, str):
                file_content = file_content.encode('utf-8')
            if not file_content:
                return None, '脚本文件内容不能为空'
            if len(file_content) > MAX_SCRIPT_SIZE:
                return None, '脚本文件大小超过 1MB 限制'

            new_hash = hashlib.sha256(file_content).hexdigest()
            latest = ScriptVersionModel.get_latest(script_id)
            if latest and latest['content_hash'] != new_hash:
                # 内容有实质变更 → 新增版本
                new_ver = latest['version'] + 1
                script_dir = os.path.join(SCRIPTS_DIR, str(script_id))
                file_path = os.path.join(script_dir, f'v{new_ver}.sh')
                try:
                    os.makedirs(script_dir, exist_ok=True)
                    with open(file_path, 'wb') as f:
                        f.write(file_content)
                except Exception as e:
                    return None, f'脚本保存失败: {e}'

                # 使用提供的参数定义，或沿用旧版本的
                ver_input = input_params if input_params is not None else latest['input_params']
                ver_output = output_params if output_params is not None else latest['output_params']

                ScriptVersionModel.create(
                    script_id, file_path, new_hash, ver_input, ver_output
                )
                CustomScriptModel.increment_version(script_id)
                version_changed = True
            elif not latest:
                # 没有任何版本（异常情况）
                return None, '脚本没有任何版本记录'

        # 仅参数定义变更（无文件变更）→ 新增版本
        if not version_changed and (input_params is not None or output_params is not None):
            latest = ScriptVersionModel.get_latest(script_id)
            if latest:
                ver_input = input_params if input_params is not None else latest['input_params']
                ver_output = output_params if output_params is not None else latest['output_params']

                # 参数定义是否真有变化
                if ver_input != latest['input_params'] or ver_output != latest['output_params']:
                    new_ver = latest['version'] + 1
                    script_dir = os.path.join(SCRIPTS_DIR, str(script_id))
                    file_path = os.path.join(script_dir, f'v{new_ver}.sh')
                    # 复制上一版本的文件
                    try:
                        os.makedirs(script_dir, exist_ok=True)
                        shutil.copy2(latest['file_path'], file_path)
                    except Exception as e:
                        return None, f'脚本文件复制失败: {e}'

                    ScriptVersionModel.create(
                        script_id, file_path, latest['content_hash'], ver_input, ver_output
                    )
                    CustomScriptModel.increment_version(script_id)
                    version_changed = True

        # 名称变更
        if name is not None:
            CustomScriptModel.update(script_id, name=name)

        # 仅描述变更
        if description is not None:
            CustomScriptModel.update(script_id, description=description)

        # workspace_id 变更
        if workspace_id is not None:
            CustomScriptModel.update(script_id, workspace_id=workspace_id)

        script = CustomScriptModel.get_by_id(script_id)
        return script_id, script['current_version']

    @staticmethod
    def delete_script(script_id):
        """删除脚本（含删除保护）"""
        script = CustomScriptModel.get_by_id(script_id)
        if not script:
            return False, '脚本不存在'

        # 删除保护
        if CustomScriptModel.has_running_executions(script_id):
            return False, '脚本有正在运行的执行实例，无法删除'

        # 删除文件系统上所有版本文件
        script_dir = os.path.join(SCRIPTS_DIR, str(script_id))
        if os.path.isdir(script_dir):
            try:
                shutil.rmtree(script_dir)
            except Exception as e:
                logger.warning(f'删除脚本文件目录失败: {script_dir}, {e}')

        # 删除 DB 记录（CASCADE 会清理 script_versions, script_executions, execution_nodes）
        CustomScriptModel.delete(script_id)
        return True, None

    @staticmethod
    def get_script(script_id):
        """获取脚本详情（含最新版本信息）"""
        script = CustomScriptModel.get_by_id(script_id)
        if not script:
            return None
        latest = ScriptVersionModel.get_latest(script_id)
        script['latest_version'] = latest
        # 执行次数
        from models.script_execution import ScriptExecutionModel
        execs = ScriptExecutionModel.list_all(script_id=script_id, per_page=1)
        script['execution_count'] = execs['total']
        return script

    @staticmethod
    def list_scripts(page=1, per_page=20, workspace_id=None, keyword=None):
        """脚本列表（支持按空间过滤和关键字搜索）"""
        result = CustomScriptModel.list_all(page=page, per_page=per_page, workspace_id=workspace_id, keyword=keyword)
        # 补充每个脚本的执行次数
        from models.script_execution import ScriptExecutionModel
        for s in result['scripts']:
            execs = ScriptExecutionModel.list_all(script_id=s['id'], per_page=1)
            s['execution_count'] = execs['total']
        return result

    @staticmethod
    def get_version(script_id, version):
        """获取指定版本"""
        return ScriptVersionModel.get(script_id, version)

    @staticmethod
    def list_versions(script_id):
        """列出脚本所有版本"""
        return ScriptVersionModel.list_by_script(script_id)

    @staticmethod
    def _generate_clone_name(source_name):
        """生成克隆名称：{源名称}_clone_{HHmmss}，总长 ≤ 64"""
        suffix = f"_clone_{datetime.now().strftime('%H%M%S')}"
        max_base_len = 64 - len(suffix)
        base = source_name[:max_base_len] if len(source_name) > max_base_len else source_name
        return base + suffix

    @staticmethod
    def _ensure_unique_name(name):
        """确保名称唯一，冲突时追加 _2、_3 后缀，超过 100 次返回 None"""
        candidate = name
        for i in range(2, 102):
            existing = CustomScriptModel.get_by_name(candidate)
            if not existing:
                return candidate
            suffix = f'_{i}'
            max_base = 64 - len(suffix)
            candidate = name[:max_base] + suffix
        return None

    @staticmethod
    def clone_script(source_id):
        """克隆脚本（含所有版本和文件）

        Returns:
            (new_script_id, version_count) 或 (None, error_msg)
        """
        source = CustomScriptModel.get_by_id(source_id)
        if not source:
            return None, '脚本不存在'

        source_versions = ScriptVersionModel.list_by_script(source_id)
        source_versions_asc = list(reversed(source_versions))
        if not source_versions_asc:
            return None, '源脚本无版本记录，无法克隆'

        clone_name = ScriptManager._generate_clone_name(source['name'])
        clone_name = ScriptManager._ensure_unique_name(clone_name)
        if not clone_name:
            return None, '克隆名称生成失败，请重试'

        new_script_id = CustomScriptModel.create(
            name=clone_name,
            description=source['description'],
            workspace_id=source['workspace_id']
        )

        new_script_dir = os.path.join(SCRIPTS_DIR, str(new_script_id))
        try:
            os.makedirs(new_script_dir, exist_ok=True)
            for sv in source_versions_asc:
                version_num = sv['version']
                new_file_path = os.path.join(new_script_dir, f'v{version_num}.sh')

                if sv['file_path'] and os.path.isfile(sv['file_path']):
                    shutil.copy2(sv['file_path'], new_file_path)
                    actual_file_path = new_file_path
                else:
                    logger.warning(
                        f'克隆脚本: 源脚本#{source_id} 版本v{version_num} '
                        f'文件缺失: {sv.get("file_path", "None")}'
                    )
                    actual_file_path = ''

                ScriptVersionModel.create_with_version(
                    script_id=new_script_id,
                    version=version_num,
                    file_path=actual_file_path,
                    content_hash=sv['content_hash'],
                    input_params=sv['input_params'],
                    output_params=sv['output_params']
                )
        except Exception as e:
            if os.path.isdir(new_script_dir):
                shutil.rmtree(new_script_dir, ignore_errors=True)
            CustomScriptModel.delete(new_script_id)
            return None, f'脚本克隆失败: {e}'

        CustomScriptModel.set_current_version(new_script_id, source['current_version'])

        logger.info(
            f'脚本克隆完成: 源脚本#{source_id} → 新脚本#{new_script_id}, '
            f'版本数={len(source_versions_asc)}'
        )

        return new_script_id, source['current_version']
