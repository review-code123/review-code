import sys
import os


project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, project_root)

from farm_inputs import farm_resources_config
from cloud_server.data_bridge import get_db_bridge


def generate_machines_from_config(configs=None):
    machines = []
    if configs is None:
        configs = farm_resources_config.MACHINE_CAPACITY_CONFIG

    for machine_type, config in configs.items():
        capacity = config.get('capacity', 0)

        if capacity == 0:
            print(f"  跳过 {config['name']} (数量为0)")
            continue

        for i in range(1, capacity + 1):
            machine_data = {
                'machine_id': f"{machine_type}{i}",
                'machine_type': machine_type,
                'machine_name': f"{config['name']}{i}",
                'machine_model': f"{config['ID']}",
                'work_speed': config['work_speed_range'][0],
                'work_fuel': config['work_fuel'],
                'road_fuel': config['road_fuel'],
                'road_speed': config.get('road_speed'),
                'safe_oil_threshold': config['safe_oil_threshold'],
                'oil_capacity': config['oil_capacity']
            }

            if 'line_count' in config:
                machine_data['line_count'] = config['line_count']
            if 'line_spacing' in config:
                machine_data['line_spacing'] = config['line_spacing']
            if 'furrow_width' in config:
                machine_data['furrow_width'] = config['furrow_width']
            if 'plant_spacing' in config:
                machine_data['plant_spacing'] = config['plant_spacing']

            if 'Sowing_depth' in config:
                machine_data['sowing_depth'] = config['Sowing_depth']
            if 'work_capacity' in config:
                machine_data['work_capacity'] = config['work_capacity']
            if 'pesticide_application_rate' in config:
                machine_data['pesticide_application_rate'] = config['pesticide_application_rate']
            if 'flight_altitude' in config:
                machine_data['flight_altitude'] = config['flight_altitude']

            machines.append(machine_data)

    return machines

def sync_machines_to_database():
    print("=" * 70)
    print(" " * 20 + "农机配置同步脚本")
    print("=" * 70)

    print("\n[步骤 1/5] 从农机配置表生成农机列表...")
    configs = dict(farm_resources_config.MACHINE_CAPACITY_CONFIG.items())
    if not configs:
        print("未读取到农机配置，已停止同步并保留现有记录。")
        return False
    machines = generate_machines_from_config(configs)
    print(f"\n  ✓ 成功生成 {len(machines)} 台农机")

    type_count = {}
    for m in machines:
        type_count[m['machine_name']] = type_count.get(m['machine_name'], 0) + 1

    print("\n  农机类型统计:")
    for name, count in sorted(type_count.items()):
        print(f"    • {name}: {count}台")

    print("\n[步骤 2/5] 连接数据库...")
    try:
        db = get_db_bridge()
        print("  ✓ 数据库连接成功")
    except Exception as e:
        print(f"  ✗ 数据库连接失败: {e}")
        return False

    print("\n[步骤 3/5] 检查现有农机记录...")
    existing_ids = set()
    try:
        with db.get_connection() as conn:
            with conn.cursor() as cursor:
                cursor.execute("SELECT machine_id FROM machines")
                existing_ids = {row['machine_id'] for row in cursor.fetchall()}
        print(f"  ✓ 数据库中现有 {len(existing_ids)} 台农机")
    except Exception as e:
        print(f"  ✗ 查询失败: {e}")
        return False

    print("\n[步骤 4/5] 同步农机数据...")
    print("-" * 70)
    success_count = 0
    failed_count = 0
    new_ids = set()

    for idx, machine in enumerate(machines, 1):
        try:
            if not db.register_machine(machine):
                raise RuntimeError("农机记录写入失败")
            new_ids.add(machine['machine_id'])
            status = "✓"
            success_count += 1
        except Exception as e:
            status = "✗"
            failed_count += 1
            print(f"  [{idx:2d}/{len(machines)}] {status} {machine['machine_id']:25s} {machine['machine_name']:15s} - 错误: {e}")
            continue

        print(f"  [{idx:2d}/{len(machines)}] {status} {machine['machine_id']:25s} {machine['machine_name']}")

    print("-" * 70)
    if failed_count:
        print(f"有 {failed_count} 台农机写入失败，保留现有农机记录。")
        return False
    print("\n[步骤 5/5] 清理多余的农机记录...")
    to_delete = existing_ids - new_ids

    if to_delete:
        print(f"  发现 {len(to_delete)} 台多余的农机，正在删除...")
        deleted_count = 0
        for machine_id in sorted(to_delete):
            try:
                with db.get_connection() as conn:
                    with conn.cursor() as cursor:
                        cursor.execute("DELETE FROM machines WHERE machine_id = %s", (machine_id,))
                        deleted_count += 1
                        print(f"    ✓ 已删除: {machine_id}")
            except Exception as e:
                failed_count += 1
                print(f"    ✗ 删除失败: {machine_id} - {e}")
        print(f"\n  ✓ 成功删除 {deleted_count} 台多余的农机")
    else:
        print("  ✓ 无需删除，数据库记录与农机配置一致")

    print("\n" + "=" * 70)
    if failed_count == 0:
        print(f"  🎉 同步完成！")
        print(f"    • 成功同步: {success_count} 台")
        if to_delete:
            print(f"    • 已删除多余: {len(to_delete)} 台")
        print(f"    • 数据库总计: {len(new_ids)} 台")
    else:
        print(f"  ⚠ 同步完成（部分失败）")
        print(f"    成功: {success_count} 台")
        print(f"    失败: {failed_count} 台")
    print("=" * 70)

    return failed_count == 0

if __name__ == "__main__":
    if sys.platform == 'win32':
        import codecs
        try:
            import codecs as _codecs
            if not isinstance(sys.stdout, _codecs.StreamWriter):
                sys.stdout = _codecs.getwriter('utf-8')(sys.stdout.buffer, 'strict')
                sys.stderr = _codecs.getwriter('utf-8')(sys.stderr.buffer, 'strict')
        except AttributeError:
            pass

    try:
        success = sync_machines_to_database()
        sys.exit(0 if success else 1)
    except KeyboardInterrupt:
        print("\n\n用户中断操作")
        sys.exit(1)
    except Exception as e:
        print(f"\n\n发生错误: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
