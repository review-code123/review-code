import json
import copy
import pymysql
import sys
import os


sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from farm_inputs.llm_config import get_db_config


def _get_conn():
    config = get_db_config()
    return pymysql.connect(
        host=config['host'],
        port=config['port'],
        user=config['user'],
        password=config['password'],
        database=config['database'],
        charset=config['charset'],
        cursorclass=pymysql.cursors.DictCursor
    )

class _DictProxy(dict):
    def __init__(self, loader_func):
        super().__init__()
        self._loader = loader_func

    def _reload(self):
        try:
            self.clear()
            self.update(self._loader())
        except Exception as e:
            import pymysql.err as _pymysql_err
            if isinstance(e, _pymysql_err.OperationalError):
                pass
            else:
                raise

    def __getitem__(self, key):
        self._reload()
        return super().__getitem__(key)

    def __contains__(self, key):
        self._reload()
        return super().__contains__(key)

    def get(self, key, default=None):
        self._reload()
        return super().get(key, default)

    def keys(self):
        self._reload()
        return super().keys()

    def values(self):
        self._reload()
        return super().values()

    def items(self):
        self._reload()
        return super().items()

    def __iter__(self):
        self._reload()
        return super().__iter__()

    def __len__(self):
        self._reload()
        return super().__len__()


def _load_machine_capacity_config():
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM machine_capacity_config")
            rows = cur.fetchall()
    finally:
        conn.close()

    result = {}
    for row in rows:
        key = row['machine_key']
        cfg = {
            'capacity':     row['capacity'],
            'name':         row['name'],
            'ID':           row['machine_id_label'],
            'work_type':    row['work_type'],
            'special_equipment': row['special_equipment'],
            'work_speed_range': [row['work_speed']] if row['work_speed'] is not None else [],
            'work_area_range':  [row['work_area_min'], row['work_area_max']]
                                 if row['work_area_min'] is not None else [],
            'work_fuel':    row['work_fuel'],
            'road_fuel':    row['road_fuel'],
            'road_speed':   row['road_speed'],
            'refuel_time':  row['refuel_time'],
            'safe_oil_threshold': row['safe_oil_threshold'],
            'oil_capacity': row['oil_capacity'],
        }

        if row.get('line_count')    is not None: cfg['line_count']    = row['line_count']
        if row.get('line_spacing')  is not None: cfg['line_spacing']  = row['line_spacing']
        if row.get('furrow_width')  is not None: cfg['furrow_width']  = row['furrow_width']
        if row.get('plant_spacing') is not None: cfg['plant_spacing'] = row['plant_spacing']
        if row.get('sowing_depth')  is not None: cfg['Sowing_depth']  = row['sowing_depth']
        if row.get('work_capacity') is not None: cfg['work_capacity'] = row['work_capacity']
        if row.get('pesticide_application_rate') is not None:
            cfg['pesticide_application_rate'] = row['pesticide_application_rate']
        if row.get('flight_altitude') is not None:
            cfg['flight_altitude'] = row['flight_altitude']
        result[key] = cfg
    return result

MACHINE_CAPACITY_CONFIG = _DictProxy(_load_machine_capacity_config)


def _load_warehouse_inventory_config():
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM warehouse_inventory")
            inv_rows = cur.fetchall()

            cur.execute("SELECT * FROM material_consumption_rates")
            rate_rows = cur.fetchall()
    finally:
        conn.close()

    fertilizers = {}
    pesticides  = {}
    seeds       = 0.0
    seed_stocks = {}

    for row in inv_rows:
        cat  = row['item_category']
        name = row['item_name']
        qty  = row['quantity']
        if cat == 'fertilizer':
            fertilizers[name] = qty
        elif cat == 'pesticide':
            pesticides[name] = qty
        elif cat == 'seed':
            seeds = qty
            seed_stocks[name] = qty

    fertilizer_rates        = {}
    pesticide_rates         = {}
    seed_rates              = {}
    plot_fertilizer_rates   = {}
    disease_to_pesticide    = {}

    for row in rate_rows:
        cat        = row['rate_category']
        item_name  = row['item_name']
        plot_id    = row['plot_id']
        rate_value = row['rate_value']
        mapped     = row['mapped_value']

        if cat == 'fertilizer_rate':
            fertilizer_rates[item_name] = rate_value
        elif cat == 'pesticide_rate':
            pesticide_rates[item_name] = rate_value
        elif cat == 'seed_rate':
            seed_rates[item_name] = rate_value
        elif cat == 'plot_fertilizer_rate':
            if plot_id not in plot_fertilizer_rates:
                plot_fertilizer_rates[plot_id] = {}
            plot_fertilizer_rates[plot_id][item_name] = rate_value
        elif cat == 'disease_pesticide':
            disease_to_pesticide[item_name] = mapped

    return {
        'fertilizers': fertilizers,
        'pesticides':  pesticides,
        'seeds':       seeds,
        'seed_stocks': seed_stocks,
        'consumption_rates': {
            'fertilizer_rates':      fertilizer_rates,
            'pesticide_rates':       pesticide_rates,
            'seed_rates':            seed_rates,
            'plot_fertilizer_rates': plot_fertilizer_rates,
            'disease_to_pesticide':  disease_to_pesticide,
        }
    }

WAREHOUSE_INVENTORY_CONFIG = _DictProxy(_load_warehouse_inventory_config)


def _coerce_environment_option_list(value):
    if isinstance(value, list):
        return value
    if isinstance(value, tuple):
        return list(value)

    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return [value]

        try:
            parsed = json.loads(stripped)
            return parsed if isinstance(parsed, list) else [parsed]
        except json.JSONDecodeError:
            pass

        if stripped.startswith('[') and stripped.endswith(']'):
            inner = stripped[1:-1].strip()
            if not inner:
                return []
            return [
                item.strip().strip('"').strip("'")
                for item in inner.split(',')
                if item.strip()
            ]

    return [value]

def _dump_environment_option_value(value):
    return json.dumps(_coerce_environment_option_list(value), ensure_ascii=False)

