# -*- coding: utf-8 -*-
"""
路由模块初始化

旧 Jinja2 页面路由注册到 /legacy/ 前缀，
API 路由通过 routes/api.py 的 api_bp 保持在根路径 /api/ 下。
根路径 / 由 Vue SPA 接管。
"""
from routes.nodes import nodes_bp
from routes.scenarios import scenarios_bp
from routes.tasks import tasks_bp
from routes.baselines import baselines_bp
from routes.jump_hosts import jump_hosts_bp
from routes.workspaces import workspaces_bp
from routes.diskbench import diskbench_bp
from routes.pipelines import pipelines_bp
from routes.custom_scripts import custom_scripts_bp
from routes.api import api_bp
from routes.baseline_compare import baseline_compare_bp
from routes.env_params import env_params_bp
from routes.mcp_api import mcp_bp


def register_blueprints(app):
    """注册所有 Blueprint"""
    app.register_blueprint(api_bp)

    app.register_blueprint(nodes_bp, url_prefix='/legacy')
    app.register_blueprint(scenarios_bp, url_prefix='/legacy')
    app.register_blueprint(tasks_bp, url_prefix='/legacy')
    app.register_blueprint(baselines_bp, url_prefix='/legacy')
    app.register_blueprint(jump_hosts_bp, url_prefix='/legacy')
    app.register_blueprint(workspaces_bp)
    app.register_blueprint(diskbench_bp)
    app.register_blueprint(pipelines_bp)
    app.register_blueprint(custom_scripts_bp, url_prefix='/legacy')
    app.register_blueprint(custom_scripts_bp, name='custom_scripts_api', url_prefix='')
    app.register_blueprint(baseline_compare_bp)
    app.register_blueprint(env_params_bp)
    app.register_blueprint(mcp_bp)
