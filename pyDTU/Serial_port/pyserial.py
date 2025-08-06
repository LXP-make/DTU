import serial
import time

def test_serial_communication():
    try:
        # 打开串行端口
        ser = serial.Serial('/dev/ttyUSB0', 9600)  # 替换为你的串行端口名称和波特率
        print("串口已打开")

        # 发送数据
        ser.write(b'Hello, CAN bus!\n')
        print("数据已发送")

        # 等待一段时间，以便观察数据传输效果
        time.sleep(1)

    except serial.SerialException as e:
        print(f"串口通信错误: {e}")
    finally:
        # 确保关闭串行端口
        if 'ser' in locals() and ser.is_open:
            ser.close()
            print("串口已关闭")

# 执行测试
if __name__ == "__main__":
    test_serial_communication()