def _load_zd_operation_config():
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT plot_id, area FROM plot_config ORDER BY plot_id")
            plot_rows = cur.fetchall()
            cur.execute("SELECT plot_id, param_key, param_value FROM plot_environment_options")
            env_rows = cur.fetchall()
            cur.execute(
                "SELECT param_key, min_value, max_value FROM environment_thresholds ORDER BY sort_order"
            )
            threshold_rows = cur.fetchall()
    finally:
        conn.close()

    plot_areas = [row['area'] for row in plot_rows]
    plot_ids   = [row['plot_id'] for row in plot_rows]
    plot_count = len(plot_areas)

    environment_options = {}
    for row in env_rows:
        pid = row['plot_id']
        key = row['param_key']
        val = json.loads(row['param_value'])
        if pid not in environment_options:
            environment_options[pid] = {}
        environment_options[pid][key] = val

    for pid, opts in environment_options.items():
        has_disease  = opts.pop('has_disease',  [False])
        disease_type = opts.pop('disease_type', [None])
        opts['disease_config'] = {
            'has_disease':  has_disease[0]  if isinstance(has_disease,  list) else has_disease,
            'disease_type': disease_type[0] if isinstance(disease_type, list) else disease_type,
        }

    thresholds = {}
    for row in threshold_rows:
        thresholds[row['param_key']] = [row['min_value'], row['max_value']]

    return {
        'plot_config': {
            'plot_count': plot_count,
            'plot_areas': plot_areas,
        },
        'thresholds': thresholds,
        'environment_options': environment_options,
    }

ZD_OPERATION_CONFIG = _DictProxy(_load_zd_operation_config)


def _load_seeding_condition_config():
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT plot_id, status FROM plot_operation_status WHERE operation_type='seeding'"
            )
            rows = cur.fetchall()
    finally:
        conn.close()
    return {
        'plot_seeding_status': {row['plot_id']: row['status'] for row in rows},
        'description': '按地块配置播种状态：0=需要播种，1=已完成播种'
    }

SEEDING_CONDITION_CONFIG = _DictProxy(_load_seeding_condition_config)


def _load_bedding_condition_config():
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT plot_id, status FROM plot_operation_status WHERE operation_type='bedding'"
            )
            rows = cur.fetchall()
    finally:
        conn.close()
    return {
        'plot_bedding_status': {row['plot_id']: row['status'] for row in rows},
        'description': '按地块配置旋耕起垄状态：0=需要旋耕起垄，1=已完成旋耕起垄'
    }

BEDDING_CONDITION_CONFIG = _DictProxy(_load_bedding_condition_config)


def _load_harvest_condition_config():
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT plot_id, status FROM plot_operation_status WHERE operation_type='harvest'"
            )
            rows = cur.fetchall()
    finally:
        conn.close()
    return {
        'plot_harvest_status': {row['plot_id']: row['status'] for row in rows},
        'description': '按地块配置采收状态：0=需要采收，1=已完成采收'
    }

HARVEST_CONDITION_CONFIG = _DictProxy(_load_harvest_condition_config)


def _load_harvest_threshold_days():
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT crop_type, threshold_days FROM harvest_threshold_days")
            rows = cur.fetchall()
    finally:
        conn.close()
    return {row['crop_type']: row['threshold_days'] for row in rows}

HARVEST_THRESHOLD_DAYS = _DictProxy(_load_harvest_threshold_days)


def get_machine_capacity(machine_type):
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT capacity FROM machine_capacity_config WHERE machine_key=%s",
                (machine_type,)
            )
            row = cur.fetchone()
    finally:
        conn.close()
    return row['capacity'] if row else 0

def set_machine_capacity(machine_type, capacity):
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE machine_capacity_config SET capacity=%s WHERE machine_key=%s",
                (capacity, machine_type)
            )
            affected = cur.rowcount
        conn.commit()
    finally:
        conn.close()
    return affected > 0

def get_machine_config(machine_type):
    return MACHINE_CAPACITY_CONFIG.get(machine_type, {})

def update_machine_field(machine_type, field_name, value):
    ALLOWED_FIELDS = {
        'capacity', 'work_speed', 'work_fuel', 'road_fuel', 'road_speed',
        'refuel_time', 'safe_oil_threshold', 'oil_capacity',
        'line_count', 'line_spacing', 'furrow_width', 'plant_spacing',
        'sowing_depth', 'work_capacity', 'pesticide_application_rate', 'flight_altitude',
    }
    if field_name not in ALLOWED_FIELDS:
        return False
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"UPDATE machine_capacity_config SET {field_name}=%s WHERE machine_key=%s",
                (value, machine_type)
            )
            affected = cur.rowcount
            if affected == 0:
                cur.execute(
                    "SELECT COUNT(*) as cnt FROM machine_capacity_config WHERE machine_key=%s",
                    (machine_type,)
                )
                row = cur.fetchone()
                exists = row['cnt'] > 0 if row else False
            else:
                exists = True
        conn.commit()
    finally:
        conn.close()
    return exists

def get_fertilizer_stock(fertilizer_type):
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT quantity FROM warehouse_inventory WHERE item_category='fertilizer' AND item_name=%s",
                (fertilizer_type,)
            )
            row = cur.fetchone()
    finally:
        conn.close()
    return row['quantity'] if row else 0.0

def set_fertilizer_stock(fertilizer_type, amount):
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE warehouse_inventory SET quantity=%s WHERE item_category='fertilizer' AND item_name=%s",
                (amount, fertilizer_type)
            )
            affected = cur.rowcount
        conn.commit()
    finally:
        conn.close()
    return affected > 0

def get_pesticide_stock(pesticide_type):
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT quantity FROM warehouse_inventory WHERE item_category='pesticide' AND item_name=%s",
                (pesticide_type,)
            )
            row = cur.fetchone()
    finally:
        conn.close()
    return row['quantity'] if row else 0

def set_pesticide_stock(pesticide_type, amount):
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE warehouse_inventory SET quantity=%s WHERE item_category='pesticide' AND item_name=%s",
                (amount, pesticide_type)
            )
            affected = cur.rowcount
        conn.commit()
    finally:
        conn.close()
    return affected > 0

def get_seed_stock():
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT quantity FROM warehouse_inventory WHERE item_category='seed'"
            )
            row = cur.fetchone()
    finally:
        conn.close()
    return row['quantity'] if row else 0.0

def set_seed_stock(amount):
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE warehouse_inventory SET quantity=%s, unit=%s WHERE item_category='seed'",
                (amount, '克')
            )
        conn.commit()
    finally:
        conn.close()

