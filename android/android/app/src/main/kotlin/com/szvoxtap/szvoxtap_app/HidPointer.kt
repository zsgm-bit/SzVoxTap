package com.szvoxtap.szvoxtap_app

import android.annotation.SuppressLint
import android.bluetooth.BluetoothClass
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothHidDevice
import android.bluetooth.BluetoothHidDeviceAppQosSettings
import android.bluetooth.BluetoothHidDeviceAppSdpSettings
import android.bluetooth.BluetoothManager
import android.bluetooth.BluetoothProfile
import android.content.Context
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.util.Log
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicInteger

/**
 * 经典蓝牙 HID：把手机注册成「鼠标 + 键盘」组合设备，Windows 免驱接管。
 * Report ID 1 = 鼠标（buttons, dx, dy, wheel），Report ID 2 = 键盘（mods, reserved, 6 keys）。
 *
 * HID 是基础服务：只要 App 在前台且用户开着 HID，就由看门狗持续自动注册、
 * 连接最近一次使用的主机并自动重连，不受网络/线缆通道是否在线的影响。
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
        private const val WATCHDOG_MS = 3000L
        private const val CONNECT_THROTTLE_MS = 1500L
        private const val REGISTER_THROTTLE_MS = 2500L
        private const val ERROR_LOG_THROTTLE_MS = 8000L

        private val AUDIO_BRAND =
            Regex("HEADSET|EARPHONE|EARBUDS|T2S|SOAIY|XH-|CAR KIT|方糖", RegexOption.IGNORE_CASE)
        private val WINDOWS_KEYWORD =
            Regex("DESKTOP|LAPTOP|PC|WINDOWS|WIN", RegexOption.IGNORE_CASE)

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
            0x95, 0x06, 0x75, 0x08, 0x15, 0x00, 0x25, 0x83, 0x05, 0x07,
            0x19, 0x00, 0x29, 0x83, 0x81, 0x00,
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
        private const val KEY_F4 = 0x3D
        private const val KEY_F11 = 0x44
        private const val KEY_D = 0x07
        private const val KEY_F = 0x09
        private const val KEY_L = 0x0F
        private const val KEY_R = 0x15
        private const val KEY_MINUS = 0x2D
        private const val KEY_EQUAL = 0x2E
        private const val KEY_COMMA = 0x36
        private const val KEY_PERIOD = 0x37
        private const val KEY_VOLUME_UP = 0x80
        private const val KEY_VOLUME_DOWN = 0x81
        private const val MOD_LCTRL = 0x01
        private const val MOD_LSHIFT = 0x02
        private const val MOD_LALT = 0x04
        private const val MOD_LGUI = 0x08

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
            // 手机端两个自定义键（默认 F4 / Backspace，可在电脑端“按键映射”里改）
            "custom1" to Pair(0, KEY_F4),
            "custom2" to Pair(0, KEY_BACKSPACE),
        )

        /** 触控板语义手势在蓝牙 HID 下的快捷键表（无 PC 服务端时使用）。 */
        private val MAC_SHORTCUTS: Map<String, Pair<Int, Int>> = mapOf(
            "mission_control" to Pair(MOD_LCTRL, KEY_UP),
            "show_desktop" to Pair(0, KEY_F11),
            "space_left" to Pair(MOD_LCTRL, KEY_LEFT),
            "space_right" to Pair(MOD_LCTRL, KEY_RIGHT),
            "launchpad" to Pair(0, KEY_F4),
            "lookup" to Pair(MOD_LCTRL or MOD_LGUI, KEY_D),
            "zoom_in" to Pair(MOD_LGUI, KEY_EQUAL),
            "zoom_out" to Pair(MOD_LGUI, KEY_MINUS),
            "rotate_left" to Pair(MOD_LGUI, KEY_L),
            "rotate_right" to Pair(MOD_LGUI, KEY_R),
            "volumeup" to Pair(0, KEY_VOLUME_UP),
            "volumedown" to Pair(0, KEY_VOLUME_DOWN),
        )

        private val WIN_SHORTCUTS: Map<String, Pair<Int, Int>> = mapOf(
            "mission_control" to Pair(MOD_LGUI, KEY_TAB),
            "show_desktop" to Pair(MOD_LGUI, KEY_D),
            "space_left" to Pair(MOD_LGUI or MOD_LCTRL, KEY_LEFT),
            "space_right" to Pair(MOD_LGUI or MOD_LCTRL, KEY_RIGHT),
            "launchpad" to Pair(MOD_LGUI, 0),
            "lookup" to Pair(MOD_LCTRL, KEY_F),
            "zoom_in" to Pair(MOD_LCTRL, KEY_EQUAL),
            "zoom_out" to Pair(MOD_LCTRL, KEY_MINUS),
            "rotate_left" to Pair(MOD_LCTRL, KEY_COMMA),
            "rotate_right" to Pair(MOD_LCTRL, KEY_PERIOD),
            "volumeup" to Pair(0, KEY_VOLUME_UP),
            "volumedown" to Pair(0, KEY_VOLUME_DOWN),
        )
    }

    private val manager: BluetoothManager? by lazy {
        context.getSystemService(Context.BLUETOOTH_SERVICE) as? BluetoothManager
    }
    private val prefs =
        context.getSharedPreferences("szvoxtap", Context.MODE_PRIVATE)
    private val handler = Handler(Looper.getMainLooper())

    @Volatile
    private var hid: BluetoothHidDevice? = null
    @Volatile
    private var host: BluetoothDevice? = null
    @Volatile
    private var registered = false
    @Volatile
    private var wantRegistered = false
    @Volatile
    private var stopped = true
    @Volatile
    private var proxyPending = false
    @Volatile
    private var cachedReport: ByteArray? = null
    @Volatile
    private var currentButtons = 0
    @Volatile
    private var lastConnectAttemptAt = 0L
    @Volatile
    private var lastRegisterAttemptAt = 0L
    @Volatile
    private var lastNoHostLogAt = 0L
    @Volatile
    private var lastErrorAt = 0L
    @Volatile
    private var lastState = ""

    /** 蓝牙 HID 是否可用（已注册且已连上主机） */
    val isReady: Boolean get() = registered && host != null

    /** HID App 是否已注册（尚未连上主机也算） */
    val isRegistered: Boolean
        get() = registered || (wantRegistered && hid != null)

    private val executor by lazy { Executors.newSingleThreadExecutor() }
    private val reconnectAttempts = AtomicInteger(0)

    private val callback = object : BluetoothHidDevice.Callback() {
        override fun onAppStatusChanged(pluggedDevice: BluetoothDevice?, plugged: Boolean) {
            Log.i(TAG, "hid app status plugged=$plugged device=${pluggedDevice?.address}")
            if (plugged) {
                registered = true
                lastConnectAttemptAt = 0L
                emitState("registered", "HID 已注册")
                val target = pluggedDevice ?: lastHostDevice() ?: pickHostFromBonded()
                if (target != null) {
                    Log.i(TAG, "hid connect target=${target.address} name=${safeName(target)}")
                    connectNow(target)
                } else {
                    Log.w(TAG, "plugged=true 但没找到配对主机（请先在系统蓝牙里配对电脑，将自动重试）")
                }
                scheduleWatchdog(WATCHDOG_MS)
            } else {
                val had = registered || host != null
                registered = false
                host = null
                if (had) {
                    emitDisconnected()
                }
                // 系统可能因为蓝牙关闭或异常把 HID App 取消注册：
                // 只要用户没有关掉 HID，就由看门狗自动重新注册并重连。
                if (!stopped && wantRegistered) {
                    Log.i(TAG, "HID 已断开注册，准备自动重新注册")
                    scheduleWatchdog(1500L)
                }
            }
        }

        override fun onConnectionStateChanged(device: BluetoothDevice, state: Int) {
            Log.i(TAG, "hid connection state=$state device=${device.address}")
            when (state) {
                BluetoothProfile.STATE_CONNECTED -> {
                    host = device
                    lastConnectAttemptAt = 0L
                    reconnectAttempts.set(0)
                    prefs.edit().putString("hid_host", device.address).apply()
                    Log.i(TAG, "HID 主机已连接 ${device.address} ${safeName(device)}")
                    emitState("connected", "电脑已接管鼠标键盘")
                    handler.removeCallbacks(reconnectRunnable)
                }
                BluetoothProfile.STATE_DISCONNECTED -> {
                    val had = host != null || registered
                    host = null
                    if (had) emitDisconnected()
                    Log.w(TAG, "HID 连接断开，自动重连")
                    scheduleReconnect(1200L)
                }
                else -> {
                    Log.d(TAG, "HID 过渡状态=$state")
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
            proxyPending = false
            val device = proxy as BluetoothHidDevice
            if (hid === device && registered) {
                Log.i(TAG, "HID 代理已连接且已注册，继续尝试连接主机")
                tryConnectHost()
                return
            }
            hid = device
            Log.i(TAG, "HID profile proxy connected")
            registerAppWithProxy()
            scheduleWatchdog(WATCHDOG_MS)
        }

        override fun onServiceDisconnected(profile: Int) {
            if (profile == BluetoothProfile.HID_DEVICE) {
                proxyPending = false
                hid = null
                registered = false
                host = null
                Log.w(TAG, "HID 服务断开，自动重新注册")
                emitError("HID 服务断开，正在自动重连")
                if (!stopped && wantRegistered) scheduleWatchdog(1500L)
            }
        }
    }

    private val watchdog = object : Runnable {
        override fun run() {
            if (stopped || !wantRegistered) return
            val adapter = manager?.adapter
            if (adapter == null) {
                scheduleWatchdog(WATCHDOG_MS)
                return
            }
            val enabled = try {
                adapter.isEnabled
            } catch (e: SecurityException) {
                false
            }
            if (!enabled) {
                logNoHostThrottled("蓝牙未开启，等待系统蓝牙开启后自动注册 HID")
                scheduleWatchdog(WATCHDOG_MS)
                return
            }
            if (!registered) {
                if (hid == null) {
                    if (!proxyPending) requestProxy()
                } else {
                    registerAppWithProxy()
                }
            } else if (host == null) {
                tryConnectHost()
            }
            scheduleWatchdog(WATCHDOG_MS)
        }
    }

    private val reconnectRunnable = object : Runnable {
        override fun run() {
            if (stopped || !wantRegistered) return
            if (!registered) {
                if (hid == null && !proxyPending) requestProxy() else registerAppWithProxy()
            }
            if (registered && host == null) {
                lastConnectAttemptAt = 0L
                tryConnectHost()
            }
            scheduleWatchdog(WATCHDOG_MS)
        }
    }

    private fun scheduleWatchdog(delayMs: Long) {
        if (stopped) return
        handler.removeCallbacks(watchdog)
        handler.postDelayed(watchdog, delayMs)
    }

    private fun scheduleReconnect(delayMs: Long) {
        if (stopped || !wantRegistered) return
        handler.removeCallbacks(reconnectRunnable)
        handler.postDelayed(reconnectRunnable, delayMs)
    }

    private fun emitState(state: String, message: String? = null, force: Boolean = false) {
        if (!force && lastState == state) return
        lastState = state
        val event = mutableMapOf<String, Any?>("type" to "hid", "state" to state)
        if (message != null) event["message"] = message
        onEvent(event)
    }

    private fun emitDisconnected() {
        emitState("disconnected", "电脑断开 HID（自动重连中）")
    }

    private fun emitError(message: String) {
        val now = SystemClock.elapsedRealtime()
        if (now - lastErrorAt < ERROR_LOG_THROTTLE_MS) return
        lastErrorAt = now
        emitState("error", message, force = true)
    }

    private fun logNoHostThrottled(message: String) {
        val now = SystemClock.elapsedRealtime()
        if (now - lastNoHostLogAt < 15000L) return
        lastNoHostLogAt = now
        Log.i(TAG, message)
    }

    private fun safeName(device: BluetoothDevice): String =
        runCatching { device.name }.getOrNull() ?: ""

    private fun lastHostDevice(): BluetoothDevice? {
        val addr = prefs.getString("hid_host", null)?.takeIf { it.isNotBlank() } ?: return null
        return runCatching { manager?.adapter?.getRemoteDevice(addr) }.getOrNull()
    }

    private fun requestProxy(): Boolean {
        if (stopped) return false
        if (proxyPending) return true
        val adapter = manager?.adapter
        if (adapter == null) {
            Log.w(TAG, "register: 无 BluetoothAdapter")
            emitError("无法获取蓝牙适配器")
            return false
        }
        return try {
            val ok = adapter.getProfileProxy(context, serviceListener, BluetoothProfile.HID_DEVICE)
            Log.i(TAG, "register: getProfileProxy=$ok")
            if (ok) {
                proxyPending = true
            } else {
                emitError("无法获取 HID 代理，自动重试中")
                scheduleWatchdog(1500L)
            }
            ok
        } catch (e: SecurityException) {
            Log.e(TAG, "register: 缺少蓝牙权限", e)
            emitError("缺少蓝牙连接权限（BLUETOOTH_CONNECT），授权后自动注册")
            scheduleWatchdog(2500L)
            false
        }
    }

    private fun registerAppWithProxy(): Boolean {
        val device = hid ?: return false
        if (registered) {
            emitState("registered", "HID 已注册")
            tryConnectHost()
            return true
        }
        val now = SystemClock.elapsedRealtime()
        if (now - lastRegisterAttemptAt < REGISTER_THROTTLE_MS) return false
        lastRegisterAttemptAt = now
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
        val ok = runCatching { device.registerApp(sdp, qos, qos, executor, callback) }
            .onFailure { Log.e(TAG, "registerApp 异常", it) }
            .getOrDefault(false)
        Log.i(TAG, "registerApp ok=$ok")
        if (ok) {
            // 乐观置位：部分 ROM 的 onAppStatusChanged 回调会晚到或丢失；
            // 若系统实际未接受，回调 plugged=false 会把状态回滚并由看门狗重试。
            registered = true
            emitState("registered", "HID 已注册")
            tryConnectHost()
            return true
        }
        if (registered) {
            emitState("registered", "HID 已注册")
            tryConnectHost()
            return true
        }
        Log.w(TAG, "registerApp 被拒绝（蓝牙未就绪/未配对），稍后自动重试")
        emitError("HID 等待蓝牙配对/开启（自动重试中）")
        scheduleWatchdog(1500L)
        return false
    }

    private fun connectNow(target: BluetoothDevice) {
        val deviceHid = hid ?: return
        if (host != null || stopped || !wantRegistered) return
        lastConnectAttemptAt = SystemClock.elapsedRealtime()
        val ok = try {
            deviceHid.connect(target)
        } catch (e: SecurityException) {
            Log.e(TAG, "hid connect SecurityException", e)
            false
        }
        Log.i(TAG, "hid connect 请求 ok=$ok target=${target.address}")
        if (!ok) scheduleReconnect(2000L)
    }

    private fun tryConnectHost() {
        if (stopped || !wantRegistered || !registered || host != null) return
        val now = SystemClock.elapsedRealtime()
        if (now - lastConnectAttemptAt < CONNECT_THROTTLE_MS) return
        val target = lastHostDevice() ?: pickHostFromBonded()
        if (target == null) {
            logNoHostThrottled("未找到已配对的电脑主机（请在系统蓝牙中配对电脑，将自动重试）")
            return
        }
        connectNow(target)
    }

    fun register(): Boolean {
        stopped = false
        wantRegistered = true
        if (registered) {
            tryConnectHost()
            scheduleWatchdog(WATCHDOG_MS)
            return true
        }
        val ok = (hid != null) || requestProxy()
        scheduleWatchdog(1500L)
        return ok
    }

    fun unregister() {
        stopped = true
        wantRegistered = false
        handler.removeCallbacks(watchdog)
        handler.removeCallbacks(reconnectRunnable)
        proxyPending = false
        lastState = ""
        runCatching {
            hid?.unregisterApp()
            hid?.let { manager?.adapter?.closeProfileProxy(BluetoothProfile.HID_DEVICE, it) }
        }
        hid = null
        host = null
        registered = false
        currentButtons = 0
        cachedReport = null
        Log.i(TAG, "HID 已注销")
    }

    private fun pickHostFromBonded(): BluetoothDevice? {
        val adapter = manager?.adapter ?: return null
        val bonded = try {
            adapter.bondedDevices ?: emptySet()
        } catch (e: SecurityException) {
            Log.e(TAG, "pickHostFromBonded: 缺少蓝牙权限", e)
            return null
        }
        val lastAddr = prefs.getString("hid_host", null)
        if (!lastAddr.isNullOrBlank()) {
            val last = bonded.firstOrNull { it.address.equals(lastAddr, ignoreCase = true) }
            if (last != null) {
                Log.i(TAG, "优先上次连接主机: ${last.address} ${safeName(last)}")
                return last
            }
        }
        val selfAddress = runCatching { adapter.address?.uppercase() }.getOrNull()
        val selfName = runCatching { adapter.name }.getOrNull()
        data class Entry(
            val dev: BluetoothDevice,
            val name: String,
            val majorClass: Int?,
            val classic: Boolean,
        )

        val entries = bonded.map { dev ->
            Entry(
                dev = dev,
                name = safeName(dev),
                majorClass = runCatching { dev.bluetoothClass?.majorDeviceClass }.getOrNull(),
                classic = runCatching { dev.type != BluetoothDevice.DEVICE_TYPE_LE }
                    .getOrDefault(true),
            )
        }
        Log.i(TAG, "bondedDevices: ${entries.map { "${it.name}(${it.dev.address})" }}")

        // 排除自己 + 名字以 SzVoxTap 开头的（其他手机上的 szVoxTap）
        val baseFilter = entries.filter { entry ->
            entry.dev.address.uppercase() != selfAddress &&
                entry.name != selfName &&
                !entry.name.startsWith("SzVoxTap") &&
                !AUDIO_BRAND.containsMatchIn(entry.name)
        }
        // 优先经典/双模设备（纯 BLE 设备不支持经典 HID 连接）
        val classic = baseFilter.filter { it.classic }
        val pool = if (classic.isNotEmpty()) classic else baseFilter

        // 1. 优先 Windows 电脑名字关键词
        pool.firstOrNull { WINDOWS_KEYWORD.containsMatchIn(it.name) }?.let {
            Log.i(TAG, "按名字关键词挑到主机: ${it.dev.address} ${it.name}")
            return it.dev
        }
        // 2. 蓝牙设备大类 = 电脑
        pool.firstOrNull { it.majorClass == BluetoothClass.Device.Major.COMPUTER }?.let {
            Log.i(TAG, "按设备大类（电脑）挑到主机: ${it.dev.address} ${it.name}")
            return it.dev
        }
        // 3. 兜底：排除音频品牌后的第一个已配对设备
        val pick = pool.firstOrNull()
        if (pick != null) {
            Log.i(TAG, "挑到主机: ${pick.dev.address} ${pick.name}")
        }
        return pick?.dev
    }

    private var _sendFailLogAt = 0L

    private fun send(id: Int, report: ByteArray): Boolean {
        val device = host
        if (device == null) {
            warnSendFail("host=null")
            if (registered && wantRegistered && !stopped) scheduleReconnect(300L)
            return false
        }
        val deviceHid = hid
        if (deviceHid == null) {
            warnSendFail("hid=null")
            return false
        }
        cachedReport = report
        val ok = try {
            deviceHid.sendReport(device, id, report)
        } catch (e: SecurityException) {
            Log.e(TAG, "hid sendReport SecurityException", e)
            false
        }
        if (!ok) warnSendFail("sendReport id=$id host=${device.address}")
        return ok
    }

    private fun warnSendFail(reason: String) {
        val now = SystemClock.elapsedRealtime()
        if (now - _sendFailLogAt >= 1500L) {
            _sendFailLogAt = now
            Log.w(TAG, "hid send 失败: $reason")
        }
    }

    fun move(dx: Int, dy: Int): Boolean =
        send(REPORT_ID_MOUSE, byteArrayOf(0, dx.coerceIn(-127, 127).toByte(), dy.coerceIn(-127, 127).toByte(), 0))

    fun scroll(notches: Int): Boolean =
        send(REPORT_ID_MOUSE, byteArrayOf(0, 0, 0, notches.coerceIn(-127, 127).toByte()))

    /** 蓝牙 HID 鼠标没有横向滚轮轴：用 Shift + 滚轮模拟横向滚动。 */
    fun scrollHorizontal(notches: Int): Boolean {
        if (notches == 0) return true
        // 横向档位正方向与滚轮正向一致（滚动右移）；Shift+滚轮向下对应右移
        val remaining = (-notches).coerceIn(-127, 127)
        val shiftDown = ByteArray(8).apply { this[0] = MOD_LSHIFT.toByte() }
        val okDown = send(REPORT_ID_KEYBOARD, shiftDown)
        val okScroll = send(
            REPORT_ID_MOUSE,
            byteArrayOf(0, 0, 0, remaining.toByte()),
        )
        val okUp = send(REPORT_ID_KEYBOARD, ByteArray(8))
        return okDown && okScroll && okUp
    }

    fun button(name: String, down: Boolean): Boolean {
        val mask = when (name) {
            "right" -> 0x02
            "middle" -> 0x04
            else -> 0x01
        }
        currentButtons = if (down) currentButtons or mask else currentButtons and mask.inv()
        return send(REPORT_ID_MOUSE, byteArrayOf(currentButtons.toByte(), 0, 0, 0))
    }

    fun pressKey(modifiers: Int, usage: Int): Boolean {
        val down = ByteArray(8)
        down[0] = modifiers.toByte()
        down[2] = usage.toByte()
        val okDown = send(REPORT_ID_KEYBOARD, down)
        try {
            Thread.sleep(20)
        } catch (_: InterruptedException) {
        }
        val okUp = send(REPORT_ID_KEYBOARD, ByteArray(8))
        return okDown && okUp
    }

    fun macro(name: String): Boolean {
        val spec = MACROS[name.lowercase()] ?: return false
        return pressKey(spec.first, spec.second)
    }

    /** 语义手势 → 蓝牙 HID 快捷键（Mac / Win 两套修饰键约定）。 */
    fun shortcut(name: String, mode: String): Boolean {
        val table = if (mode == "win") WIN_SHORTCUTS else MAC_SHORTCUTS
        val spec = table[name.lowercase()] ?: return false
        return pressKey(spec.first, spec.second)
    }
}
