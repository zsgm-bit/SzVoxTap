package com.szvoxtap.szvoxtap_app

import android.annotation.SuppressLint
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothHidDevice
import android.bluetooth.BluetoothHidDeviceAppQosSettings
import android.bluetooth.BluetoothHidDeviceAppSdpSettings
import android.bluetooth.BluetoothManager
import android.bluetooth.BluetoothProfile
import android.content.Context
import android.util.Log
import java.util.concurrent.Executors

/**
 * 经典蓝牙 HID：把手机注册成「鼠标 + 键盘」组合设备，Windows 免驱接管。
 * Report ID 1 = 鼠标（buttons, dx, dy, wheel），Report ID 2 = 键盘（mods, reserved, 6 keys）。
 */
@SuppressLint("MissingPermission")
class HidPointer(
    private val context: Context,
    private val onEvent: (Map<String, Any?>) -> Unit,
) {
    companion object {
        private const val TAG = "VoxTap"
        private const val REPORT_ID_MOUSE = 1
        private const val REPORT_ID_KEYBOARD = 2

        /** 蓝牙断线后最多自动重试次数（有网络链路时直接不重试） */
        private const val MAX_RECONNECT = 5

        private val DESCRIPTOR = intArrayOf(
            // 鼠标
            0x05, 0x01, 0x09, 0x02, 0xA1, 0x01,
            0x85, 0x01, 0x09, 0x01, 0xA1, 0x00,
            0x05, 0x09, 0x19, 0x01, 0x29, 0x05, 0x15, 0x00, 0x25, 0x01,
            0x95, 0x05, 0x75, 0x01, 0x81, 0x02,
            0x95, 0x01, 0x75, 0x03, 0x81, 0x03,
            0x05, 0x01, 0x09, 0x30, 0x09, 0x31, 0x09, 0x38,
            0x15, 0x81, 0x25, 0x7F, 0x75, 0x08, 0x95, 0x03, 0x81, 0x06,
            0xC0, 0xC0,
            // 键盘
            0x05, 0x01, 0x09, 0x06, 0xA1, 0x01,
            0x85, 0x02,
            0x05, 0x07, 0x19, 0xE0, 0x29, 0xE7, 0x15, 0x00, 0x25, 0x01,
            0x75, 0x01, 0x95, 0x08, 0x81, 0x02,
            0x95, 0x01, 0x75, 0x08, 0x81, 0x03,
            0x95, 0x06, 0x75, 0x08, 0x15, 0x00, 0x25, 0x65, 0x05, 0x07,
            0x19, 0x00, 0x29, 0x65, 0x81, 0x00,
            0xC0,
        ).map { it.toByte() }.toByteArray()

        private const val XORG = 0x0C
        private const val YORG = 0x0C

        // HID usage id
        private const val KEY_RETURN = 0x28
        private const val KEY_ESC = 0x29
        private const val KEY_BACKSPACE = 0x2A
        private const val KEY_TAB = 0x2B
        private const val KEY_SPACE = 0x2C
        private const val KEY_RIGHT = 0x4F
        private const val KEY_LEFT = 0x50
        private const val KEY_DOWN = 0x51
        private const val KEY_UP = 0x52
        private const val KEY_HOME = 0x4A
        private const val MOD_LCTRL = 0x01
        private const val MOD_LSHIFT = 0x02

        private val MACROS: Map<String, Pair<Int, Int>> = mapOf(
            "approve" to Pair(0, KEY_RETURN),
            "ok" to Pair(0, KEY_RETURN),
            "space" to Pair(0, KEY_SPACE),
            "enter" to Pair(0, KEY_RETURN),
            "esc" to Pair(0, KEY_ESC),
            "escape" to Pair(0, KEY_ESC),
            "delete" to Pair(0, KEY_BACKSPACE),
            "backspace" to Pair(0, KEY_BACKSPACE),
            "tab" to Pair(0, KEY_TAB),
            "up" to Pair(0, KEY_UP),
            "down" to Pair(0, KEY_DOWN),
            "left" to Pair(0, KEY_LEFT),
            "right" to Pair(0, KEY_RIGHT),
            "home" to Pair(0, KEY_HOME),
            "newline" to Pair(MOD_LSHIFT, KEY_RETURN),
            "submit" to Pair(MOD_LCTRL, KEY_RETURN),
            // 手机端两个自定义键（默认 Esc / Tab，可在电脑端“按键适配”里改）
            "custom1" to Pair(0, KEY_ESC),
            "custom2" to Pair(0, KEY_TAB),
        )
    }

    private val manager = context.getSystemService(Context.BLUETOOTH_SERVICE) as? BluetoothManager
    private var hid: BluetoothHidDevice? = null
    private var host: BluetoothDevice? = null
    private var registered = false
    private var cachedReport: ByteArray? = null

    /** 蓝牙 HID 是否可用（已注册且已连上主机） */
    val isReady: Boolean get() = registered && host != null

    /**
     * 网络链路（TCP 直连 / USB）是否可用。
     *
     * 有网络链路时输入已经能走通，完全不需要再去折腾蓝牙：
     * 之前每次蓝牙连接失败都会排一个重连任务，任务之间又互相触发，
     * 几十毫秒一轮地把主线程和蓝牙协议栈打满，界面卡死、手势丢事件。
     */
    @Volatile
    var networkLinkUp: () -> Boolean = { false }

    private val executor = Executors.newSingleThreadExecutor()

    private val callback = object : BluetoothHidDevice.Callback() {
        override fun onAppStatusChanged(pluggedDevice: BluetoothDevice?, plugged: Boolean) {
            Log.i(TAG, "hid app status plugged=$plugged device=${pluggedDevice?.address}")
            registered = plugged
            if (plugged) {
                val target = pluggedDevice ?: pickHostFromBonded()
                if (target != null) {
                    if (networkLinkUp()) {
                        Log.i(TAG, "网络链路在线，不主动连蓝牙主机")
                    } else {
                        Log.i(TAG, "hid connect target=${target.address}")
                        hid?.connect(target)
                    }
                } else {
                    Log.w(TAG, "plugged=true 但没找到配对主机")
                }
            } else {
                host = null
                onEvent(mapOf("type" to "hid", "state" to "disconnected"))
            }
        }

        override fun onConnectionStateChanged(device: BluetoothDevice, state: Int) {
            Log.i(TAG, "hid connection state=$state device=${device.address}")
            when (state) {
                BluetoothProfile.STATE_CONNECTED -> {
                    host = device
                    _reconnectAttempts.set(0)
                    _handler.removeCallbacks(_reconnectRunnable)
                    onEvent(mapOf("type" to "hid", "state" to "connected"))
                }
                BluetoothProfile.STATE_DISCONNECTED -> {
                    host = null
                    onEvent(mapOf("type" to "hid", "state" to "disconnected"))
                    // 自动重连（MIUI/Windows 上有时会莫名其妙断开）
                    scheduleReconnect()
                }
            }
        }

        override fun onGetReport(device: BluetoothDevice, type: Byte, id: Byte, bufferSize: Int) {
            val report = cachedReport ?: ByteArray(0)
            hid?.replyReport(device, type, id, report)
        }
    }

    private val serviceListener = object : BluetoothProfile.ServiceListener {
        override fun onServiceConnected(profile: Int, proxy: BluetoothProfile) {
            if (profile != BluetoothProfile.HID_DEVICE) {
                return
            }
            val device = proxy as BluetoothHidDevice
            hid = device
            val sdp = BluetoothHidDeviceAppSdpSettings(
                "szVoxTap",
                "szVoxTap pointer pad",
                "szVoxTap",
                BluetoothHidDevice.SUBCLASS1_COMBO,
                DESCRIPTOR,
            )
            val qos = BluetoothHidDeviceAppQosSettings(
                BluetoothHidDeviceAppQosSettings.SERVICE_BEST_EFFORT,
                800, 9, 0, 11250, BluetoothHidDeviceAppQosSettings.MAX,
            )
            val ok = device.registerApp(sdp, qos, qos, executor, callback)
            registered = ok
            onEvent(
                mapOf(
                    "type" to "hid",
                    "state" to if (ok) "registered" else "error",
                    "message" to if (ok) "HID 已注册" else "HID 注册被拒绝（先在系统蓝牙里配对电脑）",
                )
            )
        }

        override fun onServiceDisconnected(profile: Int) {
            if (profile == BluetoothProfile.HID_DEVICE) {
                hid = null
                registered = false
                onEvent(mapOf("type" to "hid", "state" to "error", "message" to "HID 服务断开"))
            }
        }
    }

    fun register(): Boolean {
        val adapter = manager?.adapter ?: return false
        if (adapter.getProfileProxy(context, serviceListener, BluetoothProfile.HID_DEVICE)) {
            return true
        }
        onEvent(mapOf("type" to "hid", "state" to "error", "message" to "无法获取 HID 代理"))
        return false
    }

    fun unregister() {
        runCatching {
            hid?.unregisterApp()
            hid?.let { manager?.adapter?.closeProfileProxy(BluetoothProfile.HID_DEVICE, it) }
        }
        hid = null
        host = null
        registered = false
    }

    private fun pickHostFromBonded(): BluetoothDevice? {
        val adapter = manager?.adapter ?: return null
        val selfAddress = adapter.address?.uppercase()
        val selfName = adapter.name
        val bonded = runCatching { adapter.bondedDevices }.getOrDefault(emptySet())
        Log.i(TAG, "bondedDevices: ${bonded.map { "${it.name}(${it.address})" }}")
        // 排除自己 + 名字以 SzVoxTap 开头的（其他手机上的 szVoxTap）
        val baseFilter = bonded.filter { dev ->
            dev.address.uppercase() != selfAddress &&
                dev.name != selfName &&
                !dev.name.startsWith("SzVoxTap")
        }
        // 优先挑 Windows 电脑——名字通常带 DESKTOP/LAPTOP/PC，或在 PAN profile 上已连接
        val windowsKeyword = Regex("DESKTOP|LAPTOP|PC|WINDOWS|WIN", RegexOption.IGNORE_CASE)
        val byKeyword = baseFilter.firstOrNull { windowsKeyword.containsMatchIn(it.name) }
        if (byKeyword != null) {
            Log.i(TAG, "按名字关键词挑到主机: ${byKeyword.address} ${byKeyword.name}")
            return byKeyword
        }
        // 再试：排除常见音频设备品牌后挑第一个
        val audioBrand = Regex("HEADSET|EARPHONE|EARBUDS|T2S|SOAIY|XH-|CAR KIT|方糖", RegexOption.IGNORE_CASE)
        val candidates = baseFilter.filter { !audioBrand.containsMatchIn(it.name) }
        Log.i(TAG, "HID 主机候选（排除音频品牌）: ${candidates.map { "${it.name}(${it.address})" }}")
        val pick = candidates.firstOrNull()
        if (pick != null) Log.i(TAG, "挑到主机: ${pick.address} ${pick.name}")
        return pick
    }

    private fun send(id: Int, report: ByteArray) {
        val device = host ?: return
        cachedReport = report
        hid?.sendReport(device, id, report)
    }

    fun move(dx: Int, dy: Int) {
        send(REPORT_ID_MOUSE, byteArrayOf(0, dx.coerceIn(-127, 127).toByte(), dy.coerceIn(-127, 127).toByte(), 0))
    }

    fun scroll(notches: Int) {
        send(REPORT_ID_MOUSE, byteArrayOf(0, 0, 0, notches.coerceIn(-127, 127).toByte()))
    }

    fun button(name: String, down: Boolean) {
        val mask = when (name) {
            "right" -> 0x02
            "middle" -> 0x04
            else -> 0x01
        }
        currentButtons = if (down) currentButtons or mask else currentButtons and mask.inv()
        send(REPORT_ID_MOUSE, byteArrayOf(currentButtons.toByte(), 0, 0, 0))
    }

    fun pressKey(modifiers: Int, usage: Int) {
        val down = ByteArray(8)
        down[0] = modifiers.toByte()
        down[2] = usage.toByte()
        send(REPORT_ID_KEYBOARD, down)
        try {
            Thread.sleep(20)
        } catch (_: InterruptedException) {
        }
        send(REPORT_ID_KEYBOARD, ByteArray(8))
    }

    fun macro(name: String): Boolean {
        val spec = MACROS[name.lowercase()] ?: return false
        pressKey(spec.first, spec.second)
        return true
    }

    private var currentButtons = 0
    private val _handler = android.os.Handler(android.os.Looper.getMainLooper())
    private val _reconnectAttempts = java.util.concurrent.atomic.AtomicInteger(0)

    private fun backoffMs(attempt: Int): Long =
        (3000L * (1L shl minOf(attempt - 1, 4))).coerceAtMost(60_000L)

    private val _reconnectRunnable = object : Runnable {
        override fun run() {
            if (!registered || hid == null) return
            if (networkLinkUp()) {
                Log.i(TAG, "网络链路在线，跳过蓝牙 HID 重连")
                return
            }
            val target = pickHostFromBonded() ?: return
            val n = _reconnectAttempts.incrementAndGet()
            Log.i(TAG, "HID 自动重连 #$n → ${target.address}")
            hid?.connect(target)
            if (n < MAX_RECONNECT) {
                _handler.postDelayed(this, backoffMs(n))
            }
        }
    }

    /**
     * 排队一次重连。
     *
     * 必须先 removeCallbacks：之前只 postDelayed 不清理，每次连接失败都会
     * 追加一个新任务，队列越积越多，最后几十毫秒就连一次，
     * 蓝牙协议栈被打爆（日志里 bt_btm_sec 每秒几十条），界面完全卡住。
     */
    private fun scheduleReconnect() {
        if (networkLinkUp()) return
        val n = _reconnectAttempts.get()
        if (n >= MAX_RECONNECT) return
        _handler.removeCallbacks(_reconnectRunnable)
        _handler.postDelayed(_reconnectRunnable, backoffMs(n + 1))
    }
}