_WAREHOUSE_CATEGORY_UNITS = {
    'fertilizer': '公斤',
    'pesticide': '瓶',
    'seed': '克',
}


def _normalize_warehouse_unit(item_category, unit=None):
    category = (item_category or '').strip()
    if category == 'seed':
        return _WAREHOUSE_CATEGORY_UNITS['seed']
    return (unit or '').strip() or _WAREHOUSE_CATEGORY_UNITS.get(category, '')

def normalize_seed_inventory_units():
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """UPDATE warehouse_inventory
                   SET unit=%s
                   WHERE item_category='seed'
                     AND (unit IS NULL OR unit <> %s)""",
                (_WAREHOUSE_CATEGORY_UNITS['seed'], _WAREHOUSE_CATEGORY_UNITS['seed'])
            )
        conn.commit()
    finally:
        conn.close()

def _validate_warehouse_item(item_category, item_name, quantity=None):
    category = (item_category or '').strip()
    name = (item_name or '').strip()
    if category not in _WAREHOUSE_CATEGORY_UNITS:
        return False, f"不支持的物料分类: {item_category}", category, name, None
    if not name:
        return False, "物料名称不能为空", category, name, None
    if ':' in name:
        return False, "物料名称不能包含冒号", category, name, None
    normalized_quantity = None
    if quantity is not None:
        try:
            normalized_quantity = float(quantity)
        except (TypeError, ValueError):
            return False, "库存数量必须是数字", category, name, None
        if normalized_quantity < 0:
            return False, "库存数量不能为负数", category, name, None
    return True, "", category, name, normalized_quantity

def get_warehouse_inventory_items(item_category=None):
    category = (item_category or '').strip()
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            if category:
                cur.execute(
                    "SELECT item_key, item_category, item_name, quantity, unit "
                    "FROM warehouse_inventory WHERE item_category=%s ORDER BY item_name",
                    (category,)
                )
            else:
                cur.execute(
                    "SELECT item_key, item_category, item_name, quantity, unit "
                    "FROM warehouse_inventory ORDER BY item_category, item_name"
                )
            rows = cur.fetchall()
            for row in rows:
                row['unit'] = _normalize_warehouse_unit(row.get('item_category'), row.get('unit'))
            return rows
    finally:
        conn.close()

def add_warehouse_inventory_item(item_category, item_name, quantity=0.0, unit=None):
    valid, msg, category, name, normalized_quantity = _validate_warehouse_item(
        item_category, item_name, quantity
    )
    if not valid:
        return False, msg

    item_key = f"{category}:{name}"
    item_unit = _normalize_warehouse_unit(category, unit)
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) AS cnt FROM warehouse_inventory WHERE item_key=%s",
                (item_key,)
            )
            row = cur.fetchone()
            if row and row['cnt'] > 0:
                return False, f"物料 '{name}' 已存在"

            cur.execute(
                """INSERT INTO warehouse_inventory
                   (item_key, item_category, item_name, quantity, unit)
                   VALUES (%s, %s, %s, %s, %s)""",
                (item_key, category, name, normalized_quantity, item_unit)
            )
        conn.commit()
    finally:
        conn.close()
    return True, f"物料 '{name}' 已添加"

def update_warehouse_inventory_item(item_category, item_name, quantity, unit=None):
    valid, msg, category, name, normalized_quantity = _validate_warehouse_item(
        item_category, item_name, quantity
    )
    if not valid:
        return False, msg

    item_key = f"{category}:{name}"
    item_unit = _normalize_warehouse_unit(category, unit)
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE warehouse_inventory SET quantity=%s, unit=%s WHERE item_key=%s",
                (normalized_quantity, item_unit, item_key)
            )

            cur.execute(
                "SELECT COUNT(*) AS cnt FROM warehouse_inventory WHERE item_key=%s",
                (item_key,)
            )
            row = cur.fetchone()
            exists = row and row['cnt'] > 0
        conn.commit()
    finally:
        conn.close()
    if not exists:
        return False, f"未找到物料 '{name}'"
    return True, f"物料 '{name}' 库存已更新"

def update_warehouse_inventory_record(item_category, old_item_name, new_item_name, quantity, unit=None):
    valid, msg, category, old_name, _ = _validate_warehouse_item(item_category, old_item_name)
    if not valid:
        return False, msg

    valid, msg, _, new_name, normalized_quantity = _validate_warehouse_item(
        item_category, new_item_name, quantity
    )
    if not valid:
        return False, msg

    old_key = f"{category}:{old_name}"
    new_key = f"{category}:{new_name}"
    item_unit = _normalize_warehouse_unit(category, unit)

    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            if old_key != new_key:
                cur.execute(
                    "SELECT COUNT(*) AS cnt FROM warehouse_inventory WHERE item_key=%s",
                    (new_key,)
                )
                row = cur.fetchone()
                if row and row['cnt'] > 0:
                    return False, f"物料 '{new_name}' 已存在"

            cur.execute(
                """UPDATE warehouse_inventory
                   SET item_key=%s, item_name=%s, quantity=%s, unit=%s
                   WHERE item_key=%s""",
                (new_key, new_name, normalized_quantity, item_unit, old_key)
            )
            cur.execute(
                "SELECT COUNT(*) AS cnt FROM warehouse_inventory WHERE item_key=%s",
                (new_key,)
            )
            row = cur.fetchone()
            exists = row and row['cnt'] > 0
        conn.commit()
    finally:
        conn.close()

    if not exists:
        return False, f"未找到物料 '{old_name}'"
    return True, f"物料 '{new_name}' 已更新"

def remove_warehouse_inventory_item(item_category, item_name):
    valid, msg, category, name, _ = _validate_warehouse_item(item_category, item_name)
    if not valid:
        return False, msg

    item_key = f"{category}:{name}"
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM warehouse_inventory WHERE item_key=%s", (item_key,))
            affected = cur.rowcount
        conn.commit()
    finally:
        conn.close()
    if affected <= 0:
        return False, f"未找到物料 '{name}'"
    return True, f"物料 '{name}' 已删除"

def get_plot_areas():
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT area FROM plot_config ORDER BY plot_id")
            rows = cur.fetchall()
    finally:
        conn.close()
    return [row['area'] for row in rows]

