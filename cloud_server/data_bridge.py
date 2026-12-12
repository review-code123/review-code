import pymysql
import json
import logging
import os
from typing import Dict, List, Optional, Any
from datetime import datetime
from contextlib import contextmanager
from farm_inputs.llm_config import get_db_config

logger = logging.getLogger(__name__)


class DatabaseBridge:
    def __init__(self, config_file: str = None):
        if config_file is None:
            self.config = get_db_config()
        else:
            self.config = self._load_config(config_file)

        self.connection = None

    def _load_config(self, config_file: str) -> Dict:
        try:
            logger.info(f"尝试加载配置文件: {config_file}")
            with open(config_file, 'r', encoding='utf-8') as f:
                config = json.load(f)
                logger.info(f"成功加载配置文件，数据库: {config.get('database', 'unknown')}")

                has_password = bool(config.get('password'))
                logger.info(f"数据库用户: {config.get('user', 'unknown')}, 密码已设置: {has_password}")
                return config
        except FileNotFoundError:
            logger.error(f"配置文件不存在: {config_file}")
            logger.warning("使用默认配置（空密码），这可能导致连接失败！")
            return get_db_config()
        except json.JSONDecodeError as e:
            logger.error(f"配置文件格式错误: {config_file}, 错误: {e}")
            logger.warning("使用默认配置（空密码）")
            return get_db_config()

    @contextmanager
    def get_connection(self):
        from farm_inputs.llm_config import get_db_config
        config = get_db_config()
        password = config.get("password", "")
        if not password:
            raise pymysql.err.OperationalError(
                1045,
                "请设置数据库连接参数 DB_PASSWORD"
            )
        conn = pymysql.connect(
            host=config.get("host", "localhost"),
            port=config.get("port", 3306),
            user=config.get("user", "root"),
            password=password,
            database=config.get("database", "farm_scheduling"),
            charset='utf8mb4',
            cursorclass=pymysql.cursors.DictCursor,
            autocommit=True
        )
        try:
            with conn.cursor() as cursor:
                cursor.execute("SET SESSION TRANSACTION ISOLATION LEVEL READ COMMITTED")

            yield conn

        except Exception as e:
            logger.error(f"数据库操作失败: {e}")
            raise
        finally:
            conn.close()

    def get_machine_info(self, machine_id: str) -> Optional[Dict]:
        with self.get_connection() as conn:
            with conn.cursor() as cursor:
                sql = "SELECT * FROM machines WHERE machine_id = %s"
                cursor.execute(sql, (machine_id,))
                return cursor.fetchone()

    def get_all_machines(self) -> List[Dict]:
        with self.get_connection() as conn:
            with conn.cursor() as cursor:
                sql = "SELECT * FROM machines"
                cursor.execute(sql)
                return cursor.fetchall()

    def register_machine(self, machine_data: Dict) -> bool:
        with self.get_connection() as conn:
            with conn.cursor() as cursor:
                optional_fields = [
                    'line_count', 'line_spacing', 'furrow_width',
                    'plant_spacing', 'sowing_depth', 'work_capacity',
                    'pesticide_application_rate', 'flight_altitude'
                ]
                for field in optional_fields:
                    if field not in machine_data:
                        machine_data[field] = None

                sql = """
                INSERT INTO machines (machine_id, machine_type, machine_name, machine_model,
                                     oil_capacity, work_speed, work_fuel,
                                     road_speed, road_fuel, safe_oil_threshold,
                                     line_count, line_spacing, furrow_width,
                                     plant_spacing, sowing_depth, work_capacity,
                                     pesticide_application_rate, flight_altitude)
                VALUES (%(machine_id)s, %(machine_type)s, %(machine_name)s, %(machine_model)s,
                        %(oil_capacity)s, %(work_speed)s, %(work_fuel)s,
                        %(road_speed)s, %(road_fuel)s, %(safe_oil_threshold)s,
                        %(line_count)s, %(line_spacing)s, %(furrow_width)s,
                        %(plant_spacing)s, %(sowing_depth)s, %(work_capacity)s,
                        %(pesticide_application_rate)s, %(flight_altitude)s)
                ON DUPLICATE KEY UPDATE
                    machine_type = VALUES(machine_type),
                    machine_name = VALUES(machine_name),
                    machine_model = VALUES(machine_model),
                    oil_capacity = VALUES(oil_capacity),
                    work_speed = VALUES(work_speed),
                    work_fuel = VALUES(work_fuel),
                    road_speed = VALUES(road_speed),
                    road_fuel = VALUES(road_fuel),
                    safe_oil_threshold = VALUES(safe_oil_threshold),
                    line_count = VALUES(line_count),
                    line_spacing = VALUES(line_spacing),
                    furrow_width = VALUES(furrow_width),
                    plant_spacing = VALUES(plant_spacing),
                    sowing_depth = VALUES(sowing_depth),
                    work_capacity = VALUES(work_capacity),
                    pesticide_application_rate = VALUES(pesticide_application_rate),
                    flight_altitude = VALUES(flight_altitude),
                    updated_at = CURRENT_TIMESTAMP
                """
                cursor.execute(sql, machine_data)
                return True

    def update_machine_status(self, status_data: Dict) -> bool:
        with self.get_connection() as conn:
            with conn.cursor() as cursor:
                machine_id = status_data.get('machine_id')
                if not machine_id:
                    logger.error("machine_id 是必需字段")
                    return False

                fields = ['machine_id']
                values_placeholders = ['%(machine_id)s']
                update_clauses = []

                optional_fields = ['status', 'position_x', 'position_y', 'fuel_level',
                                 'current_task_id', 'current_plot_id', 'task_type',
                                 'progress', 'current_path_point', 'total_path_points']

                for field in optional_fields:
                    if field in status_data:
                        value = status_data[field]

                        if field == 'task_type' and isinstance(value, list):
                            status_data[field] = json.dumps(value, ensure_ascii=False)

                        fields.append(field)
                        values_placeholders.append(f'%({field})s')
                        update_clauses.append(f"{field} = VALUES({field})")

                sql = f"""
                INSERT INTO machine_status
                ({', '.join(fields)})
                VALUES ({', '.join(values_placeholders)})
                ON DUPLICATE KEY UPDATE
                    {', '.join(update_clauses)},
                    update_time = CURRENT_TIMESTAMP
                """

                cursor.execute(sql, status_data)
                logger.debug(f"[AUTOCOMMIT] 农机状态已实时更新到数据库: {status_data.get('machine_id')}, "
                           f"位置=({status_data.get('position_x')}, {status_data.get('position_y')})")
                return True

    def get_machine_status(self, machine_id: str) -> Optional[Dict]:
        with self.get_connection() as conn:
            with conn.cursor() as cursor:
                sql = "SELECT * FROM machine_status WHERE machine_id = %s"
                cursor.execute(sql, (machine_id,))
                result = cursor.fetchone()

                if result and result.get('task_type'):
                    try:
                        result['task_type'] = json.loads(result['task_type'])
                    except (json.JSONDecodeError, TypeError):
                        pass

                return result

    def get_all_machine_status(self) -> List[Dict]:
        with self.get_connection() as conn:
            with conn.cursor() as cursor:
                sql = """
                SELECT ms.*, m.machine_type, m.machine_name, m.machine_model
                FROM machine_status ms
                LEFT JOIN machines m ON ms.machine_id = m.machine_id
                """
                cursor.execute(sql)
                results = cursor.fetchall()

                for result in results:
                    if result.get('task_type'):
                        try:
                            result['task_type'] = json.loads(result['task_type'])
                        except (json.JSONDecodeError, TypeError):
                            pass

                return results

    def create_command(self, command_data: Dict) -> int:
        with self.get_connection() as conn:
            with conn.cursor() as cursor:
                cmd_data_content = command_data.get("command_data", {})

                sql = """
                INSERT INTO commands (machine_id, command_type, command_data, priority, status)
                VALUES (%(machine_id)s, %(command_type)s, %(command_data)s, %(priority)s, 'pending')
                ON DUPLICATE KEY UPDATE
                    command_type = VALUES(command_type),
                    command_data = VALUES(command_data),
                    priority = VALUES(priority),
                    created_at = CURRENT_TIMESTAMP,
                    sent_at = NULL,
                    ack_at = NULL,
                    completed_at = NULL,
                    error_message = NULL
                """
                cursor.execute(sql, {
                    "machine_id": command_data["machine_id"],
                    "command_type": command_data["command_type"],
                    "command_data": json.dumps(command_data.get("command_data", {})),
                    "priority": command_data.get("priority", 0)
                })

                command_id = cursor.lastrowid
                if command_id == 0:
                    cursor.execute(
                        "SELECT command_id FROM commands WHERE machine_id = %s AND status = 'pending'",
                        (command_data["machine_id"],)
                    )
                    result = cursor.fetchone()
                    command_id = result['command_id'] if result else 0

                logger.info(f"[AUTOCOMMIT] 指令已创建/更新, ID: {command_id}, machine_id: {command_data['machine_id']}")

                cursor.execute("SELECT command_data FROM commands WHERE command_id = %s", (command_id,))
                stored_data = cursor.fetchone()

                return command_id

    def get_pending_commands(self, machine_id: Optional[str] = None) -> List[Dict]:
        with self.get_connection() as conn:
            with conn.cursor() as cursor:
                if machine_id:
                    sql = """
                    SELECT * FROM commands
                    WHERE machine_id = %s AND status = 'pending'
                    ORDER BY priority DESC, created_at ASC
                    """
                    cursor.execute(sql, (machine_id,))
                else:
                    sql = """
                    SELECT * FROM commands
                    WHERE status = 'pending'
                    ORDER BY priority DESC, created_at ASC
                    """
                    cursor.execute(sql)

                results = cursor.fetchall()

                for result in results:
                    if result.get('command_data'):
                        original_json = result['command_data']
                        result['command_data'] = json.loads(original_json)

                        cmd_id = result['command_id']
                        mid = result['machine_id']

                return results

    def update_command_status(self, command_id: int, status: str,
                            error_message: Optional[str] = None) -> bool:

        with self.get_connection() as conn:
            with conn.cursor() as cursor:
                cursor.execute("SELECT machine_id FROM commands WHERE command_id = %s", (command_id,))
                result = cursor.fetchone()
                if not result:
                    logger.warning(f"指令不存在: command_id={command_id}")
                    return False

                machine_id = result['machine_id']

                cursor.execute("""
                    DELETE FROM commands
                    WHERE machine_id = %s AND status = %s AND command_id != %s
                """, (machine_id, status, command_id))

                deleted_count = cursor.rowcount
                if deleted_count > 0:
                    logger.info(f"删除了 {deleted_count} 条冲突的指令 (machine_id={machine_id}, status={status})")

                timestamp_field = {
                    'sent': 'sent_at',
                    'acknowledged': 'ack_at',
                    'completed': 'completed_at'
                }.get(status)

                if timestamp_field:
                    sql = f"""
                    UPDATE commands
                    SET status = %s, {timestamp_field} = CURRENT_TIMESTAMP, error_message = %s
                    WHERE command_id = %s
                    """
                else:
                    sql = """
                    UPDATE commands
                    SET status = %s, error_message = %s
                    WHERE command_id = %s
                    """

                cursor.execute(sql, (status, error_message, command_id))
                return True

    def clear_pending_commands(self, machine_id: str) -> int:

        with self.get_connection() as conn:
            with conn.cursor() as cursor:
                cursor.execute("""
                    DELETE FROM commands
                    WHERE machine_id = %s AND status = 'pending'
                """, (machine_id,))
                deleted_count = cursor.rowcount
                if deleted_count > 0:
                    logger.info(f"[清理旧指令] 农机 {machine_id} 删除了 {deleted_count} 条 pending 指令")
                return deleted_count

    def create_work_history(self, history_data: Dict) -> int:
        with self.get_connection() as conn:
            with conn.cursor() as cursor:
                sql = """
                INSERT INTO work_history
                (machine_id, plot_id, task_type, start_time, end_time,
                 start_position_x, start_position_y, end_position_x, end_position_y,
                 start_fuel, end_fuel, fuel_consumed, area_worked, work_duration, status, notes)
                VALUES (%(machine_id)s, %(plot_id)s, %(task_type)s, %(start_time)s, %(end_time)s,
                        %(start_position_x)s, %(start_position_y)s, %(end_position_x)s, %(end_position_y)s,
                        %(start_fuel)s, %(end_fuel)s, %(fuel_consumed)s, %(area_worked)s,
                        %(work_duration)s, %(status)s, %(notes)s)
                """
                cursor.execute(sql, history_data)
                return cursor.lastrowid

    def get_work_history(self, machine_id: Optional[str] = None,
                        limit: int = 100) -> List[Dict]:

        with self.get_connection() as conn:
            with conn.cursor() as cursor:
                if machine_id:
                    sql = """
                    SELECT * FROM work_history
                    WHERE machine_id = %s
                    ORDER BY start_time DESC
                    LIMIT %s
                    """
                    cursor.execute(sql, (machine_id, limit))
                else:
                    sql = """
                    SELECT * FROM work_history
                    ORDER BY start_time DESC
                    LIMIT %s
                    """
                    cursor.execute(sql, (limit,))
                return cursor.fetchall()

    def get_work_statistics(self, machine_id: str,
                           start_date: Optional[str] = None,
                           end_date: Optional[str] = None) -> Dict:

        with self.get_connection() as conn:
            with conn.cursor() as cursor:
                conditions = ["machine_id = %s"]
                params = [machine_id]

                if start_date:
                    conditions.append("start_time >= %s")
                    params.append(start_date)
                if end_date:
                    conditions.append("start_time <= %s")
                    params.append(end_date)

                where_clause = " AND ".join(conditions)

                sql = f"""
                SELECT
                    COUNT(*) as total_tasks,
                    SUM(area_worked) as total_area,
                    SUM(fuel_consumed) as total_fuel,
                    SUM(work_duration) as total_hours,
                    AVG(fuel_consumed / NULLIF(area_worked, 0)) as avg_fuel_per_area
                FROM work_history
                WHERE {where_clause} AND status = 'completed'
                """
                cursor.execute(sql, params)
                return cursor.fetchone() or {}

    def log_error(self, error_data: Dict) -> int:
        with self.get_connection() as conn:
            with conn.cursor() as cursor:
                sql = """
                INSERT INTO error_logs
                (machine_id, error_type, error_message, error_data, severity)
                VALUES (%(machine_id)s, %(error_type)s, %(error_message)s,
                        %(error_data)s, %(severity)s)
                """
                error_data['error_data'] = json.dumps(error_data.get('error_data', {}))
                cursor.execute(sql, error_data)
                return cursor.lastrowid

    def get_error_logs(self, machine_id: Optional[str] = None,
                      severity: Optional[str] = None,
                      limit: int = 100) -> List[Dict]:

        with self.get_connection() as conn:
            with conn.cursor() as cursor:
                conditions = []
                params = []

                if machine_id:
                    conditions.append("machine_id = %s")
                    params.append(machine_id)
                if severity:
                    conditions.append("severity = %s")
                    params.append(severity)

                where_clause = " AND ".join(conditions) if conditions else "1=1"

                sql = f"""
                SELECT * FROM error_logs
                WHERE {where_clause}
                ORDER BY occurred_at DESC
                LIMIT %s
                """
                params.append(limit)
                cursor.execute(sql, params)

                results = cursor.fetchall()
                for result in results:
                    if result.get('error_data'):
                        result['error_data'] = json.loads(result['error_data'])
                return results

    def log_connection_event(self, machine_id: str, event_type: str,
                            ip_address: Optional[str] = None) -> int:

        with self.get_connection() as conn:
            with conn.cursor() as cursor:
                sql = """
                INSERT INTO connection_logs (machine_id, event_type, ip_address)
                VALUES (%s, %s, %s)
                """
                cursor.execute(sql, (machine_id, event_type, ip_address))
                return cursor.lastrowid

    def create_system_event(self, event_type: str, machine_id: str,
                           event_data: Dict, priority: int = 0) -> int:

        with self.get_connection() as conn:
            with conn.cursor() as cursor:
                sql = """
                INSERT INTO system_events (event_type, machine_id, event_data, priority)
                VALUES (%s, %s, %s, %s)
                """
                cursor.execute(sql, (
                    event_type,
                    machine_id,
                    json.dumps(event_data, ensure_ascii=False),
                    priority
                ))
                return cursor.lastrowid

    def get_pending_events(self, limit: int = 100) -> List[Dict]:
        with self.get_connection() as conn:
            with conn.cursor() as cursor:
                sql = """
                SELECT * FROM system_events
                WHERE status = 'pending'
                ORDER BY priority DESC, created_at ASC
                LIMIT %s
                """
                cursor.execute(sql, (limit,))
                results = cursor.fetchall()

                for result in results:
                    if result.get('event_data'):
                        result['event_data'] = json.loads(result['event_data'])
                return results

    def update_event_status(self, event_id: int, status: str,
                           processor: Optional[str] = None,
                           notes: Optional[str] = None) -> bool:

        with self.get_connection() as conn:
            with conn.cursor() as cursor:
                if status == 'processed':
                    sql = """
                    UPDATE system_events
                    SET status = %s, processed_at = NOW(), processor = %s, notes = %s
                    WHERE event_id = %s
                    """
                    cursor.execute(sql, (status, processor, notes, event_id))
                else:
                    sql = """
                    UPDATE system_events
                    SET status = %s, processor = %s, notes = %s
                    WHERE event_id = %s
                    """
                    cursor.execute(sql, (status, processor, notes, event_id))
                return cursor.rowcount > 0

    def discard_pending_events(self,
                               event_types: List[str],
                               machine_ids: Optional[List[str]] = None,
                               processor: str = 'CloudClient',
                               notes: Optional[str] = None) -> int:

        normalized_event_types = [
            str(event_type or '').strip()
            for event_type in event_types
            if str(event_type or '').strip()
        ]
        if not normalized_event_types:
            return 0

        normalized_machine_ids = None
        if machine_ids is not None:
            normalized_machine_ids = [
                str(machine_id or '').strip()
                for machine_id in machine_ids
                if str(machine_id or '').strip()
            ] or None

        with self.get_connection() as conn:
            with conn.cursor() as cursor:
                event_placeholders = ', '.join(['%s'] * len(normalized_event_types))
                sql = f"""
                UPDATE system_events
                SET status = 'processed', processed_at = NOW(), processor = %s, notes = %s
                WHERE status = 'pending'
                  AND event_type IN ({event_placeholders})
                """
                params: List[Any] = [processor, notes, *normalized_event_types]

                if normalized_machine_ids:
                    machine_placeholders = ', '.join(['%s'] * len(normalized_machine_ids))
                    sql += f"\n  AND machine_id IN ({machine_placeholders})"
                    params.extend(normalized_machine_ids)

                cursor.execute(sql, tuple(params))
                return cursor.rowcount

    def execute_query(self, query: str, params: tuple = None) -> bool:
        with self.get_connection() as conn:
            with conn.cursor() as cursor:
                cursor.execute(query, params)
                return True

