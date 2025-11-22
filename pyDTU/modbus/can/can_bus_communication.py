"""
CAN总线通信模块：适配智能水表CAN总线数据采集，支持标准帧/扩展帧
"""
import can
import time
from typing import Optional, Dict, List, Tuple
from modbus.cache.device_conn_cache import DeviceConnCache
from modbus.utils.redis_utils import redis_utils


class CANBusClient:
    def __init__(self, device_code: str, can_interface: str = "usbcan"):
        """
        初始化CAN总线客户端（从缓存获取设备CAN配置）
        :param device_code: 设备编号
        :param can_interface: CAN接口类型（usbcan/peakcan/socketcan，默认usbcan）
        """
        self.device_code = device_code
        self.can_interface = can_interface
        self.bus: Optional[can.interface.Bus] = None
        # 从缓存获取CAN配置（波特率、设备ID等）
        self.can_config = self._get_can_config_from_cache()
        if not self.can_config:
            raise ValueError(f"设备{device_code}未配置CAN参数，无法初始化总线")

    def _get_can_config_from_cache(self) -> Optional[Dict]:
        """从Redis缓存获取设备CAN总线配置（复用DeviceConnCache扩展字段）"""
        conn_cache = DeviceConnCache.get_device_conn_from_cache(self.device_code)
        if conn_cache and conn_cache.get("protocol_type") == "CAN":
            return {
                "bitrate": conn_cache.get("can_bitrate", 500000),  # CAN波特率（默认500k）
                "can_id": conn_cache.get("can_id"),  # 水表CAN节点ID
                "is_extended_id": conn_cache.get("is_extended_id", False),  # 是否扩展帧
                "timeout": 0.5  # 接收超时（秒）
            }
        return None

    def _get_can_bus_config(self) -> Dict:
        """根据接口类型生成python-can总线配置"""
        base_config = {
            "bitrate": self.can_config["bitrate"],
            "timeout": self.can_config["timeout"]
        }

        # 适配不同CAN接口（需安装对应驱动）
        if self.can_interface == "usbcan":
            return {**base_config, "interface": "usbcan", "channel": "CAN1"}
        elif self.can_interface == "peakcan":
            return {**base_config, "interface": "peakcan", "channel": 0}
        elif self.can_interface == "socketcan":
            return {**base_config, "interface": "socketcan", "channel": "can0"}
        else:
            raise ValueError(f"不支持的CAN接口类型：{self.can_interface}")

    def connect(self) -> bool:
        """建立CAN总线连接"""
        try:
            can_config = self._get_can_bus_config()
            self.bus = can.interface.Bus(**can_config)
            print(f"✅ 设备{self.device_code} CAN总线连接成功：{self.can_interface}@{can_config['bitrate']}bps")
            return True
        except can.CanError as e:
            print(f"❌ 设备{self.device_code} CAN总线连接失败：{str(e)}")
            print(f"建议检查：1. CAN适配器驱动；2. 总线接线（CAN_H/CAN_L/GND）；3. 波特率匹配")
            return False

    def disconnect(self) -> None:
        """关闭CAN总线连接"""
        if self.bus:
            self.bus.shutdown()
            print(f"✅ 设备{self.device_code} CAN总线连接已关闭")

    def send_can_message(self, data: List[int], can_id: Optional[int] = None, is_extended_id: Optional[bool] = None) -> bool:
        """
        发送CAN消息（适配水表控制指令）
        :param data: 消息数据（字节列表，长度≤8）
        :param can_id: CAN节点ID（默认使用缓存配置）
        :param is_extended_id: 是否扩展帧（默认使用缓存配置）
        :return: 发送是否成功
        """
        if not self.bus:
            print(f"❌ 设备{self.device_code} CAN总线未连接，无法发送消息")
            return False
        if len(data) > 8:
            print(f"❌ CAN消息数据长度超过8字节（当前{len(data)}字节），发送失败")
            return False

        # 优先使用传入参数，无则用缓存配置
        target_can_id = can_id or self.can_config["can_id"]
        target_extended = is_extended_id if is_extended_id is not None else self.can_config["is_extended_id"]

        try:
            # 构造CAN消息帧
            can_msg = can.Message(
                arbitration_id=target_can_id,
                data=bytes(data),
                is_extended_id=target_extended,
                is_remote_frame=False  # 非远程请求帧
            )
            self.bus.send(can_msg)
            print(f"📤 设备{self.device_code} 发送CAN消息：ID=0x{target_can_id:X}，数据={[hex(d) for d in data]}")
            return True
        except can.CanError as e:
            print(f"❌ 设备{self.device_code} CAN消息发送失败：{str(e)}")
            return False

    def receive_can_message(self, filter_can_id: Optional[int] = None) -> Optional[Dict]:
        """
        接收CAN消息（支持按ID过滤，适配水表数据帧）
        :param filter_can_id: 过滤的CAN ID（默认接收所有）
        :return: 消息字典（含ID、数据、时间戳）
        """
        if not self.bus:
            print(f"❌ 设备{self.device_code} CAN总线未连接，无法接收消息")
            return None

        try:
            # 接收CAN消息（超时返回None）
            can_msg = self.bus.recv(timeout=self.can_config["timeout"])
            if not can_msg or can_msg.is_remote_frame:
                return None

            # 按ID过滤（若指定）
            if filter_can_id and can_msg.arbitration_id != filter_can_id:
                return None

            # 格式化消息数据
            return {
                "can_id": can_msg.arbitration_id,
                "is_extended_id": can_msg.is_extended_id,
                "data": list(can_msg.data),
                "timestamp": can_msg.timestamp,
                "receive_time": time.strftime("%Y-%m-%d %H:%M:%S")
            }
        except can.CanError as e:
            print(f"❌ 设备{self.device_code} CAN消息接收失败：{str(e)}")
            return None

    def read_water_meter_can_data(self, read_cmd: List[int]) -> Optional[Dict]:
        """
        读取CAN总线水表数据（请求-响应模式）
        :param read_cmd: 水表读取指令（如[0x01, 0x03, 0x00, 0x00, 0x00, 0x02]）
        :return: 水表响应数据（含原始数据和解析结果）
        """
        # 1. 发送读取指令
        if not self.send_can_message(data=read_cmd):
            return None

        # 2. 接收水表响应（等待1秒，避免漏帧）
        time.sleep(1)
        response = self.receive_can_message(filter_can_id=self.can_config["can_id"])
        if not response:
            print(f"⚠️  设备{self.device_code} 未收到CAN水表响应")
            return None

        # 3. 解析水表数据（示例：假设前4字节为用水量，后2字节为水压）
        response_data = response["data"]
        parsed_data = {}
        if len(response_data) >= 6:
            # 用水量（单位：m³，前4字节大端序）
            parsed_data["water_usage"] = (response_data[0] << 24) | (response_data[1] << 16) | (response_data[2] << 8) | response_data[3]
            parsed_data["water_usage"] /= 1000  # 假设精度为0.001m³
            # 水压（单位：MPa，后2字节大端序）
            parsed_data["water_pressure"] = (response_data[4] << 8) | response_data[5]
            parsed_data["water_pressure"] /= 100  # 假设精度为0.01MPa

        response["parsed_data"] = parsed_data
        # 4. 缓存CAN数据到Redis（供前端/后端查询）
        self._cache_can_data(response)
        return response

    def _cache_can_data(self, can_data: Dict) -> None:
        """将CAN总线数据缓存到Redis（与raw_data_cache格式对齐）"""
        cache_data = {
            "device_code": self.device_code,
            "raw_value": str(can_data["data"]),  # 原始数据字符串化
            "collect_time": can_data["receive_time"],
            "can_id": can_data["can_id"],
            "parsed_water_usage": can_data["parsed_data"].get("water_usage", 0),
            "parsed_water_pressure": can_data["parsed_data"].get("water_pressure", 0)
        }
        # 写入Redis Sorted Set（按采集时间戳排序）
        redis_utils.set_sorted_set_cache(
            cache_type="RAW_DATA",
            unique_id=self.device_code,
            data_list=[cache_data],
            score_key="collect_time"
        )
        print(f"💾 设备{self.device_code} CAN数据已缓存至Redis")


# 测试代码（直接运行模块时执行）
if __name__ == "__main__":
    # 1. 初始化CAN客户端（示例设备：P001，USB-CAN接口）
    can_client = CANBusClient(device_code="P001", can_interface="usbcan")

    try:
        # 2. 建立CAN连接
        if can_client.connect():
            # 3. 发送水表读取指令（示例：读取用水量和水压）
            read_cmd = [0x01, 0x03, 0x00, 0x00, 0x00, 0x02, 0xC4, 0x0B]  # Modbus RTU转CAN指令
            meter_response = can_client.read_water_meter_can_data(read_cmd)

            if meter_response:
                print(f"\n📊 设备{can_client.device_code} CAN水表数据：")
                print(f"原始数据：{meter_response['data']}")
                print(f"解析结果：用水量={meter_response['parsed_data']['water_usage']}m³，水压={meter_response['parsed_data']['water_pressure']}MPa")
    finally:
        # 4. 关闭CAN连接
        can_client.disconnect()