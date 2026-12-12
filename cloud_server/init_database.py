import os
import re
import sys
from typing import Iterable, List

import pymysql

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from farm_inputs.llm_config import get_db_config


def load_config():
    config = get_db_config()
    print("[OK] Loaded database config from farm_inputs.llm_config/.env")
    print(f"  Database: {config.get('database')}")
    print(f"  User: {config.get('user')}")
    return config

def read_schema_file():
    schema_file = os.path.join(os.path.dirname(__file__), "database_schema.sql")

    try:
        with open(schema_file, "r", encoding="utf-8") as f:
            content = f.read()
            print(f"[OK] Read schema file: {schema_file}")
            return content
    except FileNotFoundError:
        print(f"[ERROR] Schema file not found: {schema_file}")
        raise

def _quote_identifier(identifier: str) -> str:
    if not identifier:
        raise ValueError("Database name is empty")
    return "`" + identifier.replace("`", "``") + "`"

def _connect_server(config):
    return pymysql.connect(
        host=config.get("host", "localhost"),
        port=config.get("port", 3306),
        user=config.get("user", "root"),
        password=config.get("password", ""),
        charset=config.get("charset", "utf8mb4"),
    )

def _connect_database(config):
    return pymysql.connect(
        host=config.get("host", "localhost"),
        port=config.get("port", 3306),
        user=config.get("user", "root"),
        password=config.get("password", ""),
        database=config.get("database"),
        charset=config.get("charset", "utf8mb4"),
    )

def ensure_database_exists(config):
    database = config.get("database")
    with _connect_server(config) as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                f"CREATE DATABASE IF NOT EXISTS {_quote_identifier(database)} "
                "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
            )
        conn.commit()
    print(f"[OK] Database ensured: {database}")

def split_sql_statements(sql_content: str) -> List[str]:
    statements = []
    current = []

    for raw_line in sql_content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("--"):
            continue

        current.append(raw_line)
        if line.endswith(";"):
            statement = "\n".join(current).strip()
            if statement:
                statements.append(statement)
            current = []

    if current:
        statement = "\n".join(current).strip()
        if statement:
            statements.append(statement)

    return statements

def table_names_from_schema(sql_content: str) -> List[str]:
    names = []
    pattern = re.compile(r"CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+`?([A-Za-z0-9_]+)`?", re.I)
    for match in pattern.finditer(sql_content):
        name = match.group(1)
        if name not in names:
            names.append(name)
    return names

def execute_sql_script(config, sql_content):
    try:
        ensure_database_exists(config)

        conn = _connect_database(config)
        print(f"[OK] Connected database: {config.get('database')}")
        cursor = conn.cursor()

        statements = split_sql_statements(sql_content)
        print(f"[INFO] Executing {len(statements)} SQL statements...")
        success_count = 0

        for i, statement in enumerate(statements, 1):
            try:
                table_name = ""
                match = re.search(
                    r"CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+`?([A-Za-z0-9_]+)`?",
                    statement,
                    re.I,
                )
                if match:
                    table_name = match.group(1)

                cursor.execute(statement)

                if table_name:
                    print(f"  [{i}/{len(statements)}] [OK] table: {table_name}")
                else:
                    print(f"  [{i}/{len(statements)}] [OK] statement executed")

                success_count += 1
            except pymysql.Error as e:
                print(f"  [{i}/{len(statements)}] [ERROR] SQL failed: {e}")

        conn.commit()
        print(f"[OK] Executed {success_count}/{len(statements)} statements")

        expected_tables = table_names_from_schema(sql_content)
        verified = verify_tables(cursor, expected_tables)

        cursor.close()
        conn.close()

        return success_count == len(statements) and verified

    except pymysql.Error as e:
        print(f"[ERROR] Database bootstrap failed: {e}")
        return False

def verify_tables(cursor, required_tables: Iterable[str]):
    required_tables = list(required_tables)
    cursor.execute("SHOW TABLES")
    existing_tables = {row[0].lower(): row[0] for row in cursor.fetchall()}

    print("[INFO] Database tables:")
    all_exist = True

    for table in required_tables:
        actual_table = existing_tables.get(table.lower())
        if actual_table:
            cursor.execute(f"SELECT COUNT(*) FROM {_quote_identifier(actual_table)}")
            count = cursor.fetchone()[0]
            print(f"  [OK] {table} (rows: {count})")
        else:
            print(f"  [ERROR] {table} (missing)")
            all_exist = False

    if all_exist:
        print(f"[OK] All {len(required_tables)} schema tables exist")
    else:
        print("[ERROR] Some schema tables are missing")

    return all_exist

def ensure_database_initialized():
    config = load_config()
    sql_content = read_schema_file()
    return execute_sql_script(config, sql_content)

def main():
    print("=" * 60)
    print("Database schema bootstrap")
    print("=" * 60)

    success = ensure_database_initialized()

    print("=" * 60)
    if success:
        print("[OK] Database schema bootstrap completed")
    else:
        print("[ERROR] Database schema bootstrap failed")
    print("=" * 60)

    return 0 if success else 1

if __name__ == "__main__":
    sys.exit(main())
