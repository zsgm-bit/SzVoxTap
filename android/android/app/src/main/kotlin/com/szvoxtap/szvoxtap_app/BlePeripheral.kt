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
import android.os.ParcelUuid
import android.provider.Settings
import android.util.Log
import java.util.UUID

/**
 * BLE 外设：自定义 GATT 服务，RX 用 Notify 把协议包发给电脑，TX 接收电脑指令。
 * 与 win/voxtap_win/ble_client.py 的 UUID 必须一致。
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

    private val manager: BluetoothManager? =
        context.getSystemService(Context.BLUETOOTH_SERVICE) as? BluetoothManager

    private var server: BluetoothGattServer? = null
    private var advertiser: BluetoothLeAdvertiser? = null
    private var central: BluetoothDevice? = null
    private var rxChar: BluetoothGattCharacteristic? = null
    private var notifyEnabled = false
    private var mtu = DEFAULT_MTU

    private val advertiseCallback = object : AdvertiseCallback() {
        override fun onStartSuccess(settingsInEffect: AdvertiseSettings) {
            Log.i(TAG, "advertising started")
            onEvent(mapOf("type" to "ble", "state" to "advertising"))
        }

        override fun onStartFailure(errorCode: Int) {
            Log.e(TAG, "advertising failed $errorCode")
            onEvent(
                mapOf(
                    "type" to "ble",
                    "state" to "error",
                    "message" to "广播启动失败 code=$errorCode（检查蓝牙与广播权限）",
                )
            )
        }
    }

    private val serverCallback = object : BluetoothGattServerCallback() {
        override fun onConnectionStateChange(device: BluetoothDevice, status: Int, newState: Int) {
            if (newState == BluetoothGatt.STATE_CONNECTED) {
                central = device
                requestHighPriority(device)
                Log.i(TAG, "central connected ${device.address}")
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
                Log.i(TAG, "central disconnected")
                onEvent(mapOf("type" to "ble", "state" to "disconnected"))
            }
        }

        override fun onMtuChanged(device: BluetoothDevice, newMtu: Int) {
            mtu = newMtu
            Log.i(TAG, "mtu=$newMtu")
            onEvent(mapOf("type" to "ble", "state" to "connected", "address" to device.address, "mtu" to newMtu))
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

    fun start() {
        val adapter = manager?.adapter
        if (server != null) {
            Log.i(TAG, "GATT server already running")
            return
        }
        // Android 12+ 某些 ROM 上 adapter.isEnabled 会返回 false 即使蓝牙实际开启，
        // 不再用它提前拦截；openGattServer / startAdvertising 会在真正失败时报错。
        Log.i(TAG, "adapter=${adapter != null} enabled=${adapter?.isEnabled} state=${adapter?.state} name=${adapter?.name}")
        if (adapter == null) {
            onEvent(mapOf("type" to "ble", "state" to "error", "message" to "无法获取 BluetoothAdapter"))
            return
        }
        if (!adapter.isEnabled) {
            Log.w(TAG, "adapter.isEnabled=false, 请求系统弹框让用户开启蓝牙")
            try {
                val intent = Intent(BluetoothAdapter.ACTION_REQUEST_ENABLE)
                intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                context.startActivity(intent)
            } catch (e: SecurityException) {
                Log.e(TAG, "无法弹 enable Intent", e)
            } catch (e: ActivityNotFoundException) {
                Log.e(TAG, "系统无 enable Intent", e)
            }
            // 即使 enable Intent 弹了，也继续尝试 openGattServer —— 有时会在下一个 tick 生效
        }

        // 生成唯一设备名：SzVoxTap-XXXX（XXXX 取 ANDROID_ID 后 4 位）
        val idSuffix = runCatching {
            Settings.Secure.getString(context.contentResolver, Settings.Secure.ANDROID_ID)
                ?.takeLast(4)?.uppercase()
        }.getOrNull() ?: "0000"
        val displayName = "SzVoxTap-$idSuffix"
        // 只在名字不对时调 setName——MIUI 上 setName 会重启经典蓝牙 adapter，
        // 导致已建立的 HID profile 连接被强制断开，表现为「连 5 秒就断」。
        if (adapter.name != displayName) {
            try {
                adapter.setName(displayName)
                Log.i(TAG, "adapter name set to $displayName")
                // setName 后蓝牙栈确实可能短暂抖动，给 1.5s 让系统稳定
                try { Thread.sleep(1500) } catch (_: InterruptedException) {}
            } catch (e: SecurityException) {
                Log.w(TAG, "setName failed: ${e.message}")
            }
        } else {
            Log.i(TAG, "adapter name already OK: $displayName")
        }

        server = manager?.openGattServer(context, serverCallback)
        if (server == null) {
            onEvent(mapOf("type" to "ble", "state" to "error", "message" to "无法打开 GATT 服务（蓝牙未开启或缺少 BLUETOOTH_CONNECT 权限）"))
            return
        }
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

        server?.addService(service)
        advertiser = adapter.bluetoothLeAdvertiser
        if (advertiser == null) {
            onEvent(mapOf("type" to "ble", "state" to "error", "message" to "设备不支持 BLE 广播"))
            return
        }
        // 先停一次，避免上次没停干净导致 ADVERTISE_FAILED_INTERNAL_ERROR
        try {
            advertiser?.stopAdvertising(advertiseCallback)
        } catch (_: Exception) {}
        val settings = AdvertiseSettings.Builder()
            .setAdvertiseMode(AdvertiseSettings.ADVERTISE_MODE_LOW_POWER)
            .setTxPowerLevel(AdvertiseSettings.ADVERTISE_TX_POWER_MEDIUM)
            .setConnectable(true)
            .setTimeout(0)
            .build()
        // 某些 ROM 上 setIncludeDeviceName 单独算一个广播包（不能和 Service UUID 共存），
        // 所以拆成两个数据包：主包带 Service UUID（scanResponse 带短名字，省电又稳）。
        val data = AdvertiseData.Builder()
            .setIncludeDeviceName(false)
            .addServiceUuid(ParcelUuid(SERVICE_UUID))
            .build()
        val scanResponse = AdvertiseData.Builder()
            .setIncludeDeviceName(true)
            .build()
        advertiser?.startAdvertising(settings, data, scanResponse, advertiseCallback)
    }

    fun stop() {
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
        notifyEnabled = false
    }

    private fun requestHighPriority(device: BluetoothDevice) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            // 部分 ROM 需要先确认已获取 BLUETOOTH_CONNECT；失败不影响链路
            runCatching {
                server?.let { gatt ->
                    // BluetoothGattServer 没有直接接口，借用底层 connection priority 请求
                    // 需 API 31+ 的 BluetoothSocket 接口，这里仅做日志，实际间隔由系统协商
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
        return true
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