def set_plot_areas(areas_list):
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM plot_config")
            for idx, area in enumerate(areas_list, start=1):
                cur.execute(
                    "INSERT INTO plot_config (plot_id, area) VALUES (%s,%s)",
                    (idx, area)
                )
        conn.commit()
    finally:
        conn.close()

    sync_environment_options_with_plot_count(verbose=False)

def get_plot_count():
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) AS cnt FROM plot_config")
            row = cur.fetchone()
    finally:
        conn.close()
    return row['cnt'] if row else 0

def get_environment_options(plot_idx, option_type=None):
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            if option_type is not None:
                cur.execute(
                    "SELECT param_value FROM plot_environment_options WHERE plot_id=%s AND param_key=%s",
                    (plot_idx, option_type)
                )
                row = cur.fetchone()
                if row:
                    return json.loads(row['param_value'])
                return []
            else:
                cur.execute(
                    "SELECT param_key, param_value FROM plot_environment_options WHERE plot_id=%s",
                    (plot_idx,)
                )
                rows = cur.fetchall()
    finally:
        conn.close()

    if option_type is not None:
        return []

    result = {}
    has_disease  = [False]
    disease_type = [None]
    for row in rows:
        k = row['param_key']
        v = json.loads(row['param_value'])
        if k == 'has_disease':
            has_disease = v
        elif k == 'disease_type':
            disease_type = v
        else:
            result[k] = v
    result['disease_config'] = {
        'has_disease':  has_disease[0]  if isinstance(has_disease,  list) else has_disease,
        'disease_type': disease_type[0] if isinstance(disease_type, list) else disease_type,
    }
    return result

def set_environment_options(plot_idx, option_type, options_list):
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM plot_config WHERE plot_id=%s", (plot_idx,))
            if not cur.fetchone():
                return False
            cur.execute(
                """INSERT INTO plot_environment_options (plot_id, param_key, param_value)
                   VALUES (%s,%s,%s)
                   ON DUPLICATE KEY UPDATE param_value=VALUES(param_value)""",
                (plot_idx, option_type, _dump_environment_option_value(options_list))
            )
        conn.commit()
    finally:
        conn.close()
    return True

def set_plot_environment_options(plot_idx, environment_dict):
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM plot_config WHERE plot_id=%s", (plot_idx,))
            if not cur.fetchone():
                return False
            for param_key, param_value in environment_dict.items():
                if param_key == 'disease_config':
                    cur.execute(
                        """INSERT INTO plot_environment_options (plot_id, param_key, param_value)
                           VALUES (%s,'has_disease',%s)
                           ON DUPLICATE KEY UPDATE param_value=VALUES(param_value)""",
                        (plot_idx, _dump_environment_option_value([param_value.get('has_disease', False)]))
                    )
                    cur.execute(
                        """INSERT INTO plot_environment_options (plot_id, param_key, param_value)
                           VALUES (%s,'disease_type',%s)
                           ON DUPLICATE KEY UPDATE param_value=VALUES(param_value)""",
                        (plot_idx, _dump_environment_option_value([param_value.get('disease_type', None)]))
                    )
                else:
                    val = param_value if isinstance(param_value, list) else [param_value]
                    cur.execute(
                        """INSERT INTO plot_environment_options (plot_id, param_key, param_value)
                           VALUES (%s,%s,%s)
                           ON DUPLICATE KEY UPDATE param_value=VALUES(param_value)""",
                        (plot_idx, param_key, _dump_environment_option_value(val))
                    )
        conn.commit()
    finally:
        conn.close()
    return True

def get_all_plots_environment_options():
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT DISTINCT plot_id FROM plot_environment_options ORDER BY plot_id")
            plot_ids = [row['plot_id'] for row in cur.fetchall()]
    finally:
        conn.close()
    return {pid: get_environment_options(pid) for pid in plot_ids}

def get_template_environment_config(template_idx=1):
    template_config = get_environment_options(template_idx)
    if not template_config:
        raise ValueError(f"Plot {template_idx} environment config does not exist")
    return copy.deepcopy(template_config)

def add_plot_environment(plot_idx, template_idx=1):
    all_env = get_all_plots_environment_options()
    if plot_idx in all_env:
        return False

    template_config = get_template_environment_config(template_idx)
    set_plot_environment_options(plot_idx, template_config)

    if plot_idx not in get_seeding_status():
        set_seeding_status(plot_idx, get_seeding_status(template_idx))

    if plot_idx not in get_bedding_status():
        set_bedding_status(plot_idx, get_bedding_status(template_idx))

    if plot_idx not in get_harvest_status():
        set_harvest_status(plot_idx, get_harvest_status(template_idx))

    existing_rates = get_plot_fertilizer_rates(plot_idx)
    if not existing_rates:
        template_rates = get_plot_fertilizer_rates(template_idx)
        if template_rates:
            set_plot_fertilizer_rates(plot_idx, copy.deepcopy(template_rates))

    return True

def remove_plot_environment(plot_idx):
    return remove_plot_data(plot_idx)

def validate_plot_sync():
    issues = []
    current_plot_count = get_plot_count()

    env_options = get_all_plots_environment_options()
    if len(env_options) != current_plot_count:
        issues.append(
            f"environment_options plot count({len(env_options)}) != plot_count({current_plot_count})"
        )

    expected_plot_indices = set(range(1, current_plot_count + 1))
    actual_plot_indices = set(env_options.keys())
    if expected_plot_indices != actual_plot_indices:
        missing = expected_plot_indices - actual_plot_indices
        extra = actual_plot_indices - expected_plot_indices
        if missing:
            issues.append(f"environment_options missing plots: {sorted(missing)}")
        if extra:
            issues.append(f"environment_options extra plots: {sorted(extra)}")

    seeding_status = get_seeding_status()
    if len(seeding_status) != current_plot_count:
        issues.append(
            f"seeding status plot count({len(seeding_status)}) != plot_count({current_plot_count})"
        )

    bedding_status = get_bedding_status()
    if len(bedding_status) != current_plot_count:
        issues.append(
            f"bedding status plot count({len(bedding_status)}) != plot_count({current_plot_count})"
        )

    harvest_status = get_harvest_status()
    if len(harvest_status) != current_plot_count:
        issues.append(
            f"harvest status plot count({len(harvest_status)}) != plot_count({current_plot_count})"
        )

    fertilizer_rates = get_plot_fertilizer_rates()
    if len(fertilizer_rates) != current_plot_count:
        issues.append(
            f"fertilizer rate plot count({len(fertilizer_rates)}) != plot_count({current_plot_count})"
        )

    return len(issues) == 0, issues

