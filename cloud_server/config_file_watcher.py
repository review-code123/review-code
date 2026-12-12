import time
import logging
import sys
import os
from pathlib import Path
from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler


project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))


logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


class ConfigFileHandler(FileSystemEventHandler):
    def __init__(self):
        super().__init__()
        self.last_sync_time = 0
        self.debounce_seconds = 2
        self.config_filename = 'farm_resources_config.py'

    def on_modified(self, event):
        if event.is_directory:
            return

        if not event.src_path.endswith(self.config_filename):
            return

        current_time = time.time()

        if current_time - self.last_sync_time < self.debounce_seconds:
            return

        self.last_sync_time = current_time
        logger.info("=" * 70)
        logger.info(f"检测到配置文件变化: {event.src_path}")
        logger.info("=" * 70)

        try:
            logger.info("等待文件写入完成...")
            time.sleep(0.5)

            from cloud_server.sync_machines_to_db import sync_machines_to_database

            logger.info("开始同步配置到数据库...")
            success = sync_machines_to_database()

            if success:
                logger.info("✓ 配置同步成功")
            else:
                logger.error("✗ 配置同步失败")

        except Exception as e:
            logger.error(f"同步过程出错: {e}", exc_info=True)

        logger.info("=" * 70)

def start_config_watcher(background=False):
    watch_path = project_root / "farm_inputs"

    logger.info("=" * 70)
    logger.info("配置文件监控服务")
    logger.info("=" * 70)
    logger.info(f"监控路径: {watch_path}")
    logger.info(f"监控文件: farm_inputs/farm_resources_config.py")
    logger.info(f"防抖动时间: 2秒")
    logger.info("=" * 70)

    event_handler = ConfigFileHandler()
    observer = Observer()
    observer.schedule(event_handler, str(watch_path), recursive=False)
    observer.start()

    logger.info("✓ 配置文件监控已启动")

    if background:
        return observer
    else:
        logger.info("按 Ctrl+C 停止监控")
        logger.info("-" * 70)

        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            observer.stop()
            logger.info("\n配置文件监控已停止")

        observer.join()
        return None

if __name__ == "__main__":
    if sys.platform == 'win32':
        import codecs as _codecs
        try:
            if not isinstance(sys.stdout, _codecs.StreamWriter):
                sys.stdout = _codecs.getwriter('utf-8')(sys.stdout.buffer, 'strict')
                sys.stderr = _codecs.getwriter('utf-8')(sys.stderr.buffer, 'strict')
        except AttributeError:
            pass

    start_config_watcher(background=False)
