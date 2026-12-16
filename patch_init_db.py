#!/usr/bin/env python3
"""Fix init_db_mysql.py for MariaDB 5.5 compatibility and run in container."""
import re
import sys
import os

# Read original init_db_mysql.py
with open('init_db_mysql.py', 'r', encoding='utf-8') as f:
    content = f.read()

# Fix 1: Handle MariaDB 5.5 TIMESTAMP limitation
# MariaDB 5.5 only allows ONE TIMESTAMP column with CURRENT_TIMESTAMP per table
# Strategy: updated_at → DATETIME DEFAULT NULL (no auto-update), created_at → TIMESTAMP DEFAULT CURRENT_TIMESTAMP
content = content.replace(
    'DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP',
    'DATETIME DEFAULT NULL'
)
content = content.replace(
    'DATETIME DEFAULT CURRENT_TIMESTAMP',
    'TIMESTAMP DEFAULT CURRENT_TIMESTAMP'
)

# Fix 2: Add ROW_FORMAT=DYNAMIC to all ENGINE=InnoDB lines
# This enables innodb_large_prefix for longer indexes
content = re.sub(
    r'ENGINE=InnoDB DEFAULT CHARSET=utf8mb4',
    'ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 ROW_FORMAT=DYNAMIC',
    content
)
content = re.sub(
    r'ENGINE=InnoDB DEFAULT CHARSET=utf8(?!mb)',
    'ENGINE=InnoDB DEFAULT CHARSET=utf8 ROW_FORMAT=DYNAMIC',
    content
)

# Fix 3: Add SET statements before table creation
# Insert after MYSQL_CONFIG definition
set_sql = """
# MariaDB 5.5 compatibility settings
_SET_GLOBAL_SQL = [
    "SET GLOBAL innodb_file_format = 'Barracuda'",
    "SET GLOBAL innodb_large_prefix = ON",
    "SET GLOBAL innodb_file_per_table = ON",
]
"""

# Insert before create_database_if_not_exists function
content = content.replace(
    'def create_database_if_not_exists():',
    set_sql + '\ndef create_database_if_not_exists():'
)

# Fix 4: Make INDEXES_SQL catch all errors (not just OperationalError)
content = content.replace(
    "    for sql in INDEXES_SQL:\n        try:\n            cursor.execute(sql)\n        except pymysql.err.OperationalError as e:\n            if 'Duplicate key name' in str(e):\n                pass\n            else:\n                print(f'INDEX ERROR: {e}')",
    "    for sql in INDEXES_SQL:\n        try:\n            cursor.execute(sql)\n        except Exception as e:\n            if 'Duplicate key name' in str(e):\n                pass\n            else:\n                print(f'INDEX ERROR: {e}')"
)

# Fix 5: Add SET GLOBAL execution in init_database
content = content.replace(
    "def init_database():\n    \"\"\"创建所有表并插入默认数据\"\"\"\n    create_database_if_not_exists()\n\n    conn = pymysql.connect(**MYSQL_CONFIG)\n    cursor = conn.cursor()",
    "def init_database():\n    \"\"\"创建所有表并插入默认数据\"\"\"\n    create_database_if_not_exists()\n\n    conn = pymysql.connect(**MYSQL_CONFIG)\n    cursor = conn.cursor()\n\n    # Apply MariaDB 5.5 compatibility settings\n    for sql in _SET_GLOBAL_SQL:\n        try:\n            cursor.execute(sql)\n        except Exception as e:\n            print(f'Warning: {sql} failed: {e}')"
)

# Write patched version
patched_path = 'init_db_mysql_patched.py'
with open(patched_path, 'w', encoding='utf-8') as f:
    f.write(content)

print(f'Patched version written to {patched_path}')
print(f'Changes:')
print(f'  - DATETIME DEFAULT CURRENT_TIMESTAMP → TIMESTAMP DEFAULT CURRENT_TIMESTAMP')
print(f'  - Added ROW_FORMAT=DYNAMIC to all InnoDB tables')
print(f'  - Added SET GLOBAL innodb_large_prefix=ON')