def sync_environment_options_with_plot_count(template_idx=1, verbose=True, update_config_file=True):
    if verbose:
        print("\n" + "=" * 60)
        print("Start syncing plot environment config (database)")
        print("=" * 60)

    current_plot_count = get_plot_count()
    current_plot_indices = set(get_all_plots_environment_options().keys())
    expected_plot_indices = set(range(1, current_plot_count + 1))

    if verbose:
        print(f"\nCurrent plot_count: {current_plot_count}")
        print(f"Current environment plot count: {len(current_plot_indices)}")
        print(f"Current environment plot IDs: {sorted(current_plot_indices)}")
        print(f"Expected plot IDs: {sorted(expected_plot_indices)}")

    stats = {
        'added': [],
        'removed': [],
        'unchanged': list(expected_plot_indices & current_plot_indices),
    }

    plots_to_add = expected_plot_indices - current_plot_indices
    plots_to_remove = current_plot_indices - expected_plot_indices

    if plots_to_add and verbose:
        print(f"\nPlots to add: {sorted(plots_to_add)}")
    for plot_idx in sorted(plots_to_add):
        if add_plot_environment(plot_idx, template_idx):
            stats['added'].append(plot_idx)

    if plots_to_remove and verbose:
        print(f"\nPlots to remove: {sorted(plots_to_remove)}")
    for plot_idx in sorted(plots_to_remove):
        if remove_plot_environment(plot_idx):
            stats['removed'].append(plot_idx)

    is_synced, issues = validate_plot_sync()
    if verbose:
        if is_synced:
            print("All plot-dependent config is synced.")
        else:
            print("Plot config sync issues:")
            for issue in issues:
                print(f"  - {issue}")

        print("\n" + "=" * 60)
        print("Sync summary:")
        print("=" * 60)
        print(f"Added plots: {sorted(stats['added'])}")
        print(f"Removed plots: {sorted(stats['removed'])}")
        print(f"Unchanged plots: {sorted(stats['unchanged'])}")
        print(f"Final plot count: {current_plot_count}")
        print("=" * 60 + "\n")

    return stats

def print_current_plot_config():
    print("\n" + "=" * 60)
    print("Current plot config summary (database)")
    print("=" * 60)

    current_plot_count = get_plot_count()
    print(f"plot_count: {current_plot_count}")

    env_options = get_all_plots_environment_options()
    print(f"environment_options plots: {sorted(env_options.keys())}")

    seeding_status = get_seeding_status()
    print(f"seeding status plots: {sorted(seeding_status.keys())}")

    bedding_status = get_bedding_status()
    print(f"bedding status plots: {sorted(bedding_status.keys())}")

    harvest_status = get_harvest_status()
    print(f"harvest status plots: {sorted(harvest_status.keys())}")

    fertilizer_rates = get_plot_fertilizer_rates()
    print(f"fertilizer rate plots: {sorted(fertilizer_rates.keys())}")

    is_synced, issues = validate_plot_sync()
    print(f"sync status: {'synced' if is_synced else 'not synced'}")
    if not is_synced:
        for issue in issues:
            print(f"  - {issue}")

    print("=" * 60 + "\n")

def update_plot_environment_option(plot_idx, option_type, new_value):
    if isinstance(new_value, list):
        return set_environment_options(plot_idx, option_type, new_value)
    else:
        return set_environment_options(plot_idx, option_type, [new_value])

def get_consumption_rate(material_type, sub_type=None):
    cat_map = {
        'fertilizer_rates':      'fertilizer_rate',
        'pesticide_rates':       'pesticide_rate',
        'seed_rates':            'seed_rate',
        'plot_fertilizer_rates': 'plot_fertilizer_rate',
        'disease_to_pesticide':  'disease_pesticide',
    }
    db_cat = cat_map.get(material_type)
    if not db_cat:
        return {}

    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT item_name, rate_value, mapped_value, plot_id "
                "FROM material_consumption_rates WHERE rate_category=%s",
                (db_cat,)
            )
            rows = cur.fetchall()
    finally:
        conn.close()

    if db_cat == 'plot_fertilizer_rate':
        result = {}
        for row in rows:
            pid = row['plot_id']
            if pid not in result:
                result[pid] = {}
            result[pid][row['item_name']] = row['rate_value']
        if sub_type is not None:
            return result.get(sub_type, {})
        return result
    elif db_cat == 'disease_pesticide':
        result = {row['item_name']: row['mapped_value'] for row in rows}
    else:
        result = {row['item_name']: row['rate_value'] for row in rows}

    if sub_type is not None:
        return result.get(sub_type, 0)
    return result

