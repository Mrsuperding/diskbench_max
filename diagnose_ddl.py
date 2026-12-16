# -*- coding: utf-8 -*-
"""Diagnose MySQL version and DDL issue."""
import os
import pymysql

MYSQL_HOST = os.environ.get('MYSQL_HOST', '192.168.192.1')
MYSQL_PORT = 3306
MYSQL_USER = 'root'
MYSQL_PASSWORD = '123456'
MYSQL_DATABASE = 'fio_perf_test'

# Check MySQL version
conn = pymysql.connect(host=MYSQL_HOST, port=MYSQL_PORT, user=MYSQL_USER, password=MYSQL_PASSWORD)
cursor = conn.cursor()
cursor.execute("SELECT VERSION()")
print(f"MySQL version: {cursor.fetchone()[0]}")
cursor.execute("SET GLOBAL sql_mode = ''")
cursor.execute("SET SESSION sql_mode = ''")
cursor.execute("SELECT @@GLOBAL.sql_mode, @@SESSION.sql_mode")
row = cursor.fetchone()
print(f"Global: '{row[0]}'  Session: '{row[1]}'")

# Try creating a test table with 0000-00-00 default
try:
    cursor.execute("CREATE DATABASE IF NOT EXISTS test_sqlmode")
    cursor.execute("USE test_sqlmode")
    cursor.execute("DROP TABLE IF EXISTS test_dt")
    cursor.execute("CREATE TABLE test_dt (id INT, created_at DATETIME DEFAULT '0000-00-00 00:00:00')")
    print("Test table with 0000-00-00 created OK")
    cursor.execute("DROP TABLE test_dt")
except Exception as e:
    print(f"Test table FAILED: {e}")
    # Try with TIMESTAMP
    try:
        cursor.execute("CREATE TABLE test_dt (id INT, created_at TIMESTAMP DEFAULT '0000-00-00 00:00:00')")
        print("TIMESTAMP with 0000-00-00 created OK")
        cursor.execute("DROP TABLE test_dt")
    except Exception as e2:
        print(f"TIMESTAMP also FAILED: {e2}")

# Check what the DDL looks like in init_db_mysql.py
print("\n=== Checking init_db_mysql.py for created_at DDL ===")
with open('/app/init_db_mysql.py', 'r') as f:
    content = f.read()

# Find lines with created_at
for i, line in enumerate(content.split('\n')):
    if 'created_at' in line.lower():
        print(f"  L{i+1}: {line.strip()}")

# Check if patch is present
if "SET SESSION sql_mode" in content:
    idx = content.find("SET SESSION sql_mode")
    print(f"\n=== Patch found at char {idx} ===")
    print(content[idx-50:idx+100])

# Try the actual DDL from init_db_mysql.py
print("\n=== Trying actual DDL with sql_mode='' ===")
cursor.execute("USE fio_perf_test")
# Find a CREATE TABLE with created_at
import re
tables = re.findall(r'CREATE TABLE IF NOT EXISTS (\w+)', content)
print(f"Tables in DDL: {tables[:10]}...")

# Try creating jump_hosts table manually
try:
    cursor.execute("SET SESSION sql_mode = ''")
    # Drop and recreate to test
    cursor.execute("DROP TABLE IF EXISTS jump_hosts")
    # Extract the jump_hosts DDL
    match = re.search(r'CREATE TABLE IF NOT EXISTS jump_hosts.*?;', content, re.DOTALL)
    if match:
        ddl = match.group(0)
        print(f"DDL: {ddl[:200]}...")
        cursor.execute(ddl)
        print("jump_hosts created OK!")
    else:
        print("Could not find jump_hosts DDL")
except Exception as e:
    print(f"jump_hosts FAILED: {e}")

conn.close()