_db_bridge_instance: Optional[DatabaseBridge] = None


def get_db_bridge() -> DatabaseBridge:
    global _db_bridge_instance
    if _db_bridge_instance is None:
        _db_bridge_instance = DatabaseBridge()
    return _db_bridge_instance


def save_shared_state_snapshot(snapshot_dict: dict) -> bool:
    try:
        from farm_inputs.llm_config import get_db_config
        import json as _json
        import pymysql
        import pymysql.cursors

        config = get_db_config()
        password = config.get("password", "")
        if not password:
            return False

        conn = pymysql.connect(
            host=config.get("host", "localhost"),
            port=config.get("port", 3306),
            user=config.get("user", "root"),
            password=password,
            database=config.get("database", "farm_scheduling"),
            charset="utf8mb4",
            cursorclass=pymysql.cursors.DictCursor,
            autocommit=False,
        )
        try:
            sql = (
                "INSERT IGNORE INTO shared_state_snapshots "
                "(state_id, state_version, parent_version, operation_date, "
                " operation_stage, source_session_id, operator_name, "
                " changed_fields, state_json) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)"
            )
            params = (
                snapshot_dict.get('state_id', ''),
                snapshot_dict.get('version', 0),
                snapshot_dict.get('parent_version'),
                snapshot_dict.get('current_date'),
                snapshot_dict.get('operation_stage', 'unknown'),
                snapshot_dict.get('source_session_id'),
                snapshot_dict.get('last_operator', 'unknown'),
                _json.dumps(snapshot_dict.get('changed_fields', []), ensure_ascii=False),
                _json.dumps(snapshot_dict, ensure_ascii=False, default=str),
            )
            with conn.cursor() as cur:
                cur.execute(sql, params)
            conn.commit()
            return True
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
    except Exception:
        return False


