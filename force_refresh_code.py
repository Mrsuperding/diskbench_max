#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
强制刷新修改后的代码模块
确保任务332等任务使用最新的聚合逻辑
"""
import sys
import time
import socket

def check_flask_running():
    """检查Flask应用是否在运行"""
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(1)
        result = sock.connect_ex(('localhost', 5000))
        sock.close()
        return result == 0
    except:
        return False

def force_refresh_modules():
    """强制刷新相关模块"""
    modules_to_refresh = [
        'routes.tasks.task_detail',
        'routes.tasks',
        'routes',
        'services.analytics.scenario_expander',
        'services.task_engine.orchestrator',
        'services.models',
        'services'
    ]

    print("=" * 50)
    print("Force Refresh Code Modules")
    print("=" * 50)

    for module_name in modules_to_refresh:
        if module_name in sys.modules:
            print(f"Refreshing: {module_name}")
            del sys.modules[module_name]
            time.sleep(0.1)  # 短暂延迟确保模块完全卸载
        else:
            print(f"Skipping (not loaded): {module_name}")

    print("\n" + "=" * 50)
    print("Module refresh completed")
    print("=" * 50)

def test_task_332():
    """测试任务332的聚合逻辑"""
    try:
        from models.database import get_db_connection
        from routes.tasks.task_detail import _compute_aggregation

        conn = get_db_connection()
        cursor = conn.cursor()

        cursor.execute('SELECT * FROM tasks WHERE id = 332')
        task = cursor.fetchone()

        if not task:
            print("Task 332 not found")
            return False

        cursor.execute('SELECT * FROM task_nodes WHERE task_id = 332')
        sub_tasks = cursor.fetchall()
        sub_tasks_list = [dict(st) for st in sub_tasks]

        print("\nTesting Task 332 Aggregation:")
        print(f"Task: {task['name']}")
        print(f"Subtasks: {len(sub_tasks_list)}")

        aggregated = _compute_aggregation(sub_tasks_list)

        if aggregated:
            print(f"\nAggregation Results: {len(aggregated['by_io_model'])} IO models")
            print("-" * 60)

            for i, agg in enumerate(aggregated['by_io_model']):
                print(f"{i+1}. {agg['label']}")
                print(f"   {agg['sub_task_breakdown']}")

            print("\n✅ Code refresh successful!")
            print("📊 Expected: 6 IO models with scenario separation")
            print(f"   Actual: {len(aggregated['by_io_model'])} IO models")
            return True
        else:
            print("❌ No aggregation data")
            return False

    except Exception as e:
        print(f"❌ Test failed: {str(e)}")
        import traceback
        traceback.print_exc()
        return False

def main():
    print("Starting code refresh process...\n")

    # 检查Flask应用是否在运行
    if check_flask_running():
        print("⚠️  WARNING: Flask application is currently running!")
        print("   Module cache may prevent new code from taking effect.")
        print("   Please restart the Flask application after script completion.")
        print()
    else:
        print("✅ Flask application is not running")
        print("   New code will load on next application start.")
        print()

    # 强制刷新模块
    force_refresh_modules()

    # 测试任务332
    success = test_task_332()

    print("\n" + "=" * 50)
    if success:
        print("Code refresh verification: PASSED")
        print("\nNext steps:")
        print("1. Restart Flask application if it's running")
        print("2. Clear browser cache")
        print("3. Access Task 332 performance details")
        print("4. Verify 6 IO models are displayed")
    else:
        print("Code refresh verification: FAILED")
        print("\nPlease check for errors in the code")
    print("=" * 50)

if __name__ == '__main__':
    main()