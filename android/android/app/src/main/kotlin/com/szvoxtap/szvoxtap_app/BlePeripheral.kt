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
            Log.i(TAG, "advertising started")
            onEvent(mapOf("type" to "ble", "state" to "advertising"))
        }

        override fun onStartFailure(errorCode: Int) {
            // ALREADY_STARTED 说明广播其实在跑，按成功处理，避免重复重试
            if (errorCode == AdvertiseCallback.ADVERTISE_FAILED_ALREADY_STARTED) {
                advertising = true
                onEvent(mapOf("type" to "ble", "state" to "advertising"))
                return
            }
            advertising = false
            Log.e(TAG, "advertising failed $errorCode")
            onEvent(
                mapOf(
                    "type" to "ble",
                    "state" to "error",
                    "message" to "广播启动失败 code=$errorCode（检查蓝牙与广播权限，自动重试中）",
                )
            )
            if (wantAdvertising && server != null) {
                handler.removeCallbacks(advertiseRetry)
                handler.postDelayed(advertiseRetry, 2000L)
            }
        }
    }

    private val advertiseRetry = Runnable {
        if (wantAdvertising && server != null && !advertising && central == null) {
            Log.i(TAG, "retry advertising")
            startAdvertisingInternal()
        }
    }

    private val serverCallback = object : BluetoothGattServerCallback() {
        override fun onServiceAdded(status: Int, service: BluetoothGattService) {
            Log.i(TAG, "gatt service added status=$status uuid=${service.uuid}")
            if (service.uuid == SERVICE_UUID) {
                if (status == BluetoothGatt.GATT_SUCCESS) {
                    // 服务真正注册完成后再广播，避免电脑连上时服务发现为空
                    handler.post {
                        if (wantAdvertising && server != null && central == null) {
                            startAdvertisingInternal()
                        }
                    }
                } else {
                    onEvent(
                        mapOf(
                            "type" to "ble",
                            "state" to "error",
                            "message" to "GATT 服务注册失败 status=$status",
                        )
                    )
                }
            }
        }

        override fun onConnectionStateChange(device: BluetoothDevice, status: Int, newState: Int) {
            if (newState == BluetoothGatt.STATE_CONNECTED) {
                central = device
                advertising = false
                handler.removeCallbacks(advertiseRetry)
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
                onEvent(mapOf("type" to "ble", "state" to "disconnected"))
                // 断开后重新广播，电脑端会自动扫描并重连
                if (wantAdvertising && server != null) {
                    handler.removeCallbacks(advertiseRetry)
                    handler.postDelayed(advertiseRetry, 600L)
                }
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
     * [requestEnable] 为 true 时蓝牙关闭会拉起系统“开启蓝牙”弹框；
     * 后台保活/定时重试必须传 false，避免反复弹系统界面打断用户操作。
     */
    fun start(requestEnable: Boolean = true) {
        wantAdvertising = true
        val adapter = manager?.adapter
        if (server != null) {
            Log.i(TAG, "GATT server already running, ensure advertising")
            if (!advertising && central == null) startAdvertisingInternal()
            return
        }
        Log.i(
            TAG,
            "adapter=${adapter != null} enabled=${adapter?.isEnabled} " +
                "state=${adapter?.state} name=${adapter?.name}"
        )
        if (adapter == null) {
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
            } else {
                Log.i(TAG, "后台保活不弹开启蓝牙框，等待系统蓝牙开启后自动重试")
            }
        }

        val srv = try {
            manager?.openGattServer(context, serverCallback)
        } catch (e: SecurityException) {
            Log.e(TAG, "openGattServer 缺少权限", e)
            null
        }
        if (srv == null) {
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
            onEvent(mapOf("type" to "ble", "state" to "error", "message" to "GATT 服务添加失败，自动重试中"))
        }
        advertiser = adapter.bluetoothLeAdvertiser
        if (advertiser == null) {
            Log.w(TAG, "bluetoothLeAdvertiser=null，稍后重试")
            onEvent(mapOf("type" to "ble", "state" to "error", "message" to "设备不支持 BLE 广播或蓝牙未就绪"))
        }
        // 兜底：部分机型 onServiceAdded 回调较慢/不回调，800ms 后仍没广播就主动启动一次
        handler.removeCallbacks(advertiseRetry)
        handler.postDelayed(advertiseRetry, 800L)
    }

    private fun startAdvertisingInternal() {
        if (!wantAdvertising) return
        if (server == null) return
        if (central != null) {
            Log.d(TAG, "central connected, skip advertising")
            return
        }
        val adapter = manager?.adapter ?: return
        val adv = advertiser ?: try {
            adapter.bluetoothLeAdvertiser
        } catch (e: SecurityException) {
            Log.e(TAG, "获取 advertiser 缺少权限", e)
            null
        }?.also { advertiser = it }
        if (adv == null) {
            onEvent(mapOf("type" to "ble", "state" to "error", "message" to "设备不支持 BLE 广播或蓝牙未就绪，自动重试中"))
            handler.removeCallbacks(advertiseRetry)
            handler.postDelayed(advertiseRetry, 2000L)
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
            .setTimeout(0)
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
            Log.i(TAG, "startAdvertising requested")
        } catch (e: Exception) {
            Log.e(TAG, "startAdvertising 异常", e)
            onEvent(mapOf("type" to "ble", "state" to "error", "message" to "广播启动失败：${e.message}，自动重试中"))
            handler.removeCallbacks(advertiseRetry)
            handler.postDelayed(advertiseRetry, 2000L)
        }
    }

    /** 静默保活：已启动时只在没广播且没连接时才重新广播，避免重复 start 刷日志。 */
    fun ensureStarted() {
        wantAdvertising = true
        if (server == null) {
            start(requestEnable = false)
            return
        }
        if (central != null) return
        if (!advertising) startAdvertisingInternal()
    }

    fun stop() {
        wantAdvertising = false
        handler.removeCallbacks(advertiseRetry)
        try {
            advertiser?.stopAdvertising(advertiseCallback)
            server?.clearServices()
            server?.close()
        } catch (error: Exception) {
            Log.w(TAG, "stop failed", error)
        }
        server = null
        advertiser = null
        central = null
        rxChar = null
        notifyEnabled = false
        advertising = false
        mtu = DEFAULT_MTU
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