def save_snapshot_if_parent_current(
    state_id: str,
    expected_parent_version,
    snapshot_dict: dict,
) -> str:
    try:
        from farm_inputs.llm_config import get_db_config
        import json as _json
        import pymysql
        import pymysql.cursors

        if not state_id:
            return "failed"

        config = get_db_config()
        password = config.get("password", "")
        if not password:
            return "failed"

        conn = pymysql.connect(
            host=config.get("host", "localhost"),
            port=config.get("port", 3306),
            user=config.get("user", "root"),
            password=password,
            database=config.get("database", "farm_scheduling"),
            charset="utf8mb4",
            cursorclass=pymysql.cursors.DictCursor,
            autocommit=False,
        )
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT MAX(state_version) AS max_v "
                    "FROM shared_state_snapshots WHERE state_id=%s FOR UPDATE",
                    (str(state_id),),
                )
                row = cur.fetchone()
                current_latest = row.get("max_v") if row else None

                exp = expected_parent_version
                if current_latest is None:
                    if exp not in (None, 0):
                        conn.rollback()
                        return "version_conflict"
                    next_version = int(snapshot_dict.get("version", 0))
                    first_parent = snapshot_dict.get("parent_version")
                else:
                    if exp is None or int(current_latest) != int(exp):
                        conn.rollback()
                        return "version_conflict"
                    next_version = int(current_latest) + 1
                    first_parent = None

                sql = (
                    "INSERT INTO shared_state_snapshots "
                    "(state_id, state_version, parent_version, operation_date, "
                    " operation_stage, source_session_id, operator_name, "
                    " changed_fields, state_json) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)"
                )
                params = (
                    str(state_id),
                    next_version,
                    (int(current_latest) if current_latest is not None else
                     first_parent),
                    snapshot_dict.get("current_date"),
                    snapshot_dict.get("operation_stage", "unknown"),
                    snapshot_dict.get("source_session_id"),
                    snapshot_dict.get("last_operator", "unknown"),
                    _json.dumps(snapshot_dict.get("changed_fields", []),
                                ensure_ascii=False),
                    _json.dumps(snapshot_dict, ensure_ascii=False, default=str),
                )
                try:
                    cur.execute(sql, params)
                except pymysql.err.IntegrityError:
                    conn.rollback()
                    return "version_conflict"
            conn.commit()
            return "saved"
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
    except Exception:
        return "failed"


