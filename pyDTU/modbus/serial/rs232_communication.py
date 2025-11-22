"""
RS232总线通信模块：适配智能水表数据采集，支持Modbus RTU协议
依赖：pyserial>=3.5（见requirements.txt）
"""
import serial
import time
from typing import Optional, Dict, List
from modbus.modbus_rtu import ModbusRTU, FunctionCode
from modbus.cache.device_conn_cache import DeviceConnCache


class RS232SerialClient:
    def __init__(self, device_code: str):
        """
        初始化RS232串口客户端（从缓存自动获取设备通信参数）
        :param device_code: 设备编号（如W001、P001）
        """
        self.device_code = device_code
        self.modbus = ModbusRTU()
        self.serial: Optional[serial.Serial] = None
        # 从缓存获取设备RS232配置（波特率、数据位等）
        self.conn_config = self._get_conn_config_from_cache()
        if not self.conn_config:
            raise ValueError(f"设备{device_code}未配置RS232参数，无法初始化串口")

    def _get_conn_config_from_cache(self) -> Optional[Dict]:
        """从Redis缓存获取设备RS232通信配置（复用DeviceConnCache）"""
        conn_cache = DeviceConnCache.get_device_conn_from_cache(self.device_code)
        # 筛选RS232核心参数（兼容Modbus RTU配置）
        if conn_cache and conn_cache.get("protocol_type") in ["MODBUS", "RS232"]:
            return {
                "port": conn_cache.get("port"),
                "baud_rate": conn_cache.get("baud_rate", 9600),
                "data_bits": conn_cache.get("data_bits", 8),
                "stop_bits": conn_cache.get("stop_bits", 1),
                "parity": conn_cache.get("parity", "N"),
                "timeout": 1.0  # 通信超时时间（秒）
            }
        return None

    def _convert_serial_params(self) -> Dict:
        """转换缓存参数为pyserial兼容格式"""
        parity_map = {
            "N": serial.PARITY_NONE,
            "E": serial.PARITY_EVEN,
            "O": serial.PARITY_ODD
        }
        stop_bits_map = {
            1: serial.STOPBITS_ONE,
            2: serial.STOPBITS_TWO,
            1.5: serial.STOPBITS_ONE_POINT_FIVE
        }
        data_bits_map = {
            7: serial.SEVENBITS,
            8: serial.EIGHTBITS
        }

        return {
            "port": self.conn_config["port"],
            "baudrate": self.conn_config["baud_rate"],
            "bytesize": data_bits_map.get(self.conn_config["data_bits"], serial.EIGHTBITS),
            "parity": parity_map.get(self.conn_config["parity"], serial.PARITY_NONE),
            "stopbits": stop_bits_map.get(self.conn_config["stop_bits"], serial.STOPBITS_ONE),
            "timeout": self.conn_config["timeout"]
        }

    def connect(self) -> bool:
        """建立RS232串口连接"""
        try:
            serial_params = self._convert_serial_params()
            self.serial = serial.Serial(**serial_params)
            if self.serial.is_open:
                print(f"✅ 设备{self.device_code} RS232连接成功：{serial_params['port']}@{serial_params['baudrate']}bps")
                return True
            return False
        except serial.SerialException as e:
            print(f"❌ 设备{self.device_code} RS232连接失败：{str(e)}")
            print(f"建议检查：1. 串口号是否正确；2. 设备是否占用；3. 通信参数是否匹配")
            return False

    def disconnect(self) -> None:
        """关闭RS232串口连接"""
        if self.serial and self.serial.is_open:
            self.serial.close()
            print(f"✅ 设备{self.device_code} RS232连接已关闭")

    def send_modbus_request(self, function_code: FunctionCode, start_addr: int, count: int = 1, values: List[int] = None) -> Optional[Dict]:
        """
        发送Modbus RTU请求并接收响应（适配水表数据采集）
        :param function_code: Modbus功能码（如读取保持寄存器、写线圈）
        :param start_addr: 起始地址（水表寄存器地址）
        :param count: 寄存器/线圈数量（默认1）
        :param values: 写入值列表（仅写操作需传）
        :return: 解码后的响应数据（失败返回None）
        """
        if not (self.serial and self.serial.is_open):
            print(f"❌ 设备{self.device_code} RS232未连接，无法发送请求")
            return None

        # 1. 编码Modbus请求帧（从设备地址默认1，可根据水表配置调整）
        slave_id = 1
        try:
            if function_code == FunctionCode.READ_HOLDING_REGISTERS:
                request_frame = self.modbus.encode_read_holding_registers(slave_id, start_addr, count)
            elif function_code == FunctionCode.READ_INPUT_REGISTERS:
                request_frame = self.modbus.encode_read_input_registers(slave_id, start_addr, count)
            elif function_code == FunctionCode.WRITE_SINGLE_REGISTER:
                if not values or len(values) != 1:
                    raise ValueError("写单个寄存器需传入1个值")
                request_frame = self.modbus.encode_write_single_register(slave_id, start_addr, values[0])
            elif function_code == FunctionCode.WRITE_SINGLE_COIL:
                if not values or len(values) != 1:
                    raise ValueError("写单个线圈需传入1个布尔值")
                request_frame = self.modbus.encode_write_single_coil(slave_id, start_addr, values[0])
            else:
                raise ValueError(f"不支持的功能码：{function_code}")
        except Exception as e:
            print(f"❌ 设备{self.device_code} Modbus请求编码失败：{str(e)}")
            return None

        # 2. 发送请求（清除缓冲区残留数据）
        self.serial.flushInput()
        self.serial.flushOutput()
        self.serial.write(request_frame)
        print(f"📤 设备{self.device_code} 发送RS232请求：{self.modbus.format_frame(request_frame)}")
        time.sleep(0.1)  # 等待设备响应（根据水表响应速度调整）

        # 3. 接收响应
        if self.serial.in_waiting == 0:
            print(f"❌ 设备{self.device_code} RS232接收超时（无数据）")
            return None

        response_frame = self.serial.read(self.serial.in_waiting)
        print(f"📥 设备{self.device_code} 接收RS232响应：{self.modbus.format_frame(response_frame)}")

        # 4. 解码响应（含CRC校验）
        try:
            return self.modbus.decode_response(response_frame)
        except Exception as e:
            print(f"❌ 设备{self.device_code} Modbus响应解码失败：{str(e)}")
            return None

    def batch_read_water_meter_data(self, register_addrs: List[int]) -> Dict:
        """
        批量读取水表核心数据（用水量、水压等）
        :param register_addrs: 寄存器地址列表（如[0:当前读数, 1:累计用量]）
        :return: 键值对格式数据（地址:值）
        """
        meter_data = {}
        for addr in register_addrs:
            response = self.send_modbus_request(
                function_code=FunctionCode.READ_HOLDING_REGISTERS,
                start_addr=addr,
                count=1
            )
            if response and not response.get("is_exception"):
                meter_data[addr] = response["registers"][0]
                time.sleep(0.05)  # 避免请求过于密集
            else:
                meter_data[addr] = None
                print(f"⚠️  设备{self.device_code} 读取寄存器{addr}失败")
        return meter_data


