"""
缓存同步脚本：定时同步数据库数据到缓存，保障数据一致性
"""
import time
import signal
import threading
from datetime import datetime, timedelta
from apscheduler.schedulers.background import BackgroundScheduler
from modbus.cache.device_info_cache import DeviceInfoCache
from modbus.cache.device_conn_cache import DeviceConnCache
from modbus.cache.raw_data_cache import RawDataCache
from modbus.utils.db_utils import db_utils

class CacheSyncService:
    # 线程事件：用于主线程和调度器线程通信
    shutdown_event = threading.Event()

    @staticmethod
    def signal_handler(signum, frame):
        """信号处理器：捕获Ctrl+C并设置退出事件"""
        print("\n接收到中断信号（Ctrl+C），正在停止缓存同步服务...")
        CacheSyncService.shutdown_event.set()

    @staticmethod
    def sync_incremental_data():
        """增量同步最近5分钟内更新的数据"""
        print(f"开始增量同步缓存：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        sync_time = (datetime.now() - timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M:%S")

        # 1. 增量同步设备信息
        device_sql = """SELECT device_code FROM device_info WHERE updated_at >= %s"""
        devices = db_utils.query(device_sql, (sync_time,))
        for device in devices:
            DeviceInfoCache.sync_device_info_to_cache(device["device_code"])

        # 2. 增量同步设备连接配置
        conn_sql = """SELECT device_code FROM device_connection WHERE updated_at >= %s"""
        conn_devices = db_utils.query(conn_sql, (sync_time,))
        for device in conn_devices:
            DeviceConnCache.sync_device_conn_to_cache(device["device_code"])

        # 3. 增量同步原始数据
        raw_sql = """SELECT DISTINCT device_code FROM raw_data WHERE collect_time >= %s"""
        raw_devices = db_utils.query(raw_sql, (sync_time,))
        for device in raw_devices:
            RawDataCache.sync_raw_data_to_cache(
                device_code=device["device_code"],
                start_time=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                end_time=sync_time
            )

        print(f"增量同步缓存完成：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")

    @staticmethod
    def clean_expired_data():
        """清理过期缓存数据（每天凌晨2点执行）"""
        print(f"开始清理过期缓存：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")

        # 1. 获取所有设备编号
        device_sql = """SELECT DISTINCT device_code FROM device_info"""
        devices = db_utils.query(device_sql)

        # 2. 清理每台设备的过期原始数据
        for device in devices:
            RawDataCache.clean_expired_raw_data(device["device_code"], keep_hours=24)

        print(f"过期缓存清理完成：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")

    @staticmethod
    def start_scheduled_sync():
        """启动定时同步任务（支持Ctrl+C中断）"""
        # 注册信号处理器（仅主线程可执行）
        signal.signal(signal.SIGINT, CacheSyncService.signal_handler)
        signal.signal(signal.SIGTERM, CacheSyncService.signal_handler)

        # 初始化后台调度器
        scheduler = BackgroundScheduler()

        # 添加「增量同步」任务：每5分钟执行一次
        scheduler.add_job(
            func=CacheSyncService.sync_incremental_data,
            trigger="interval",
            minutes=5,
            id="incremental_sync",
            replace_existing=True
        )

        # 添加「过期清理」任务：每天凌晨2点执行
        scheduler.add_job(
            func=CacheSyncService.clean_expired_data,
            trigger="cron",
            hour=2,
            minute=0,
            id="expired_clean",
            replace_existing=True
        )

        print("缓存定时同步服务已启动，按Ctrl+C停止")
        scheduler.start()

        # 主线程阻塞：循环检查退出事件
        while not CacheSyncService.shutdown_event.is_set():
            time.sleep(1)

        # 停止调度器并清理资源
        scheduler.shutdown(wait=True)
        print("缓存定时同步服务已安全停止")

# 单独运行时启动同步服务
if __name__ == "__main__":
    CacheSyncService.start_scheduled_sync()