def load_shared_state_snapshot(state_id: str, version: int) -> Optional[dict]:
    try:
        bridge = get_db_bridge()
        import json as _json
        with bridge.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    'SELECT state_json FROM shared_state_snapshots '
                    'WHERE state_id=%s AND state_version=%s',
                    (state_id, version),
                )
                row = cur.fetchone()
                if row:
                    raw = row['state_json']
                    if isinstance(raw, dict):
                        return raw
                    return _json.loads(raw)
        return None
    except Exception:
        return None


def get_latest_shared_state_snapshot(state_id: str) -> Optional[dict]:
    try:
        bridge = get_db_bridge()
        import json as _json
        with bridge.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    'SELECT state_json FROM shared_state_snapshots '
                    'WHERE state_id=%s ORDER BY state_version DESC LIMIT 1',
                    (state_id,),
                )
                row = cur.fetchone()
                if row:
                    raw = row['state_json']
                    if isinstance(raw, dict):
                        return raw
                    return _json.loads(raw)
        return None
    except Exception:
        return None


def list_shared_state_versions(state_id: str) -> list:
    try:
        bridge = get_db_bridge()
        with bridge.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    'SELECT state_version, created_at FROM shared_state_snapshots '
                    'WHERE state_id=%s ORDER BY state_version ASC',
                    (state_id,),
                )
                return [{'version': r['state_version'], 'created_at': str(r['created_at'])}
                        for r in cur.fetchall()]
    except Exception:
        return []