# 测试代码（直接运行模块时执行）
if __name__ == "__main__":
    # 1. 初始化RS232客户端（示例设备：W001）
    rs232_client = RS232SerialClient(device_code="W001")

    try:
        # 2. 建立连接
        if rs232_client.connect():
            # 3. 批量读取水表数据（寄存器0：当前读数，1：累计用量，2：水压）
            water_meter_data = rs232_client.batch_read_water_meter_data(register_addrs=[0, 1, 2])
            print(f"\n📊 设备{rs232_client.device_code} 水表数据：")
            print(f"当前读数：{water_meter_data.get(0)} m³")
            print(f"累计用量：{water_meter_data.get(1)} m³")
            print(f"当前水压：{water_meter_data.get(2) / 100:.2f} MPa")  # 假设水压单位为0.01MPa

            # 4. 写操作示例：设置水表采样间隔（寄存器10，值30秒）
            write_response = rs232_client.send_modbus_request(
                function_code=FunctionCode.WRITE_SINGLE_REGISTER,
                start_addr=10,
                values=[30]
            )
            if write_response and not write_response.get("is_exception"):
                print(f"\n✅ 设备{rs232_client.device_code} 采样间隔设置成功：30秒")
    finally:
        # 5. 关闭连接（无论成功与否确保资源释放）
        rs232_client.disconnect()