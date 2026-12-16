# -*- coding: utf-8 -*-
"""
环境参数匹配数据模型

管理"机型、性能配置基线.xlsx"导入的环境参数表，按环境类型归类。
提供环境类型 CRUD、参数项 CRUD、节点硬件信息读写、变更历史、任务关联等功能。

新增 5 张表，不修改任何现有表结构（规格 §4.5 兼容性要求 3）。
"""
import json
from .database import get_db_connection


class EnvParamModel:
    """环境参数数据操作类"""

    # =========================
    # 表结构初始化
    # =========================

    @staticmethod
    def ensure_tables():
        """创建所有环境参数表（幂等，兼容 MySQL）"""
        conn = get_db_connection()
        cursor = conn.cursor()

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS env_param_types (
                id INT PRIMARY KEY AUTO_INCREMENT,
                name VARCHAR(191) NOT NULL,
                match_rule_json TEXT,
                rule_source VARCHAR(20) DEFAULT 'auto',
                rule_description VARCHAR(500),
                created_at TIMESTAMP,
                updated_at TIMESTAMP,
                UNIQUE KEY uk_env_type_name (name)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        ''')

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS env_param_items (
                id INT PRIMARY KEY AUTO_INCREMENT,
                env_type_id INT NOT NULL,
                category VARCHAR(50) NOT NULL,
                param_name VARCHAR(150) NOT NULL,
                param_value TEXT,
                value_type VARCHAR(20) DEFAULT 'fixed',
                condition_expr TEXT,
                default_value TEXT,
                param_description VARCHAR(500),
                created_at TIMESTAMP,
                updated_at TIMESTAMP,
                FOREIGN KEY (env_type_id) REFERENCES env_param_types(id),
                UNIQUE KEY uk_env_type_param (env_type_id, param_name),
                INDEX idx_env_items_category (category),
                INDEX idx_env_items_type (env_type_id)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        ''')

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS node_hardware_info (
                id INT PRIMARY KEY AUTO_INCREMENT,
                node_id INT NOT NULL,
                host VARCHAR(255) NOT NULL,
                cpu_arch VARCHAR(20),
                cpu_cores INT,
                memory_gb DECIMAL(10,1),
                disk_type VARCHAR(20),
                nic_speed VARCHAR(20),
                nic_count INT,
                raw_data_json TEXT,
                collected_at TIMESTAMP,
                FOREIGN KEY (node_id) REFERENCES nodes(id),
                UNIQUE KEY uk_hw_node_id (node_id),
                INDEX idx_hw_collected (collected_at)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        ''')

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS env_param_change_history (
                id INT PRIMARY KEY AUTO_INCREMENT,
                env_type_id INT NOT NULL,
                env_type_name VARCHAR(191) NOT NULL,
                param_name VARCHAR(255),
                change_type VARCHAR(20) NOT NULL,
                old_value TEXT,
                new_value TEXT,
                operator VARCHAR(150) NOT NULL,
                import_summary VARCHAR(500),
                created_at TIMESTAMP,
                FOREIGN KEY (env_type_id) REFERENCES env_param_types(id),
                INDEX idx_change_env_type (env_type_id),
                INDEX idx_change_time (created_at),
                INDEX idx_change_operator (operator)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        ''')

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS task_env_association (
                id INT PRIMARY KEY AUTO_INCREMENT,
                task_id INT NOT NULL,
                env_type_id INT,
                env_type_name VARCHAR(255),
                param_snapshot_json TEXT,
                match_accuracy VARCHAR(255),
                associated_at TIMESTAMP,
                FOREIGN KEY (task_id) REFERENCES tasks(id),
                FOREIGN KEY (env_type_id) REFERENCES env_param_types(id),
                UNIQUE KEY uk_task_env (task_id)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        ''')

        conn.commit()
        conn.close()

    # =========================
    # 环境类型 CRUD
    # =========================

    @staticmethod
    def get_all_types(keyword=None):
        """查询所有环境类型（含参数数量统计）

        返回: [{id, name, item_count, conditional_count, formula_count,
               rule_source, rule_description, created_at, updated_at}]
        """
        conn = get_db_connection()
        cursor = conn.cursor()
        if keyword:
            cursor.execute('''
                SELECT t.id, t.name, t.match_rule_json, t.rule_source,
                       t.rule_description, t.created_at, t.updated_at,
                       (SELECT COUNT(*) FROM env_param_items i WHERE i.env_type_id = t.id) AS item_count,
                       (SELECT COUNT(*) FROM env_param_items i WHERE i.env_type_id = t.id AND i.value_type = 'conditional') AS conditional_count,
                       (SELECT COUNT(*) FROM env_param_items i WHERE i.env_type_id = t.id AND i.value_type = 'formula') AS formula_count
                FROM env_param_types t
                WHERE t.name LIKE ?
                ORDER BY t.id
            ''', (f'%{keyword}%',))
        else:
            cursor.execute('''
                SELECT t.id, t.name, t.match_rule_json, t.rule_source,
                       t.rule_description, t.created_at, t.updated_at,
                       (SELECT COUNT(*) FROM env_param_items i WHERE i.env_type_id = t.id) AS item_count,
                       (SELECT COUNT(*) FROM env_param_items i WHERE i.env_type_id = t.id AND i.value_type = 'conditional') AS conditional_count,
                       (SELECT COUNT(*) FROM env_param_items i WHERE i.env_type_id = t.id AND i.value_type = 'formula') AS formula_count
                FROM env_param_types t
                ORDER BY t.id
            ''')
        rows = cursor.fetchall()
        conn.close()
        result = []
        for row in rows:
            row_dict = dict(row)
            row_dict.pop('match_rule_json', None)
            result.append(row_dict)
        return result

    @staticmethod
    def get_type_by_id(type_id):
        """根据 ID 查询环境类型（含匹配规则 JSON）"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            'SELECT id, name, match_rule_json, rule_source, rule_description, created_at, updated_at FROM env_param_types WHERE id = ?',
            (type_id,))
        row = cursor.fetchone()
        conn.close()
        return dict(row) if row else None

    @staticmethod
    def get_type_by_name(name):
        """根据名称查询环境类型（检查重复）"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT id, name FROM env_param_types WHERE name = ?', (name,))
        row = cursor.fetchone()
        conn.close()
        return dict(row) if row else None

    @staticmethod
    def create_type(name, match_rule_json, rule_source, rule_description):
        """新增环境类型，返回 ID"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO env_param_types (name, match_rule_json, rule_source, rule_description)
            VALUES (?, ?, ?, ?)
        ''', (name, match_rule_json, rule_source, rule_description))
        conn.commit()
        type_id = cursor.lastrowid
        conn.close()
        return type_id

    @staticmethod
    def update_type_rules(type_id, match_rule_json, rule_description):
        """更新环境类型的匹配规则"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            UPDATE env_param_types
            SET match_rule_json = ?, rule_description = ?, rule_source = 'manual'
            WHERE id = ?
        ''', (match_rule_json, rule_description, type_id))
        conn.commit()
        affected = cursor.rowcount
        conn.close()
        return affected > 0

    # =========================
    # 参数项 CRUD
    # =========================

    @staticmethod
    def get_items_by_type(type_id, category=None):
        """查询环境类型下所有参数项"""
        conn = get_db_connection()
        cursor = conn.cursor()
        if category:
            cursor.execute('''
                SELECT id, env_type_id, category, param_name, param_value,
                       value_type, condition_expr, default_value, param_description
                FROM env_param_items
                WHERE env_type_id = ? AND category = ?
                ORDER BY id
            ''', (type_id, category))
        else:
            cursor.execute('''
                SELECT id, env_type_id, category, param_name, param_value,
                       value_type, condition_expr, default_value, param_description
                FROM env_param_items
                WHERE env_type_id = ?
                ORDER BY id
            ''', (type_id,))
        rows = cursor.fetchall()
        conn.close()
        return [dict(r) for r in rows]

    @staticmethod
    def get_item_by_id(item_id):
        """根据 ID 查询单个参数项"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT id, env_type_id, category, param_name, param_value,
                   value_type, condition_expr, default_value, param_description
            FROM env_param_items WHERE id = ?
        ''', (item_id,))
        row = cursor.fetchone()
        conn.close()
        return dict(row) if row else None

    @staticmethod
    def update_item(item_id, param_value, condition_expr, default_value):
        """更新参数值，返回 {old_value, new_value}"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT param_value FROM env_param_items WHERE id = ?', (item_id,))
        row = cursor.fetchone()
        if not row:
            conn.close()
            return None
        old_value = dict(row).get('param_value')
        cursor.execute('''
            UPDATE env_param_items
            SET param_value = ?, condition_expr = ?, default_value = ?
            WHERE id = ?
        ''', (param_value, condition_expr, default_value, item_id))
        conn.commit()
        conn.close()
        return {'old_value': old_value, 'new_value': param_value}

    @staticmethod
    def search_items(keyword):
        """跨所有环境类型搜索参数名含关键字的配置项"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT i.id, i.env_type_id, t.name AS env_type_name, i.category,
                   i.param_name, i.param_value, i.value_type
            FROM env_param_items i
            JOIN env_param_types t ON i.env_type_id = t.id
            WHERE i.param_name LIKE ?
            ORDER BY t.id, i.id
        ''', (f'%{keyword}%',))
        rows = cursor.fetchall()
        conn.close()
        return [dict(r) for r in rows]

    @staticmethod
    def get_items_for_comparison(type_ids):
        """查询多个环境类型的参数项，用于跨环境对比"""
        if not type_ids:
            return []
        placeholders = ','.join(['?' for _ in type_ids])
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT i.id, i.env_type_id, t.name AS env_type_name, i.category,
                   i.param_name, i.param_value, i.value_type
            FROM env_param_items i
            JOIN env_param_types t ON i.env_type_id = t.id
            WHERE i.env_type_id IN ({})
            ORDER BY i.category, i.param_name, i.env_type_id
        '''.format(placeholders), tuple(type_ids))
        rows = cursor.fetchall()
        conn.close()
        return [dict(r) for r in rows]

    # =========================
    # Excel 导入（事务性）
    # =========================

    @staticmethod
    def import_parameters(env_types, items, operator):
        """批量导入环境参数（增量更新，事务性）

        遵循教训 #49：事务内使用单一 cursor 避免 MySQL InnoDB
        REPEATABLE READ 下新 cursor 的 SELECT 看不到同事务前面 INSERT 的问题。
        """
        conn = get_db_connection()
        cursor = conn.cursor()
        new_env_types = 0
        updated_env_types = 0
        new_items = 0
        updated_items = 0

        try:
            for et in env_types:
                cursor.execute(
                    'SELECT id FROM env_param_types WHERE name = ?', (et['name'],))
                existing = cursor.fetchone()
                if existing:
                    existing_id = dict(existing)['id']
                    cursor.execute('''
                        UPDATE env_param_types
                        SET match_rule_json = ?, rule_source = ?, rule_description = ?
                        WHERE id = ?
                    ''', (et.get('match_rule_json'), et.get('rule_source', 'auto'),
                          et.get('rule_description'), existing_id))
                    updated_env_types += 1
                    et['id'] = existing_id
                else:
                    cursor.execute('''
                        INSERT INTO env_param_types (name, match_rule_json, rule_source, rule_description)
                        VALUES (?, ?, ?, ?)
                    ''', (et['name'], et.get('match_rule_json'),
                          et.get('rule_source', 'auto'),
                          et.get('rule_description')))
                    et['id'] = cursor.lastrowid
                    new_env_types += 1

            for item in items:
                env_type_id = item['env_type_id']
                cursor.execute(
                    'SELECT id FROM env_param_items WHERE env_type_id = ? AND param_name = ?',
                    (env_type_id, item['param_name']))
                existing = cursor.fetchone()
                if existing:
                    existing_item_id = dict(existing)['id']
                    cursor.execute('''
                        UPDATE env_param_items
                        SET category = ?, param_value = ?, value_type = ?,
                            condition_expr = ?, default_value = ?
                        WHERE id = ?
                    ''', (item['category'], item.get('param_value'),
                          item.get('value_type', 'fixed'),
                          item.get('condition_expr'),
                          item.get('default_value'), existing_item_id))
                    updated_items += 1
                else:
                    cursor.execute('''
                        INSERT INTO env_param_items
                        (env_type_id, category, param_name, param_value, value_type, condition_expr, default_value)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                    ''', (env_type_id, item['category'], item['param_name'],
                          item.get('param_value'),
                          item.get('value_type', 'fixed'),
                          item.get('condition_expr'),
                          item.get('default_value')))
                    new_items += 1

            for et in env_types:
                cursor.execute('''
                    INSERT INTO env_param_change_history
                    (env_type_id, env_type_name, param_name, change_type, old_value, new_value, operator, import_summary)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ''', (et['id'], et['name'], None, 'import', None, None, operator,
                      f'导入完成: 新增{new_env_types}类型, 更新{updated_env_types}类型, 新增{new_items}参数, 更新{updated_items}参数'))

            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

        return {
            'new_env_types': new_env_types,
            'updated_env_types': updated_env_types,
            'new_items': new_items,
            'updated_items': updated_items,
        }

    # =========================
    # 节点硬件信息
    # =========================

    @staticmethod
    def get_hardware_info(node_id):
        """查询节点硬件信息缓存"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT id, node_id, host, cpu_arch, cpu_cores, memory_gb,
                   disk_type, nic_speed, nic_count, raw_data_json, collected_at
            FROM node_hardware_info WHERE node_id = ?
        ''', (node_id,))
        row = cursor.fetchone()
        conn.close()
        return dict(row) if row else None

    @staticmethod
    def upsert_hardware_info(node_id, host, hardware, raw_data_json):
        """插入或更新节点硬件信息"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT id FROM node_hardware_info WHERE node_id = ?', (node_id,))
        existing = cursor.fetchone()
        if existing:
            cursor.execute('''
                UPDATE node_hardware_info
                SET host = ?, cpu_arch = ?, cpu_cores = ?, memory_gb = ?,
                    disk_type = ?, nic_speed = ?, nic_count = ?, raw_data_json = ?,
                    collected_at = CURRENT_TIMESTAMP
                WHERE node_id = ?
            ''', (host, hardware.get('cpu_arch'), hardware.get('cpu_cores'),
                  hardware.get('memory_gb'), hardware.get('disk_type'),
                  hardware.get('nic_speed'), hardware.get('nic_count'),
                  raw_data_json, node_id))
        else:
            cursor.execute('''
                INSERT INTO node_hardware_info
                (node_id, host, cpu_arch, cpu_cores, memory_gb, disk_type, nic_speed, nic_count, raw_data_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (node_id, host, hardware.get('cpu_arch'),
                  hardware.get('cpu_cores'), hardware.get('memory_gb'),
                  hardware.get('disk_type'), hardware.get('nic_speed'),
                  hardware.get('nic_count'), raw_data_json))
        conn.commit()
        conn.close()

    # =========================
    # 变更历史
    # =========================

    @staticmethod
    def add_change_record(env_type_id, env_type_name, param_name, change_type,
                          old_value, new_value, operator, import_summary=None):
        """写入变更记录"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO env_param_change_history
            (env_type_id, env_type_name, param_name, change_type, old_value, new_value, operator, import_summary)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ''', (env_type_id, env_type_name, param_name, change_type,
              old_value, new_value, operator, import_summary))
        conn.commit()
        conn.close()

    @staticmethod
    def get_change_history(env_type_id=None, page=1, page_size=50):
        """分页查询变更历史"""
        offset = (page - 1) * page_size
        conn = get_db_connection()
        cursor = conn.cursor()
        if env_type_id:
            cursor.execute('''
                SELECT id, env_type_id, env_type_name, param_name, change_type,
                       old_value, new_value, operator, import_summary, created_at
                FROM env_param_change_history
                WHERE env_type_id = ?
                ORDER BY created_at DESC
                LIMIT ? OFFSET ?
            ''', (env_type_id, page_size, offset))
            cursor.execute('SELECT COUNT(*) AS total FROM env_param_change_history WHERE env_type_id = ?',
                           (env_type_id,))
        else:
            cursor.execute('''
                SELECT id, env_type_id, env_type_name, param_name, change_type,
                       old_value, new_value, operator, import_summary, created_at
                FROM env_param_change_history
                ORDER BY created_at DESC
                LIMIT ? OFFSET ?
            ''', (page_size, offset))
            cursor.execute('SELECT COUNT(*) AS total FROM env_param_change_history')
        rows = cursor.fetchall()
        total_row = cursor.fetchone()
        conn.close()
        total = dict(total_row)['total'] if total_row else 0
        return {
            'changes': [dict(r) for r in rows],
            'total': total,
            'page': page,
            'page_size': page_size,
        }

    # =========================
    # 任务环境关联
    # =========================

    @staticmethod
    def get_task_association(task_id):
        """查询任务关联的环境类型和参数快照"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT id, task_id, env_type_id, env_type_name,
                   param_snapshot_json, match_accuracy, associated_at
            FROM task_env_association WHERE task_id = ?
        ''', (task_id,))
        row = cursor.fetchone()
        conn.close()
        if not row:
            return None
        result = dict(row)
        if result.get('param_snapshot_json'):
            try:
                result['param_snapshot'] = json.loads(result['param_snapshot_json'])
            except (json.JSONDecodeError, TypeError):
                result['param_snapshot'] = []
        else:
            result['param_snapshot'] = []
        return result

    @staticmethod
    def associate_with_task(task_id, env_type_id, match_accuracy):
        """关联环境类型到任务，生成参数快照深拷贝"""
        env_type_name = None
        snapshot = []
        if env_type_id:
            env_type = EnvParamModel.get_type_by_id(env_type_id)
            if env_type:
                env_type_name = env_type.get('name')
                items = EnvParamModel.get_items_by_type(env_type_id)
                snapshot = [
                    {
                        'category': it.get('category'),
                        'param_name': it.get('param_name'),
                        'param_value': it.get('param_value'),
                        'value_type': it.get('value_type'),
                        'condition_expr': it.get('condition_expr'),
                        'default_value': it.get('default_value'),
                    }
                    for it in items
                ]

        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT id FROM task_env_association WHERE task_id = ?', (task_id,))
        existing = cursor.fetchone()
        snapshot_json = json.dumps(snapshot, ensure_ascii=False) if snapshot else None
        if existing:
            cursor.execute('''
                UPDATE task_env_association
                SET env_type_id = ?, env_type_name = ?, param_snapshot_json = ?, match_accuracy = ?
                WHERE task_id = ?
            ''', (env_type_id, env_type_name, snapshot_json, match_accuracy, task_id))
        else:
            cursor.execute('''
                INSERT INTO task_env_association
                (task_id, env_type_id, env_type_name, param_snapshot_json, match_accuracy)
                VALUES (?, ?, ?, ?, ?)
            ''', (task_id, env_type_id, env_type_name, snapshot_json, match_accuracy))
        conn.commit()
        conn.close()
        return {
            'task_id': task_id,
            'env_type_id': env_type_id,
            'env_type_name': env_type_name,
            'match_accuracy': match_accuracy,
        }