def add_machine_to_db(machine_key, machine_data):
    import re
    if not re.match(r'^[a-zA-Z0-9_]+$', machine_key):
        return False, "机具键名只允许字母、数字和下划线"

    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) as cnt FROM machine_capacity_config WHERE machine_key=%s",
                (machine_key,)
            )
            row = cur.fetchone()
            if row and row['cnt'] > 0:
                return False, f"机具键名 '{machine_key}' 已存在"

            work_speed_range = machine_data.get('work_speed_range', [])
            work_speed = work_speed_range[0] if work_speed_range else None

            work_area_range = machine_data.get('work_area_range', [])
            work_area_min = work_area_range[0] if len(work_area_range) > 0 else None
            work_area_max = work_area_range[1] if len(work_area_range) > 1 else None

            cur.execute(
                """INSERT INTO machine_capacity_config
                   (machine_key, capacity, name, machine_id_label, work_type,
                    special_equipment, work_speed, work_area_min, work_area_max,
                    work_fuel, road_fuel, road_speed, refuel_time,
                    safe_oil_threshold, oil_capacity,
                    line_count, line_spacing, furrow_width, plant_spacing,
                    sowing_depth, work_capacity, pesticide_application_rate, flight_altitude)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (
                    machine_key,
                    machine_data.get('capacity', 1),
                    machine_data.get('name', ''),
                    machine_data.get('ID', ''),
                    machine_data.get('work_type', ''),
                    machine_data.get('special_equipment', ''),
                    work_speed,
                    work_area_min,
                    work_area_max,
                    machine_data.get('work_fuel'),
                    machine_data.get('road_fuel'),
                    machine_data.get('road_speed'),
                    machine_data.get('refuel_time'),
                    machine_data.get('safe_oil_threshold', 20.0),
                    machine_data.get('oil_capacity', 100.0),
                    machine_data.get('line_count'),
                    machine_data.get('line_spacing'),
                    machine_data.get('furrow_width'),
                    machine_data.get('plant_spacing'),
                    machine_data.get('Sowing_depth') or machine_data.get('sowing_depth'),
                    machine_data.get('work_capacity'),
                    machine_data.get('pesticide_application_rate'),
                    machine_data.get('flight_altitude'),
                )
            )
        conn.commit()
    except Exception as e:
        return False, str(e)
    finally:
        conn.close()
    return True, f"农机具 '{machine_key}' 已成功添加"

def remove_machine_from_db(machine_key):
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT name FROM machine_capacity_config WHERE machine_key=%s",
                (machine_key,)
            )
            row = cur.fetchone()
            if not row:
                return False, f"未找到机具键名 '{machine_key}'"
            machine_name = row['name']

            cur.execute(
                "DELETE FROM machine_capacity_config WHERE machine_key=%s",
                (machine_key,)
            )

            cur.execute(
                "DELETE FROM machines WHERE machine_type=%s",
                (machine_key,)
            )
        conn.commit()
    except Exception as e:
        return False, str(e)
    finally:
        conn.close()
    return True, f"农机具 '{machine_name}' ({machine_key}) 已从数据库中删除"

def update_all_machine_capacities(capacity_dict):
    updated = []
    failed  = []
    for machine_type, capacity in capacity_dict.items():
        if set_machine_capacity(machine_type, capacity):
            updated.append(f"{machine_type}: {capacity}")
        else:
            failed.append(f"{machine_type}: 未找到该类型机具")
    return updated, failed

def get_seeding_status(plot_idx=None):
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            if plot_idx is None:
                cur.execute(
                    "SELECT plot_id, status FROM plot_operation_status WHERE operation_type='seeding'"
                )
                rows = cur.fetchall()
                return {row['plot_id']: row['status'] for row in rows}
            else:
                cur.execute(
                    "SELECT status FROM plot_operation_status WHERE operation_type='seeding' AND plot_id=%s",
                    (plot_idx,)
                )
                row = cur.fetchone()
                return row['status'] if row else 0
    finally:
        conn.close()

def set_seeding_status(plot_idx, status):
    if status not in [0, 1]:
        return False
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO plot_operation_status (plot_id, operation_type, status)
                   VALUES (%s,'seeding',%s)
                   ON DUPLICATE KEY UPDATE status=VALUES(status)""",
                (plot_idx, status)
            )
        conn.commit()
    finally:
        conn.close()
    return True

def get_bedding_status(plot_idx=None):
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            if plot_idx is None:
                cur.execute(
                    "SELECT plot_id, status FROM plot_operation_status WHERE operation_type='bedding'"
                )
                rows = cur.fetchall()
                return {row['plot_id']: row['status'] for row in rows}
            else:
                cur.execute(
                    "SELECT status FROM plot_operation_status WHERE operation_type='bedding' AND plot_id=%s",
                    (plot_idx,)
                )
                row = cur.fetchone()
                return row['status'] if row else 0
    finally:
        conn.close()

def set_bedding_status(plot_idx, status):
    if status not in [0, 1]:
        return False
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO plot_operation_status (plot_id, operation_type, status)
                   VALUES (%s,'bedding',%s)
                   ON DUPLICATE KEY UPDATE status=VALUES(status)""",
                (plot_idx, status)
            )
        conn.commit()
    finally:
        conn.close()
    return True

def get_rotary_tillage_bedding_status(plot_idx=None):
    return get_bedding_status(plot_idx)

def set_rotary_tillage_bedding_status(plot_idx, status):
    return set_bedding_status(plot_idx, status)

def set_all_plots_rotary_tillage_bedding_status(status):
    if status not in [0, 1]:
        return False
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE plot_operation_status SET status=%s WHERE operation_type='bedding'",
                (status,)
            )
        conn.commit()
    finally:
        conn.close()
    return True

def update_plot_bedding_status(status_dict):
    updated = []
    failed  = []
    for plot_idx, status in status_dict.items():
        if set_rotary_tillage_bedding_status(plot_idx, status):
            updated.append(f"地块{plot_idx}: {status}")
        else:
            failed.append(f"地块{plot_idx}: 无效的地块编号或状态值")
    return updated, failed

def set_all_plots_seeding_status(status):
    if status not in [0, 1]:
        return False
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE plot_operation_status SET status=%s WHERE operation_type='seeding'",
                (status,)
            )
        conn.commit()
    finally:
        conn.close()
    return True

def update_plot_seeding_status(status_dict):
    updated = []
    failed  = []
    for plot_idx, status in status_dict.items():
        if set_seeding_status(plot_idx, status):
            updated.append(f"地块{plot_idx}: {'已播种' if status == 1 else '未播种'}")
        else:
            failed.append(f"地块{plot_idx}: 无效的地块编号或状态值")
    return updated, failed

def get_harvest_status(plot_idx=None):
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            if plot_idx is None:
                cur.execute(
                    "SELECT plot_id, status FROM plot_operation_status WHERE operation_type='harvest'"
                )
                rows = cur.fetchall()
                return {row['plot_id']: row['status'] for row in rows}
            else:
                cur.execute(
                    "SELECT status FROM plot_operation_status WHERE operation_type='harvest' AND plot_id=%s",
                    (plot_idx,)
                )
                row = cur.fetchone()
                return row['status'] if row else 0
    finally:
        conn.close()

def set_harvest_status(plot_idx, status):
    if status not in [0, 1]:
        return False
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO plot_operation_status (plot_id, operation_type, status)
                   VALUES (%s,'harvest',%s)
                   ON DUPLICATE KEY UPDATE status=VALUES(status)""",
                (plot_idx, status)
            )
        conn.commit()
    finally:
        conn.close()
    return True

def set_all_plots_harvest_status(status):
    if status not in [0, 1]:
        return False
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE plot_operation_status SET status=%s WHERE operation_type='harvest'",
                (status,)
            )
        conn.commit()
    finally:
        conn.close()
    return True

