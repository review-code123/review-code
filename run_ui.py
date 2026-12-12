import os
import sys


project_root = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, project_root)


def bootstrap_database_schema():
    from cloud_server.init_database import ensure_database_initialized

    if not ensure_database_initialized():
        print("[WARNING] 数据库表结构初始化失败，将继续尝试启动 UI。")

if __name__ == "__main__":
    print("=" * 60)
    print("智能农业任务规划系统")
    print("=" * 60)
    print("正在启动...")
    print()

    try:
        bootstrap_database_schema()
        from ui.main_window import main

        main()
    except Exception as e:
        print(f"启动失败: {e}")
        import traceback


        traceback.print_exc()
        input("按回车键退出...")
