#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Fix DDL for MariaDB 5.5 compatibility and pre-initialize test database.

MariaDB 5.5 does not support:
- DATETIME DEFAULT CURRENT_TIMESTAMP
- ON UPDATE CURRENT_TIMESTAMP for DATETIME columns
We replace these with '0000-00-00 00:00:00' (sql_mode is cleared).
"""
import os
import re
import pymysql
import sys

MYSQL_HOST = os.environ.get('MYSQL_HOST', '192.168.192.1')
MYSQL_PORT = int(os.environ.get('MYSQL_PORT', '3306'))
MYSQL_USER = os.environ.get('MYSQL_USER', 'root')
MYSQL_PASSWORD = os.environ.get('MYSQL_PASSWORD', '123456')
MYSQL_DATABASE = os.environ.get('MYSQL_DATABASE', 'fio_perf_test')

print(f"MySQL host: {MYSQL_HOST}")

# Step 1: Set global sql_mode to empty (allow all date defaults)
conn = pymysql.connect(
    host=MYSQL_HOST, port=MYSQL_PORT,
    user=MYSQL_USER, password=MYSQL_PASSWORD,
)
cursor = conn.cursor()
cursor.execute("SET GLOBAL sql_mode = ''")
cursor.execute("SELECT VERSION(), @@GLOBAL.sql_mode, @@SESSION.sql_mode")
row = cursor.fetchone()
print(f"MySQL version: {row[0]}  global sql_mode: '{row[1]}'  session sql_mode: '{row[2]}'")
conn.close()

# Step 2: Patch init_db_mysql.py for MariaDB 5.5 compatibility
init_path = '/app/init_db_mysql.py'
with open(init_path, 'r') as f:
    content = f.read()

patched = False

# Fix 1: Replace DATETIME DEFAULT CURRENT_TIMESTAMP
old_dt = "DATETIME DEFAULT CURRENT_TIMESTAMP"
new_dt = "DATETIME DEFAULT '0000-00-00 00:00:00'"
if old_dt in content:
    content = content.replace(old_dt, new_dt)
    patched = True
    print(f"Replaced: {old_dt} -> {new_dt}")

# Fix 2: Remove ON UPDATE CURRENT_TIMESTAMP (not supported for DATETIME in MariaDB 5.5)
if "ON UPDATE CURRENT_TIMESTAMP" in content:
    content = content.replace("ON UPDATE CURRENT_TIMESTAMP", "")
    patched = True
    print("Removed ON UPDATE CURRENT_TIMESTAMP (MariaDB 5.5 compat)")

# Fix 3: Add DEFAULT to DATETIME NOT NULL columns without default
# Pattern: " DATETIME NOT NULL," (with leading space to avoid partial matches)
old_nn = " DATETIME NOT NULL,"
new_nn = " DATETIME NOT NULL DEFAULT '0000-00-00 00:00:00',"
if old_nn in content:
    content = content.replace(old_nn, new_nn)
    patched = True
    print("Added DEFAULT to DATETIME NOT NULL columns")

# Fix 4: Remove any old sql_mode patches (from previous builds)
content = re.sub(
    r'    cursor\.execute\("SET SESSION sql_mode = [^"]*"\)\s*\n\s*(conn\.commit\(\)\s*\n)?',
    '',
    content
)

# Fix 5: Add SET SESSION sql_mode = '' after cursor creation in init_database
sql_mode_marker = "SET SESSION sql_mode = ''"
if sql_mode_marker not in content:
    old_conn = "conn = pymysql.connect(**MYSQL_CONFIG)\n    cursor = conn.cursor()"
    new_conn = "conn = pymysql.connect(**MYSQL_CONFIG)\n    cursor = conn.cursor()\n    cursor.execute(\"SET SESSION sql_mode = ''\")"
    if old_conn in content:
        content = content.replace(old_conn, new_conn)
        patched = True
        print("Added SET SESSION sql_mode = '' to init_database()")
    else:
        print("WARNING: Could not find connection line to add sql_mode patch")
else:
    print("SET SESSION sql_mode = '' already present")

# Fix 6: Replace utf8mb4 with utf8 (MariaDB 5.5 index size limit: 767 bytes)
# VARCHAR(255) with utf8mb4 = 255*4 = 1020 > 767 (fails)
# VARCHAR(255) with utf8 = 255*3 = 765 < 767 (works)
if "utf8mb4" in content:
    content = content.replace("utf8mb4", "utf8")
    patched = True
    print("Replaced utf8mb4 -> utf8 (index size compat)")

# Fix 7: Add ROW_FORMAT=DYNAMIC to enable 3072-byte index prefix
# innodb_large_prefix=ON is set above, but tables need ROW_FORMAT=DYNAMIC
# This fixes VARCHAR(256+) columns that still exceed 767 bytes with utf8
if "ROW_FORMAT" not in content:
    content = content.replace("ENGINE=InnoDB", "ENGINE=InnoDB ROW_FORMAT=DYNAMIC")
    patched = True
    print("Added ROW_FORMAT=DYNAMIC to all tables")
else:
    print("ROW_FORMAT already present in some tables")

# Fix 8: Replace JSON column type with LONGTEXT (MariaDB 5.5 has no JSON type)
if re.search(r'\bJSON\b', content):
    content = re.sub(r'\bJSON\b', 'LONGTEXT', content)
    patched = True
    print("Replaced JSON -> LONGTEXT (MariaDB 5.5 compat)")

# Diagnostic: check node_hardware_info DDL
if 'node_hardware_info' in content:
    idx = content.find('node_hardware_info')
    start = max(0, idx - 200)
    end = min(len(content), idx + 800)
    print("=== DDL context for node_hardware_info ===")
    print(content[start:end])
    print("=== End DDL context ===")
else:
    print("WARNING: node_hardware_info NOT FOUND in init_db_mysql.py!")

if patched:
    with open(init_path, 'w') as f:
        f.write(content)
    print("init_db_mysql.py patched successfully!")
else:
    if "DATETIME DEFAULT '0000-00-00 00:00:00'" in content:
        print("init_db_mysql.py already patched (DDL fix present)")
    else:
        print("WARNING: No patches were applied!")

# Step 3: Set environment variables for init_db_mysql
os.environ['MYSQL_HOST'] = MYSQL_HOST
os.environ['MYSQL_PORT'] = str(MYSQL_PORT)
os.environ['MYSQL_USER'] = MYSQL_USER
os.environ['MYSQL_PASSWORD'] = MYSQL_PASSWORD
os.environ['MYSQL_DATABASE'] = MYSQL_DATABASE

# Step 4: Drop and recreate database to start fresh
conn = pymysql.connect(
    host=MYSQL_HOST, port=MYSQL_PORT,
    user=MYSQL_USER, password=MYSQL_PASSWORD,
)
cursor = conn.cursor()
cursor.execute("SET GLOBAL sql_mode = ''")
# Try to enable large prefix (may not exist in MariaDB 5.5)
try:
    cursor.execute("SET GLOBAL innodb_file_format = 'Barracuda'")
    cursor.execute("SET GLOBAL innodb_large_prefix = ON")
    print("Enabled innodb_large_prefix")
except Exception:
    print("innodb_large_prefix not available (using utf8 charset workaround)")
cursor.execute(f"DROP DATABASE IF EXISTS `{MYSQL_DATABASE}`")
cursor.execute(f"CREATE DATABASE `{MYSQL_DATABASE}` CHARACTER SET utf8 COLLATE utf8_unicode_ci")
conn.close()
print(f"Database '{MYSQL_DATABASE}' recreated")

# Step 5: Call init_database()
sys.path.insert(0, '/app')
print("Calling init_database()...")
try:
    from init_db_mysql import init_database
    init_database()
    print("init_database() completed!")
except Exception as e:
    print(f"ERROR in init_database(): {e}")
    import traceback
    traceback.print_exc()
    sys.exit(1)

# Step 6: Verify tables
conn = pymysql.connect(
    host=MYSQL_HOST, port=MYSQL_PORT,
    user=MYSQL_USER, password=MYSQL_PASSWORD,
    database=MYSQL_DATABASE,
)
cursor = conn.cursor()
cursor.execute('SHOW TABLES')
tables = [r[0] for r in cursor.fetchall()]
print(f"Tables created: {len(tables)}")
for t in sorted(tables):
    print(f"  {t}")
conn.close()
print("Database pre-initialized successfully!")