def update_plot_harvest_status(status_dict):
    updated = []
    failed  = []
    for plot_idx, status in status_dict.items():
        if set_harvest_status(plot_idx, status):
            updated.append(f"地块{plot_idx}: {'已采收' if status == 1 else '未采收'}")
        else:
            failed.append(f"地块{plot_idx}: 无效的地块编号或状态值")
    return updated, failed

def update_all_fertilizer_stocks(fertilizer_dict):
    updated = []
    failed  = []
    for fertilizer_type, amount in fertilizer_dict.items():
        if set_fertilizer_stock(fertilizer_type, amount):
            updated.append(f"{fertilizer_type}: {amount}吨")
        else:
            failed.append(f"{fertilizer_type}: 未找到该类型肥料")
    return updated, failed

def get_pesticide_for_disease(disease_name):
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT mapped_value FROM material_consumption_rates "
                "WHERE rate_category='disease_pesticide' AND item_name=%s",
                (disease_name,)
            )
            row = cur.fetchone()
    finally:
        conn.close()
    return row['mapped_value'] if row and row['mapped_value'] else '农药1'

def set_disease_pesticide(disease_name, pesticide_name):
    disease = (disease_name or '').strip()
    pesticide = (pesticide_name or '').strip()
    if not disease or not pesticide:
        return False

    rate_key = f"disease_pest:{disease}"
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO material_consumption_rates
                       (rate_key, rate_category, item_name, mapped_value)
                   VALUES (%s,'disease_pesticide',%s,%s)
                   ON DUPLICATE KEY UPDATE mapped_value=VALUES(mapped_value)""",
                (rate_key, disease, pesticide)
            )
        conn.commit()
    except Exception:
        return False
    finally:
        conn.close()
    return True

def get_pesticide_rate(pesticide_type):
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT rate_value FROM material_consumption_rates "
                "WHERE rate_category='pesticide_rate' AND item_name=%s",
                (pesticide_type,)
            )
            row = cur.fetchone()
    finally:
        conn.close()
    return row['rate_value'] if row else 2.0

def set_pesticide_rate(pesticide_type, rate):
    name = (pesticide_type or '').strip()
    if not name:
        return False
    rate_key = f"pest_rate:{name}"
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO material_consumption_rates
                       (rate_key, rate_category, item_name, rate_value)
                   VALUES (%s,'pesticide_rate',%s,%s)
                   ON DUPLICATE KEY UPDATE rate_value=VALUES(rate_value)""",
                (rate_key, name, rate)
            )
        conn.commit()
    except Exception:
        return False
    finally:
        conn.close()
    return True

def set_fertilizer_rate(fertilizer_type, rate):
    name = (fertilizer_type or '').strip()
    if not name:
        return False
    rate_key = f"fert_rate:{name}"
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO material_consumption_rates
                       (rate_key, rate_category, item_name, rate_value)
                   VALUES (%s,'fertilizer_rate',%s,%s)
                   ON DUPLICATE KEY UPDATE rate_value=VALUES(rate_value)""",
                (rate_key, name, rate)
            )
        conn.commit()
    except Exception:
        return False
    finally:
        conn.close()
    return True

def set_seed_rate(seed_type, rate):
    name = (seed_type or '').strip()
    if not name:
        return False
    rate_key = f"seed_rate:{name}"
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO material_consumption_rates
                       (rate_key, rate_category, item_name, rate_value)
                   VALUES (%s,'seed_rate',%s,%s)
                   ON DUPLICATE KEY UPDATE rate_value=VALUES(rate_value)""",
                (rate_key, name, rate)
            )
        conn.commit()
    except Exception:
        return False
    finally:
        conn.close()
    return True

def get_all_pesticide_rates():
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT item_name, rate_value FROM material_consumption_rates "
                "WHERE rate_category='pesticide_rate'"
            )
            rows = cur.fetchall()
    finally:
        conn.close()
    return {row['item_name']: row['rate_value'] for row in rows}

def update_all_pesticide_rates(pesticide_rates_dict):
    updated = []
    failed  = []
    for pesticide_type, rate in pesticide_rates_dict.items():
        if set_pesticide_rate(pesticide_type, rate):
            updated.append(f"{pesticide_type}: {rate}瓶/亩")
        else:
            failed.append(f"{pesticide_type}: 未找到该类型农药")
    return updated, failed

def get_plot_fertilizer_rates(plot_id=None, fertilizer_type=None):
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            if plot_id is None:
                cur.execute(
                    "SELECT plot_id, item_name, rate_value FROM material_consumption_rates "
                    "WHERE rate_category='plot_fertilizer_rate'"
                )
                rows = cur.fetchall()
                result = {}
                for row in rows:
                    pid = row['plot_id']
                    if pid not in result:
                        result[pid] = {}
                    result[pid][row['item_name']] = row['rate_value']
                return result
            else:
                if fertilizer_type is None:
                    cur.execute(
                        "SELECT item_name, rate_value FROM material_consumption_rates "
                        "WHERE rate_category='plot_fertilizer_rate' AND plot_id=%s",
                        (plot_id,)
                    )
                    rows = cur.fetchall()
                    if not rows:
                        return None
                    return {row['item_name']: row['rate_value'] for row in rows}
                else:
                    cur.execute(
                        "SELECT rate_value FROM material_consumption_rates "
                        "WHERE rate_category='plot_fertilizer_rate' AND plot_id=%s AND item_name=%s",
                        (plot_id, fertilizer_type)
                    )
                    row = cur.fetchone()
                    return row['rate_value'] if row else 0
    finally:
        conn.close()

def set_plot_fertilizer_rates(plot_id, rates_dict):
    valid_types = {'氮肥', '磷肥', '钾肥'}
    for fert_type in rates_dict.keys():
        if fert_type not in valid_types:
            return False

    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM plot_config WHERE plot_id=%s", (plot_id,))
            if not cur.fetchone():
                return False
            for fert_type, rate in rates_dict.items():
                rate_key = f"plot_fert_rate:{plot_id}:{fert_type}"
                cur.execute(
                    """INSERT INTO material_consumption_rates
                           (rate_key, rate_category, item_name, plot_id, rate_value)
                       VALUES (%s,'plot_fertilizer_rate',%s,%s,%s)
                       ON DUPLICATE KEY UPDATE rate_value=VALUES(rate_value)""",
                    (rate_key, fert_type, plot_id, rate)
                )
        conn.commit()
    finally:
        conn.close()
    return True

