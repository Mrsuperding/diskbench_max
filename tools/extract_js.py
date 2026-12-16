#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
JS抽取工具：将HTML模板中的JS代码抽取到独立文件
"""
import re
import os

def extract_js_from_template(template_path, js_path, jinja_vars):
    """
    从HTML模板中抽取JS代码到独立文件

    Args:
        template_path: HTML模板路径
        js_path: JS文件路径
        jinja_vars: 需要在模板中保留的Jinja2变量列表
    """
    with open(template_path, 'r', encoding='utf-8') as f:
        content = f.read()

    # 找到 {% block extra_js %} ... {% endblock %}
    match = re.search(r'\{% block extra_js %\}(.*?)\{% endblock %\}', content, re.DOTALL)
    if not match:
        print(f"未找到 extra_js block in {template_path}")
        return

    extra_js_content = match.group(1)

    # 提取所有 <script>...</script> 内容
    scripts = re.findall(r'<script>(.*?)</script>', extra_js_content, re.DOTALL)

    if not scripts:
        print(f"未找到 script 标签 in {template_path}")
        return

    # 合并所有JS代码
    js_code = '\n\n'.join(scripts)

    # 创建数据注入代码
    data_injection = "<script>\n// Jinja2 数据注入（必须在模板中）\n"
    for var_name, jinja_expr in jinja_vars.items():
        data_injection += f"var {var_name} = {jinja_expr};\n"
    data_injection += "</script>\n"

    # 创建script引用
    js_filename = os.path.basename(js_path)
    script_ref = f'<script src="{{{{ url_for(\'static\', filename=\'js/{js_filename}\') }}}}"></script>'

    # 替换模板中的extra_js block
    new_extra_js = f"\n{data_injection}{script_ref}\n"
    new_content = content[:match.start()] + '{% block extra_js %}' + new_extra_js + '{% endblock %}' + content[match.end():]

    # 写入JS文件
    os.makedirs(os.path.dirname(js_path), exist_ok=True)
    with open(js_path, 'w', encoding='utf-8') as f:
        f.write(js_code)

    # 写入新的HTML模板
    with open(template_path, 'w', encoding='utf-8') as f:
        f.write(new_content)

    print(f"✓ 已抽取 {template_path} -> {js_path}")
    print(f"  原大小: {len(content)} bytes")
    print(f"  新大小: {len(new_content)} bytes")
    print(f"  JS大小: {len(js_code)} bytes")

if __name__ == '__main__':
    # task_create.html
    extract_js_from_template(
        'templates/task_create.html',
        'static/js/task_create.js',
        {
            'CLONE_TASK_NODES': '{{ clone_task_nodes | tojson }}',
            'CLONE_DATA': '{{ clone_data | tojson if clone_data else \'null\' }}',
            'CLONE_SUB_TASKS': '{{ clone_sub_tasks | tojson }}',
        }
    )
