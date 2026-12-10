import asyncio, bleak

async def scan():
    print('扫描 BLE 设备 8 秒...')
    devs = await bleak.BleakScanner.discover(timeout=8.0)
    print(f'找到 {len(devs)} 台:')
    for d in devs:
        name = d.name if d.name else '<no name>'
        print(f'  {name:30s} {d.address}')

asyncio.run(scan())