def load_latest_shared_state_snapshot(state_id: str) -> Optional[dict]:
    try:
        bridge = get_db_bridge()
        import json as _json
        with bridge.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    'SELECT state_id, state_version, parent_version, '
                    'operation_date, operation_stage, source_session_id, '
                    'operator_name, changed_fields, state_json, created_at '
                    'FROM shared_state_snapshots '
                    'WHERE state_id=%s ORDER BY state_version DESC LIMIT 1',
                    (state_id,),
                )
                row = cur.fetchone()
                if not row:
                    return None
                raw = row.get('state_json')
                if isinstance(raw, str):
                    try:
                        row['state_json'] = _json.loads(raw)
                    except Exception:
                        pass
                return dict(row)
        return None
    except Exception:
        return None


def save_shared_state_context_links(
    state_id: str,
    source_session_id: Optional[str] = None,
    task_id: Optional[str] = None,
    machine_id: Optional[str] = None,
    plot_id: Optional[str] = None,
    state_version: Optional[int] = None,
) -> bool:
    try:
        from farm_inputs.llm_config import get_db_config
        import pymysql
        import pymysql.cursors

        if not state_id:
            return False

        config = get_db_config()
        password = config.get("password", "")
        if not password:
            return False

        conn = pymysql.connect(
            host=config.get("host", "localhost"),
            port=config.get("port", 3306),
            user=config.get("user", "root"),
            password=password,
            database=config.get("database", "farm_scheduling"),
            charset="utf8mb4",
            cursorclass=pymysql.cursors.DictCursor,
            autocommit=False,
        )
        try:
            sql = (
                "INSERT INTO shared_state_context_links "
                "(state_id, source_session_id, task_id, machine_id, plot_id, state_version) "
                "VALUES (%s, %s, %s, %s, %s, %s)"
            )
            params = (
                str(state_id),
                str(source_session_id) if source_session_id is not None else None,
                str(task_id) if task_id is not None else None,
                str(machine_id) if machine_id is not None else None,
                str(plot_id) if plot_id is not None else None,
                int(state_version) if state_version is not None else None,
            )
            with conn.cursor() as cur:
                cur.execute(sql, params)
            conn.commit()
            return True
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
    except Exception:
        return False