def set_plot_fertilizer_rate(plot_id, fertilizer_type, rate):
    if fertilizer_type not in {'氮肥', '磷肥', '钾肥'}:
        return False
    return set_plot_fertilizer_rates(plot_id, {fertilizer_type: rate})

def update_all_plots_fertilizer_rates(rates_dict):
    updated = []
    failed  = []
    for plot_id, plot_rates in rates_dict.items():
        if set_plot_fertilizer_rates(plot_id, plot_rates):
            rates_str = ', '.join([f"{k}:{v}kg/亩" for k, v in plot_rates.items()])
            updated.append(f"地块{plot_id}: {rates_str}")
        else:
            failed.append(f"地块{plot_id}: 无效的地块编号或肥料类型")
    return updated, failed

def remove_plot_data(plot_idx):
    conn = _get_conn()
    removed = False
    try:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM plot_environment_options WHERE plot_id=%s", (plot_idx,)
            )
            if cur.rowcount > 0:
                removed = True
            cur.execute(
                "DELETE FROM plot_operation_status WHERE plot_id=%s", (plot_idx,)
            )
            if cur.rowcount > 0:
                removed = True
            cur.execute(
                "DELETE FROM material_consumption_rates WHERE rate_category='plot_fertilizer_rate' AND plot_id=%s",
                (plot_idx,)
            )
            if cur.rowcount > 0:
                removed = True
            cur.execute(
                "DELETE FROM plot_config WHERE plot_id=%s", (plot_idx,)
            )
            if cur.rowcount > 0:
                removed = True
        conn.commit()
    finally:
        conn.close()
    return removed

def reset_all_configs():
    capacity_resets = {
        'cf_machine': 5, 'cfs_machine': 3, 'cultivator_machine': 5,
        'fertilizer_machine': 5, 'fs_machine': 0, 'harvester_machine': 5,
        'seeder_machine': 5, 'zb_machine': 5, 'wrj_machine': 3,
    }
    for machine_type, cap in capacity_resets.items():
        set_machine_capacity(machine_type, cap)

    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            resets = [
                ('fertilizer', '氮肥', 2000.0), ('fertilizer', '磷肥', 2000.0),
                ('fertilizer', '钾肥', 2500.0),
                ('pesticide', '农药1', 2500.0), ('pesticide', '农药2', 20.0),
                ('pesticide', '农药3', 20.0),
            ]
            for cat, name, qty in resets:
                cur.execute(
                    "UPDATE warehouse_inventory SET quantity=%s "
                    "WHERE item_category=%s AND item_name=%s",
                    (qty, cat, name)
                )
            cur.execute(
                "UPDATE warehouse_inventory SET quantity=1500 WHERE item_category='seed'"
            )
        conn.commit()
    finally:
        conn.close()

    set_plot_areas([20.5, 27.2, 28.0, 15.5, 19.1])

def get_harvest_threshold_days(crop_type=None):
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            if crop_type is None:
                cur.execute("SELECT crop_type, threshold_days FROM harvest_threshold_days")
                rows = cur.fetchall()
                return {row['crop_type']: row['threshold_days'] for row in rows}
            else:
                cur.execute(
                    "SELECT threshold_days FROM harvest_threshold_days WHERE crop_type=%s",
                    (crop_type,)
                )
                row = cur.fetchone()
                if row:
                    return row['threshold_days']

                cur.execute(
                    "SELECT threshold_days FROM harvest_threshold_days WHERE crop_type='默认'"
                )
                default_row = cur.fetchone()
                return default_row['threshold_days'] if default_row else 80
    finally:
        conn.close()

def set_harvest_threshold_days(crop_type, days):
    if not isinstance(days, int) or days <= 0:
        return False
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO harvest_threshold_days (crop_type, threshold_days)
                   VALUES (%s,%s)
                   ON DUPLICATE KEY UPDATE threshold_days=VALUES(threshold_days)""",
                (crop_type, days)
            )
        conn.commit()
    finally:
        conn.close()
    return True

def get_environment_thresholds():
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT param_key, min_value, max_value FROM environment_thresholds ORDER BY sort_order"
            )
            rows = cur.fetchall()
    finally:
        conn.close()
    return {row['param_key']: [row['min_value'], row['max_value']] for row in rows}

def get_environment_threshold(param_key):
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT min_value, max_value FROM environment_thresholds WHERE param_key=%s",
                (param_key,)
            )
            row = cur.fetchone()
    finally:
        conn.close()
    return [row['min_value'], row['max_value']] if row else None

def set_environment_threshold(param_key, min_value, max_value, sort_order=None):
    key = (param_key or '').strip()
    if not key:
        return False
    try:
        min_v = float(min_value)
        max_v = float(max_value)
    except (TypeError, ValueError):
        return False
    if min_v > max_v:
        return False

    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            if sort_order is None:
                cur.execute(
                    "SELECT sort_order FROM environment_thresholds WHERE param_key=%s",
                    (key,)
                )
                row = cur.fetchone()
                if row:
                    order_value = row['sort_order']
                else:
                    cur.execute("SELECT COALESCE(MAX(sort_order), -1) AS max_order FROM environment_thresholds")
                    max_row = cur.fetchone()
                    order_value = (max_row['max_order'] if max_row else -1) + 1
            else:
                order_value = sort_order

            cur.execute(
                """INSERT INTO environment_thresholds (param_key, min_value, max_value, sort_order)
                   VALUES (%s,%s,%s,%s)
                   ON DUPLICATE KEY UPDATE
                       min_value=VALUES(min_value),
                       max_value=VALUES(max_value)""",
                (key, min_v, max_v, order_value)
            )
        conn.commit()
    except Exception:
        return False
    finally:
        conn.close()
    return True

def update_all_environment_thresholds(thresholds_dict):
    updated = []
    failed  = []
    for param_key, value in thresholds_dict.items():
        if isinstance(value, (list, tuple)) and len(value) >= 2:
            if set_environment_threshold(param_key, value[0], value[1]):
                updated.append(f"{param_key}: [{value[0]}, {value[1]}]")
            else:
                failed.append(f"{param_key}: 无效的阈值")
        else:
            failed.append(f"{param_key}: 阈值格式错误（应为 [min, max]）")
    return updated, failed
