"""
完整链路测试：电脑端 BLE 连接 szVoxTap 手机 → 订阅音频流 → 统计包。
用于验证：BLE GATT 能连、Notify 能收到、MTU 协商 OK。
"""
from __future__ import annotations

import asyncio
import logging
import time

from ble_client import BleClient, SERVICE_UUID, RX_UUID

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s.%(msecs)03d [%(levelname)s] %(message)s",
)
LOG = logging.getLogger("test")

pcap_path = "audio_packets.bin"

stats = {"packets": 0, "bytes": 0, "last_t": 0.0, "seq": {}}


def on_packet(pkt: bytes):
    stats["packets"] += 1
    stats["bytes"] += len(pkt)
    now = time.time()
    stats["last_t"] = now
    with open(pcap_path, "ab") as f:
        f.write(pkt)
    # 打印前 30 字节（包头），看手机发来的格式
    if stats["packets"] <= 5 or stats["packets"] % 100 == 0:
        LOG.info(
            "包 #%d  len=%d  head=0x%s",
            stats["packets"],
            len(pkt),
            pkt[:30].hex(),
        )


def on_state(state: str, info=None):
    if info:
        LOG.info("状态: %s  info=%s", state, info)
    else:
        LOG.info("状态: %s", state)


async def main():
    client = BleClient(on_packet=on_packet, on_connection_state=on_state)

    try:
        LOG.info("=== 扫描 szVoxTap BLE ===")
        matches = await client.scan(timeout=8.0)
        if not matches:
            LOG.error("没扫到 szVoxTap 手机")
            return

        dev = matches[0]
        LOG.info("选中: %s (%s)", dev.name, dev.address)

        LOG.info("=== 连接 ===")
        info = await client.connect(device=dev)
        LOG.info("已连接 mtu=%d", info.mtu)

        # 打印 GATT 服务/特征（确认 UUID 匹配）
        svc = client._client.services.get_service(SERVICE_UUID.lower())
        if svc:
            LOG.info("GATT 特征:")
            for ch in svc.characteristics:
                LOG.info("  %s  props=%s", ch.uuid, ch.properties)

        LOG.info("=== 等手机按 PTT 说话…（Ctrl+C 停止）===")
        LOG.info("（手机端点'按住说话'，音频就会通过 BLE 发过来）")
        start_t = time.time()
        last_log = 0.0
        while True:
            await asyncio.sleep(0.2)
            now = time.time()
            if stats["packets"] > 0 and now - last_log > 2.0:
                dt = now - start_t
                rate = stats["bytes"] / dt if dt > 0 else 0
                LOG.info(
                    "⟳ 已收 %d 包 / %d 字节 / %.1f KB/s  (运行 %.1fs)",
                    stats["packets"],
                    stats["bytes"],
                    rate / 1024,
                    dt,
                )
                last_log = now
            # 连接断开就退出
            if not client.connected:
                LOG.warning("连接已断开")
                break

    except KeyboardInterrupt:
        LOG.info("用户中断")
    except Exception as exc:
        LOG.exception("异常: %s", exc)
    finally:
        await client.disconnect()
        LOG.info("=== 汇总 ===")
        LOG.info("总包: %d  总字节: %d  保存到: %s", stats["packets"], stats["bytes"], pcap_path)


if __name__ == "__main__":
    asyncio.run(main())