def find_shared_state_id_by_context(
    session_id: Optional[str] = None,
    task_id: Optional[str] = None,
    machine_id: Optional[str] = None,
    plot_id: Optional[str] = None,
) -> Optional[str]:
    try:
        bridge = get_db_bridge()

        candidates = []
        if session_id:
            candidates.append(("source_session_id = %s", (str(session_id),)))
        if machine_id and task_id and plot_id:
            candidates.append(
                ("machine_id = %s AND task_id = %s AND plot_id = %s",
                 (str(machine_id), str(task_id), str(plot_id)))
            )
        if machine_id and task_id:
            candidates.append(
                ("machine_id = %s AND task_id = %s", (str(machine_id), str(task_id)))
            )
        if task_id and plot_id:
            candidates.append(
                ("task_id = %s AND plot_id = %s", (str(task_id), str(plot_id)))
            )
        if task_id:
            candidates.append(("task_id = %s", (str(task_id),)))
        if machine_id and plot_id:
            candidates.append(
                ("machine_id = %s AND plot_id = %s", (str(machine_id), str(plot_id)))
            )
        if machine_id:
            candidates.append(("machine_id = %s", (str(machine_id),)))
        if plot_id:
            candidates.append(("plot_id = %s", (str(plot_id),)))

        if not candidates:
            return None

        with bridge.get_connection() as conn:
            with conn.cursor() as cur:
                for where_clause, params in candidates:
                    try:
                        cur.execute(
                            "SELECT state_id FROM shared_state_context_links "
                            f"WHERE {where_clause} "
                            "ORDER BY COALESCE(state_version, -1) DESC, id DESC LIMIT 1",
                            params,
                        )
                    except Exception:
                        cur.execute(
                            "SELECT state_id FROM shared_state_context_links "
                            f"WHERE {where_clause} "
                            "ORDER BY id DESC LIMIT 1",
                            params,
                        )
                    row = cur.fetchone()
                    if row and row.get("state_id"):
                        return row["state_id"]
        return None
    except Exception:
        return None


def save_unassociated_shared_state_feedback(
    feedback: dict,
    session_id: Optional[str] = None,
    task_id: Optional[str] = None,
    machine_id: Optional[str] = None,
    plot_id: Optional[str] = None,
) -> bool:
    try:
        import json as _json

        payload = {
            "feedback": feedback,
            "context": {
                "session_id": session_id,
                "task_id": task_id,
                "machine_id": machine_id,
                "plot_id": plot_id,
            },
        }
        bridge = get_db_bridge()
        mid = str(machine_id) if machine_id is not None else None
        with bridge.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO error_logs "
                    "(machine_id, error_type, error_message, error_data, severity) "
                    "VALUES (%s, %s, %s, %s, %s)",
                    (
                        mid,
                        "shared_state_unassociated_feedback",
                        "无法关联到共享决策状态的终端反馈",
                        _json.dumps(payload, ensure_ascii=False, default=str),
                        "warning",
                    ),
                )
        return True
    except Exception:
        return False
