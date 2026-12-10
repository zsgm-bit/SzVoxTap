"""更底层的 BLE 扫描：把所有广播数据（原始 manu data / service UUID）都打出来，
方便定位 szVoxTap 到底是广播了但名字隐藏，还是真没广播。
"""
import asyncio, logging
from bleak import BleakScanner

logging.basicConfig(level=logging.DEBUG, format="%(message)s")

async def main():
    print("=== 带原始服务 UUID / manu data 的 12s 扫描 ===")
    found = {}

    def cb(device, advertisement_data):
        addr = device.address
        if addr not in found:
            found[addr] = {
                "name": device.name or advertisement_data.local_name or "<no>",
                "services": list(advertisement_data.service_uuids),
                "manu": dict(advertisement_data.manufacturer_data),
                "srv_data": dict(advertisement_data.service_data),
            }
            print(f"\n[{device.address}] name={found[addr]['name']!r} rssi={device.rssi}")
            if found[addr]["services"]:
                print(f"  services={found[addr]['services']}")
            if found[addr]["manu"]:
                for k, v in found[addr]["manu"].items():
                    print(f"  manu[{k}]=0x{v.hex()}")
            if found[addr]["srv_data"]:
                for k, v in found[addr]["srv_data"].items():
                    print(f"  srv_data[{k}]=0x{v.hex()}")

    async with BleakScanner(cb):
        await asyncio.sleep(12)

    print(f"\n=== 总计 {len(found)} 台 ===")
    # 专门列出所有带 5f0a0001 服务 UUID 的
    szvox_uuids = {"5f0a0001-1b2c-4d3e-8f90-a1b2c3d4e5f6"}
    for addr, info in found.items():
        if any(u.lower() in szvox_uuids for u in info["services"]):
            print(f"★  szVoxTap BLE 设备: {info['name']!r} @ {addr}")
        elif "SzVox" in (info["name"] or ""):
            print(f"★  名字匹配: {info['name']!r} @ {addr}")

asyncio.run(main())
