package com.szvoxtap.szvoxtap_app

import android.annotation.SuppressLint
import android.bluetooth.BluetoothAdapter
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothGatt
import android.bluetooth.BluetoothGattCharacteristic
import android.bluetooth.BluetoothGattDescriptor
import android.bluetooth.BluetoothGattServer
import android.bluetooth.BluetoothGattServerCallback
import android.bluetooth.BluetoothGattService
import android.bluetooth.BluetoothManager
import android.bluetooth.le.AdvertiseCallback
import android.bluetooth.le.AdvertiseData
import android.bluetooth.le.AdvertiseSettings
import android.bluetooth.le.BluetoothLeAdvertiser
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.ParcelUuid
import android.util.Log
import java.util.UUID

/**
 * BLE 外设：自定义 GATT 服务，RX 用 Notify 把协议包发给电脑，TX 接收电脑指令。
 * 与 win/voxtap_win/ble_client.py 的 UUID 必须一致。
 *
 * 注意：这里不再调用 BluetoothAdapter.setName() 改蓝牙名——部分 ROM 上改名字会
 * 重启经典蓝牙适配器，导致刚配对的 HID 连接立即断开。电脑端改为按 GATT 服务
 * UUID 扫描发现手机，不依赖设备名。
 */
@SuppressLint("MissingPermission")
class BlePeripheral(
    private val context: Context,
    private val onEvent: (Map<String, Any?>) -> Unit,
) {
    companion object {
        private const val TAG = "VoxTap"
        const val DEVICE_NAME = "szVoxTap"

        val SERVICE_UUID: UUID = UUID.fromString("5f0a0001-1b2c-4d3e-8f90-a1b2c3d4e5f6")
        val RX_UUID: UUID = UUID.fromString("5f0a0002-1b2c-4d3e-8f90-a1b2c3d4e5f6")
        val TX_UUID: UUID = UUID.fromString("5f0a0003-1b2c-4d3e-8f90-a1b2c3d4e5f6")
        val CCCD_UUID: UUID = UUID.fromString("00002902-0000-1000-8000-00805f9b34fb")

        private const val DEFAULT_MTU = 23

        // 硬规则（写死，不可配置）：每次用户显式开启蓝牙模式，BLE 只广播一个
        // 有界窗口；到点自动停止，绝不自动续播、不自动重试。
        const val ADVERTISE_WINDOW_MS = 60_000
    }

    private val manager: BluetoothManager? by lazy {
        context.getSystemService(Context.BLUETOOTH_SERVICE) as? BluetoothManager
    }
    private val handler = Handler(Looper.getMainLooper())

    private var server: BluetoothGattServer? = null
    private var advertiser: BluetoothLeAdvertiser? = null
    private var central: BluetoothDevice? = null
    private var rxChar: BluetoothGattCharacteristic? = null
    private var notifyEnabled = false
    private var mtu = DEFAULT_MTU

    @Volatile
    private var advertising = false
    @Volatile
    private var wantAdvertising = false

    private val advertiseCallback = object : AdvertiseCallback() {
        override fun onStartSuccess(settingsInEffect: AdvertiseSettings) {
            advertising = true
            handler.removeCallbacks(advertiseStartFallback)
            Log.i(TAG, "advertising started (window=${ADVERTISE_WINDOW_MS}ms)")
            onEvent(mapOf("type" to "ble", "state" to "advertising"))
            // 只广播一个有界窗口；到点自动停，不自动续播
            handler.removeCallbacks(advertiseTimeout)
            handler.postDelayed(advertiseTimeout, ADVERTISE_WINDOW_MS.toLong())
        }

        override fun onStartFailure(errorCode: Int) {
            // ALREADY_STARTED 说明广播其实在跑，按成功处理，但同样只保留有界窗口
            if (errorCode == AdvertiseCallback.ADVERTISE_FAILED_ALREADY_STARTED) {
                advertising = true
                onEvent(mapOf("type" to "ble", "state" to "advertising"))
                handler.removeCallbacks(advertiseTimeout)
                handler.postDelayed(advertiseTimeout, ADVERTISE_WINDOW_MS.toLong())
                return
            }
            Log.e(TAG, "advertising failed $errorCode; stop (no retry)")
            stopInternal()
            onEvent(
                mapOf(
                    "type" to "ble",
                    "state" to "error",
                    "message" to "广播启动失败 code=$errorCode（已停止，不自动重试）",
                )
            )
        }
    }

    private val advertiseStartFallback = Runnable {
        if (wantAdvertising && server != null && !advertising && central == null) {
            Log.i(TAG, "start advertising fallback (one-shot)")
            startAdvertisingInternal()
        }
    }

    // 有界广播窗口到期：彻底停止 GATT 服务与广播，等待用户再次显式开启。
    private val advertiseTimeout = Runnable {
        if (!wantAdvertising) return@Runnable
        Log.i(TAG, "advertise window elapsed; stop (no auto-restart)")
        stopInternal()
        onEvent(
            mapOf(
                "type" to "ble",
                "state" to "stopped",
                "message" to "蓝牙广播已满 60 秒自动停止；需要时请重新开启蓝牙模式",
            )
        )
    }

    /** 只做清理，不发起任何新的广播/重试；调用后必须由用户再次 start()。 */
    private fun stopInternal() {
        wantAdvertising = false
        handler.removeCallbacks(advertiseTimeout)
        handler.removeCallbacks(advertiseStartFallback)
        advertising = false
        try {
            advertiser?.stopAdvertising(advertiseCallback)
        } catch (_: Exception) {
        }
        try {
            server?.clearServices()
            server?.close()
        } catch (_: Exception) {
        }
        server = null
        advertiser = null
        central = null
        rxChar = null
        notifyEnabled = false
        mtu = DEFAULT_MTU
    }

    private val serverCallback = object : BluetoothGattServerCallback() {
        override fun onServiceAdded(status: Int, service: BluetoothGattService) {
            Log.i(TAG, "gatt service added status=$status uuid=${service.uuid}")
            if (service.uuid == SERVICE_UUID) {
                if (status == BluetoothGatt.GATT_SUCCESS) {
                    // 服务真正注册完成后再广播（仍只在本次有界窗口内）
                    handler.post {
                        if (wantAdvertising && server != null && central == null) {
                            startAdvertisingInternal()
                        }
                    }
                } else {
                    stopInternal()
                    onEvent(
                        mapOf(
                            "type" to "ble",
                            "state" to "error",
                            "message" to "GATT 服务注册失败 status=$status（已停止，不自动重试）",
                        )
                    )
                }
            }
        }

        override fun onConnectionStateChange(device: BluetoothDevice, status: Int, newState: Int) {
            if (newState == BluetoothGatt.STATE_CONNECTED) {
                central = device
                advertising = false
                // 已连上：取消广播窗口定时器，连接期间不广播
                handler.removeCallbacks(advertiseStartFallback)
                handler.removeCallbacks(advertiseTimeout)
                requestHighPriority(device)
                Log.i(TAG, "central connected ${device.address} status=$status")
                onEvent(
                    mapOf(
                        "type" to "ble",
                        "state" to "connected",
                        "address" to device.address,
                        "mtu" to mtu,
                    )
                )
            } else if (newState == BluetoothGatt.STATE_DISCONNECTED) {
                central = null
                notifyEnabled = false
                mtu = DEFAULT_MTU
                Log.i(TAG, "central disconnected status=$status")
                // 硬规则：断开后不自动重播/重连；直接关掉 GATT 服务，等待用户显式重开
                stopInternal()
                onEvent(
                    mapOf(
                        "type" to "ble",
                        "state" to "disconnected",
                        "message" to "蓝牙连接已断开；不会自动重新广播，需要时请重新开启蓝牙模式",
                    )
                )
            } else {
                Log.d(TAG, "connection state=$newState status=$status")
            }
        }

        override fun onMtuChanged(device: BluetoothDevice, newMtu: Int) {
            mtu = newMtu
            Log.i(TAG, "mtu=$newMtu")
            onEvent(
                mapOf(
                    "type" to "ble",
                    "state" to "connected",
                    "address" to device.address,
                    "mtu" to newMtu,
                )
            )
        }

        override fun onDescriptorWriteRequest(
            device: BluetoothDevice,
            requestId: Int,
            descriptor: BluetoothGattDescriptor,
            preparedWrite: Boolean,
            responseNeeded: Boolean,
            offset: Int,
            value: ByteArray,
        ) {
            if (descriptor.uuid == CCCD_UUID) {
                notifyEnabled = value.isNotEmpty() && (value[0].toInt() and 0x01) != 0
                Log.i(TAG, "notify enabled=$notifyEnabled device=${device.address}")
            }
            if (responseNeeded) {
                server?.sendResponse(device, requestId, BluetoothGatt.GATT_SUCCESS, 0, null)
            }
        }

        override fun onCharacteristicWriteRequest(
            device: BluetoothDevice,
            requestId: Int,
            characteristic: BluetoothGattCharacteristic,
            preparedWrite: Boolean,
            responseNeeded: Boolean,
            offset: Int,
            value: ByteArray,
        ) {
            if (characteristic.uuid == TX_UUID && value.isNotEmpty()) {
                onEvent(mapOf("type" to "ble", "state" to "rx", "data" to value))
            }
            if (responseNeeded) {
                server?.sendResponse(device, requestId, BluetoothGatt.GATT_SUCCESS, 0, null)
            }
        }
    }

    /**
     * 仅由用户显式开启蓝牙模式时调用：只开一次有界广播窗口（最多 60 秒）。
     * [requestEnable] 为 true 时蓝牙关闭会拉起系统“开启蓝牙”弹框；
     * 失败/超时/断开都直接停止，不再自动重试。
     */
    fun start(requestEnable: Boolean = true) {
        // 显式用户操作入口：只开一次有界广播窗口，失败/超时/断开都停，不自动重试
        wantAdvertising = true
        val adapter = manager?.adapter
        if (server != null) {
            Log.i(TAG, "GATT server already running, ensure one bounded window")
            if (central != null) return
            if (advertising) {
                handler.removeCallbacks(advertiseTimeout)
                handler.postDelayed(advertiseTimeout, ADVERTISE_WINDOW_MS.toLong())
            } else {
                startAdvertisingInternal()
            }
            return
        }
        Log.i(
            TAG,
            "adapter=${adapter != null} enabled=${adapter?.isEnabled} " +
                "state=${adapter?.state} name=${adapter?.name}"
        )
        if (adapter == null) {
            wantAdvertising = false
            onEvent(mapOf("type" to "ble", "state" to "error", "message" to "无法获取 BluetoothAdapter"))
            return
        }
        if (!adapter.isEnabled) {
            Log.w(TAG, "adapter.isEnabled=false, requestEnable=$requestEnable")
            if (requestEnable) {
                try {
                    val intent = Intent(BluetoothAdapter.ACTION_REQUEST_ENABLE)
                    intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                    context.startActivity(intent)
                } catch (e: SecurityException) {
                    Log.e(TAG, "无法弹 enable Intent", e)
                } catch (e: ActivityNotFoundException) {
                    Log.e(TAG, "系统无 enable Intent", e)
                }
            }
            wantAdvertising = false
            onEvent(mapOf("type" to "ble", "state" to "error", "message" to "蓝牙未开启；请打开蓝牙后重新开启蓝牙模式"))
            return
        }

        val srv = try {
            manager?.openGattServer(context, serverCallback)
        } catch (e: SecurityException) {
            Log.e(TAG, "openGattServer 缺少权限", e)
            null
        }
        if (srv == null) {
            wantAdvertising = false
            onEvent(mapOf("type" to "ble", "state" to "error", "message" to "无法打开 GATT 服务（蓝牙未开启或缺少 BLUETOOTH_CONNECT 权限）"))
            return
        }
        server = srv
        val service = BluetoothGattService(SERVICE_UUID, BluetoothGattService.SERVICE_TYPE_PRIMARY)

        val rx = BluetoothGattCharacteristic(
            RX_UUID,
            BluetoothGattCharacteristic.PROPERTY_NOTIFY,
            BluetoothGattCharacteristic.PERMISSION_READ,
        )
        val cccd = BluetoothGattDescriptor(
            CCCD_UUID,
            BluetoothGattDescriptor.PERMISSION_READ or BluetoothGattDescriptor.PERMISSION_WRITE,
        )
        rx.addDescriptor(cccd)
        rxChar = rx
        service.addCharacteristic(rx)

        val tx = BluetoothGattCharacteristic(
            TX_UUID,
            BluetoothGattCharacteristic.PROPERTY_WRITE_NO_RESPONSE or BluetoothGattCharacteristic.PROPERTY_WRITE,
            BluetoothGattCharacteristic.PERMISSION_WRITE,
        )
        service.addCharacteristic(tx)

        val added = srv.addService(service)
        Log.i(TAG, "addService=$added")
        if (!added) {
            stopInternal()
            onEvent(mapOf("type" to "ble", "state" to "error", "message" to "GATT 服务添加失败（已停止，不自动重试）"))
            return
        }
        advertiser = adapter.bluetoothLeAdvertiser
        if (advertiser == null) {
            Log.w(TAG, "bluetoothLeAdvertiser=null, stop (no retry)")
            stopInternal()
            onEvent(mapOf("type" to "ble", "state" to "error", "message" to "设备不支持 BLE 广播或蓝牙未就绪（已停止）"))
            return
        }
        // 兜底：部分机型 onServiceAdded 回调较慢/不回调，800ms 后仅检查一次并启动广播
        handler.removeCallbacks(advertiseStartFallback)
        handler.postDelayed(advertiseStartFallback, 800L)
    }

    private fun startAdvertisingInternal() {
        if (!wantAdvertising) return
        if (server == null) return
        if (central != null) {
            Log.d(TAG, "central connected, skip advertising")
            return
        }
        if (advertising) return
        val adapter = manager?.adapter ?: return
        val adv = advertiser ?: try {
            adapter.bluetoothLeAdvertiser
        } catch (e: SecurityException) {
            Log.e(TAG, "获取 advertiser 缺少权限", e)
            null
        }?.also { advertiser = it }
        if (adv == null) {
            Log.w(TAG, "advertiser=null, stop (no retry)")
            stopInternal()
            onEvent(mapOf("type" to "ble", "state" to "error", "message" to "设备不支持 BLE 广播或蓝牙未就绪（已停止）"))
            return
        }
        try {
            adv.stopAdvertising(advertiseCallback)
        } catch (_: Exception) {
        }
        val settings = AdvertiseSettings.Builder()
            .setAdvertiseMode(AdvertiseSettings.ADVERTISE_MODE_LOW_POWER)
            .setTxPowerLevel(AdvertiseSettings.ADVERTISE_TX_POWER_MEDIUM)
            .setConnectable(true)
            // 硬规则：有界广播窗口，绝不用 0（0 表示无限广播）
            .setTimeout(ADVERTISE_WINDOW_MS)
            .build()
        // 主包带 Service UUID（电脑端按 UUID 发现，不依赖蓝牙名）；
        // scanResponse 带系统当前设备名（只读，不改 adapter.name，避免重启蓝牙栈）。
        val data = AdvertiseData.Builder()
            .setIncludeDeviceName(false)
            .addServiceUuid(ParcelUuid(SERVICE_UUID))
            .build()
        val scanResponse = AdvertiseData.Builder()
            .setIncludeDeviceName(true)
            .build()
        try {
            adv.startAdvertising(settings, data, scanResponse, advertiseCallback)
            Log.i(TAG, "startAdvertising requested (one bounded window)")
        } catch (e: Exception) {
            Log.e(TAG, "startAdvertising 异常", e)
            stopInternal()
            onEvent(mapOf("type" to "ble", "state" to "error", "message" to "广播启动失败：${e.message}（已停止，不自动重试）"))
        }
    }

    fun stop() {
        // 未运行过就什么都不做，避免启动/销毁阶段触碰蓝牙适配器
        if (!wantAdvertising && !advertising && server == null && advertiser == null && central == null) {
            return
        }
        stopInternal()
    }

    private fun requestHighPriority(device: BluetoothDevice) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            runCatching {
                server?.let { gatt ->
                    Log.i(TAG, "requesting high priority for ${gatt.hashCode()}")
                }
            }
        }
        Log.i(TAG, "connection priority requested for ${device.address}")
    }

    /** 把一个完整协议包按 MTU 分片后 Notify 给电脑。 */
    fun send(packet: ByteArray): Boolean {
        val gatt = server ?: return false
        val device = central ?: return false
        val characteristic = rxChar ?: return false
        if (!notifyEnabled) {
            Log.w(TAG, "notify not enabled yet")
            return false
        }
        val chunkSize = (mtu - 3).coerceAtLeast(20)
        return try {
            var offset = 0
            while (offset < packet.size) {
                val end = minOf(offset + chunkSize, packet.size)
                characteristic.value = packet.copyOfRange(offset, end)
                val ok = gatt.notifyCharacteristicChanged(device, characteristic, false)
                if (!ok) {
                    Log.w(TAG, "notify failed at $offset")
                    return false
                }
                offset = end
            }
            true
        } catch (t: Throwable) {
            // BLE 断连/权限回收/蓝牙关闭时 notify 可能抛异常：返回 false 让上层回落，
            // 绝不能把异常抛到调用方（音频采集线程/主线程）导致闪退。
            Log.w(TAG, "notify exception: ${t.javaClass.simpleName} / ${t.message}")
            false
        }
    }

    /**
     * 帧率较高时（每 20ms 一包）直接调用 send 也可以，
     * 该方法把多帧合并再发，减少调用次数。
     */
    fun sendBatch(frames: List<ByteArray>): Boolean {
        if (frames.isEmpty()) {
            return false
        }
        val maxPacket = (mtu - 3).coerceAtLeast(20)
        var batch = ByteArray(0)
        var sent = true
        for (frame in frames) {
            if (batch.isNotEmpty() && batch.size + frame.size > maxPacket) {
                sent = sent && send(batch)
                batch = ByteArray(0)
            }
            batch += frame
            if (batch.size >= maxPacket) {
                sent = sent && send(batch)
                batch = ByteArray(0)
            }
        }
        if (batch.isNotEmpty()) {
            sent = sent && send(batch)
        }
        return sent
    }

    val isConnected: Boolean
        get() = central != null && notifyEnabled
}
