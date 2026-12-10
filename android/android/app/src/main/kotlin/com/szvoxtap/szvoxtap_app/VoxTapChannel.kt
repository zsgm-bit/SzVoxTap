package com.szvoxtap.szvoxtap_app

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.provider.Settings
import android.util.Log
import io.flutter.plugin.common.BinaryMessenger
import io.flutter.plugin.common.EventChannel
import io.flutter.plugin.common.MethodCall
import io.flutter.plugin.common.MethodChannel
import org.json.JSONObject

/**
 * Dart 与原生之间的唯一门面：BLE / HID / 音频 / 权限 / 控制包。
 */
class VoxTapChannel(
    private val activity: Activity,
    messenger: BinaryMessenger,
) : MethodChannel.MethodCallHandler, EventChannel.StreamHandler {

    companion object {
        private const val TAG = "VoxTap"
        private const val METHOD_CHANNEL = "szvoxtap/native"
        private const val EVENT_CHANNEL = "szvoxtap/events"
        private const val REQ_BLE = 1001
        private const val REQ_AUDIO = 1002

        private const val TYPE_TEXT = 0x01
        private const val TYPE_AUDIO_OPUS = 0x02
        private const val TYPE_AUDIO_PCM = 0x03
        private const val TYPE_CTRL = 0x04
        private const val TYPE_MACRO = 0x05
        private const val TYPE_INPUT = 0x07  // 鼠标/键盘事件（HID 的 IP/USB 替代通道）

        private const val MODE_AUDIO_STREAM = 3
    }

    private val methodChannel = MethodChannel(messenger, METHOD_CHANNEL)
    private val eventChannel = EventChannel(messenger, EVENT_CHANNEL)

    /** 记住上次成功连接的连接码，App 重启后自动连回 */
    private val prefs by lazy {
        activity.getSharedPreferences("szvoxtap", android.content.Context.MODE_PRIVATE)
    }

    private var sink: EventChannel.EventSink? = null
    private var pendingAction: (() -> Unit)? = null
    private var seqCounter = 0

    private val ble = BlePeripheral(activity.applicationContext) { emit(it) }
    private val hid = HidPointer(activity.applicationContext) { emit(it) }
    private val tcpServer = TcpServer(activity.applicationContext) { emit(it) }
    // 媒体面：音频帧、飞鼠增量、光标回传。必须在 tcpClient 之前声明，
    // 下面 tcpClient 的事件回调会用到它。
    private val udp = UdpMedia { emit(it) }
    private val tcpClient = TcpClient { ev -> onTcpEvent(ev) }
    private var audio: AudioEncoder? = null
    private var mode = MODE_AUDIO_STREAM
    private var transport = "ble"  // "ble" | "tcp_server" | "tcp_client"

    init {
        methodChannel.setMethodCallHandler(this)
        eventChannel.setStreamHandler(this)
        // 网络链路通着的时候，别让蓝牙 HID 的重连去抢主线程
        hid.networkLinkUp = { tcpReady() }
        // 设备身份：电脑端按这个 id 分别保存每台手机的配置（多设备接入）
        TcpClient.deviceId = ensureDeviceId()
        TcpClient.deviceName = listOf(Build.MANUFACTURER, Build.MODEL)
            .filter { it.isNotBlank() }
            .joinToString(" ")
            .take(32)
    }

    /** 稳定的设备 id：首次生成后一直复用，卸载重装才会换 */
    private fun ensureDeviceId(): String {
        prefs.getString("device_id", null)?.takeIf { it.isNotBlank() }?.let {
            return it
        }
        val id = java.util.UUID.randomUUID().toString().replace("-", "").take(16)
        prefs.edit().putString("device_id", id).apply()
        return id
    }

    // ---------------------------------------------------------------- 事件
    override fun onListen(arguments: Any?, events: EventChannel.EventSink?) {
        sink = events
    }

    override fun onCancel(arguments: Any?) {
        sink = null
    }

    private fun emit(event: Map<String, Any?>) {
        activity.runOnUiThread { sink?.success(event) }
    }

    /**
     * TCP 事件先过一遍媒体面：`{"cmd":"udp"}` 是电脑端发来的会话号，
     * 收到就开 UDP 通道并把它吃掉（Dart 侧不需要知道这件事）。
     * 其余事件原样下发给 Dart。
     */
    private fun onTcpEvent(ev: Map<String, Any?>) {
        val state = ev["state"] as? String
        if (ev["type"] == "tcp") {
            val ctrl = ev["ctrl"] as? String
            if (ctrl != null) {
                udp.lastHost = tcpClient.host
                // usb 模式靠 adb reverse，它只转发 TCP，UDP 必然不通
                if (tcpClient.mode != "usb" && udp.handleCtrl(ctrl)) return
            }
        }
        if (state == "disconnected" || state == "stopped") udp.stop()
        emit(ev)
    }

    fun dispose() {
        audio?.stop()
        audio = null
        udp.stop()
        ble.stop()
        tcpServer.stop()
        tcpClient.disconnect()
        hid.unregister()
        methodChannel.setMethodCallHandler(null)
        eventChannel.setStreamHandler(null)
    }

    /** 回到前台时补一次 TCP 连接（系统会在后台掐断长连接） */
    fun ensureTcp() {
        tcpClient.ensureConnected()
    }

    // ---------------------------------------------------------------- 输入通道
    // HID 不再绑定蓝牙：蓝牙 HID / IP 直连 / USB 网络（同为 TCP）任一可用即可。
    // 注意：这里看的是"当前真实连接状态"，不能用一次性的 transport 标志，
    // 否则断线重连期间输入全部落到蓝牙分支上，表现就是"按了没反应"。
    private fun tcpReady(): Boolean = tcpClient.isConnected() || tcpServer.connected

    /** 当前实际生效的输入通道 */
    private fun inputChannel(): String = when {
        hid.isReady -> "bt"
        tcpReady() -> "tcp"
        else -> "none"
    }

    /** 走当前可用的 TCP 链路发一个包；都不可用返回 false */
    private fun sendViaTcp(pkt: ByteArray): Boolean = when {
        tcpClient.isConnected() -> tcpClient.sendPacket(pkt)
        tcpServer.connected -> tcpServer.sendPacket(pkt)
        else -> false
    }

    /**
     * 媒体包优先走 UDP，没打通就回落 TCP。
     *
     * 只给「新包覆盖旧包」的数据用：音频帧、飞鼠增量、光标坐标。
     * 按键的 down/up、宏、配置必须走 [sendViaTcp]——丢一个 up 键就卡住。
     */
    private fun sendMedia(pkt: ByteArray): Boolean {
        if (udp.isReady() && udp.send(pkt)) return true
        return sendViaTcp(pkt)
    }

    /**
     * 尝试通过网络发送输入事件。
     * 返回 true = 已发出；false = 应回退到蓝牙 HID。
     */
    private fun sendInput(obj: JSONObject): Boolean {
        if (hid.isReady) return false  // 蓝牙 HID 在线时优先（系统级、零延迟）
        if (!tcpReady()) {
            if (inputDiag++ % 20 == 1) {
                Log.w(TAG, "输入丢弃：无可用通道 k=${obj.optString("k")}")
            }
            return false
        }
        val pkt = packPacket(TYPE_INPUT, obj.toString().toByteArray(Charsets.UTF_8))
        // 鼠标移动是高频增量，走媒体面；按键/滚轮/宏要可靠，留在控制面
        val kind = obj.optString("k")
        val ok = if (kind == "move") sendMedia(pkt) else sendViaTcp(pkt)
        if (inputDiag++ % 20 == 1) {
            Log.i(TAG, "输入 k=${obj.optString("k")} 入队=$ok len=${pkt.size}")
        }
        return ok
    }

    private var inputDiag = 0

    // ---------------------------------------------------------------- 方法
    override fun onMethodCall(call: MethodCall, result: MethodChannel.Result) {
        when (call.method) {
            "ble.start" -> withPermissions(blePermissions(), REQ_BLE) {
                ble.start()
                result.success(null)
            }

            "ble.stop" -> {
                ble.stop()
                result.success(null)
            }

            "ble.send" -> {
                val data = call.argument<ByteArray>("data")
                if (data == null) {
                    result.error("bad_args", "缺少 data", null)
                } else {
                    result.success(ble.send(data))
                }
            }

            "transport.select" -> {
                transport = call.argument<String>("transport") ?: "ble"
                Log.i(TAG, "transport=$transport")
                result.success(null)
            }

            "tcp.start" -> {
                val port = call.argument<Int>("port") ?: 5005
                result.success(tcpServer.start(port = port))
            }

            "tcp.stop" -> {
                tcpServer.stop()
                tcpClient.disconnect()
                result.success(null)
            }

            "tcp.connected" -> {
                val s = tcpServer.connected
                val c = tcpClient.isConnected()
                result.success(s || c)
            }

            // 电脑端 Server 模式：手机当 Client 连接
            "tcp.connectCode" -> {
                val code = call.argument<String>("code") ?: ""
                val started = tcpClient.connect(code)
                if (started) {
                    transport = "tcp_client"
                    prefs.edit().putString("last_code", code).apply()
                }
                result.success(started)
            }

            // 上次成功连接的连接码（空串=没有）
            "tcp.lastCode" -> result.success(prefs.getString("last_code", "") ?: "")

            "tcp.forgetCode" -> {
                prefs.edit().remove("last_code").apply()
                result.success(null)
            }

            "hid.register" -> result.success(hid.register())

            "hid.unregister" -> {
                hid.unregister()
                result.success(null)
            }

            "hid.move" -> {
                val dx = call.argument<Int>("dx") ?: 0
                val dy = call.argument<Int>("dy") ?: 0
                if (!sendInput(JSONObject().put("k", "move").put("dx", dx).put("dy", dy))) {
                    hid.move(dx, dy)
                }
                result.success(null)
            }

            "hid.scroll" -> {
                val delta = call.argument<Int>("delta") ?: 0
                if (!sendInput(JSONObject().put("k", "wheel").put("n", delta))) {
                    hid.scroll(delta)
                }
                result.success(null)
            }

            "hid.button" -> {
                val btn = call.argument<String>("button") ?: "left"
                val down = call.argument<Boolean>("down") ?: false
                if (!sendInput(JSONObject().put("k", "button").put("b", btn).put("d", down))) {
                    hid.button(btn, down)
                }
                result.success(null)
            }

            "hid.macro" -> {
                val macro = call.argument<String>("macro") ?: ""
                if (sendInput(JSONObject().put("k", "macro").put("m", macro))) {
                    result.success(true)
                } else {
                    result.success(hid.macro(macro))
                }
            }

            // 当前输入通道：bt（蓝牙 HID）/ tcp（IP 直连、USB 网络）/ none
            "input.channel" -> result.success(inputChannel())

            // 任意 CTRL 控制指令（光标回传/回中、飞鼠参数查询等）。
            // 走当前 TCP 链路，纯蓝牙 HID 时无回传能力，直接返回 false。
            "ctrl.send" -> {
                val json = call.argument<String>("json") ?: ""
                if (json.isEmpty()) {
                    result.success(false)
                } else {
                    val pkt = packPacket(TYPE_CTRL, json.toByteArray(Charsets.UTF_8))
                    result.success(sendViaTcp(pkt) || ble.send(pkt))
                }
            }

            // 文字发送：走当前传输层（TCP 优先，其次 BLE），电脑端注入到光标处
            "text.send" -> {
                val text = call.argument<String>("text") ?: ""
                if (text.isBlank()) {
                    result.success(false)
                } else {
                    val pkt = packPacket(TYPE_TEXT, text.toByteArray(Charsets.UTF_8))
                    val ok = sendViaTcp(pkt) || ble.send(pkt)
                    result.success(ok)
                }
            }

            "audio.start" -> startAudio(call.argument<Int>("mode") ?: MODE_AUDIO_STREAM, result)

            "audio.stop" -> {
                stopAudio()
                result.success(null)
            }

            "mode.set" -> {
                mode = call.argument<Int>("mode") ?: MODE_AUDIO_STREAM
                result.success(null)
            }

            "system.bluetooth" -> {
                val intent = Intent(Settings.ACTION_BLUETOOTH_SETTINGS)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                activity.startActivity(intent)
                result.success(null)
            }

            // 保活：连接期间挂前台服务 + 部分唤醒锁，避免息屏后链路被系统掐掉
            "keepalive.start" -> {
                result.success(KeepAliveService.start(activity))
            }

            "keepalive.stop" -> {
                KeepAliveService.stop(activity)
                result.success(true)
            }

            else -> result.notImplemented()
        }
    }

    private fun startAudio(requestedMode: Int, result: MethodChannel.Result) {
        mode = requestedMode
        if (mode != MODE_AUDIO_STREAM) {
            emit(
                mapOf(
                    "type" to "audio",
                    "event" to "error",
                    "message" to "模式 $mode 尚未实现，请在设置里使用模式 3",
                )
            )
            result.success(false)
            return
        }
        // TCP 传输（server 或 client）默认局域网暴力模式：直接发 PCM，跳过 Opus 编码
        // 只有纯 BLE 或 mode=internet 才走 Opus
        val isTcp = tcpReady() || transport == "tcp_server" || transport == "tcp_client"
        val isLanMode = when {
            tcpServer.connected -> tcpServer.mode == TcpServer.Mode.LAN_BRUTE
            transport == "tcp_client" || transport == "tcp_server" ->
                (tcpClient.mode != "internet")  // lan / usb 都走直连
            else -> true  // BLE 始终认为是局域网
        }
        val bruteMode = isTcp && isLanMode
        withPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), REQ_AUDIO) {
            sendCtrl("rec_start")
            val encoder = AudioEncoder(
                bruteMode = bruteMode,
                onFrame = { frame, isOpus ->
                    val type = if (bruteMode) TYPE_AUDIO_PCM else if (isOpus) TYPE_AUDIO_OPUS else TYPE_AUDIO_PCM
                    val pkt = packPacket(type, frame)
                    if (!sendMedia(pkt)) ble.send(pkt)
                },
                onEvent = { emit(it) },
            )
            audio = encoder
            val started = encoder.start()
            if (started) {
                runCatching { VoiceForegroundService.start(activity) }
            }
            result.success(started)
        }
    }

    private fun stopAudio() {
        audio?.stop()
        audio = null
        sendCtrl("rec_stop")
        runCatching { VoiceForegroundService.stop(activity) }
    }

    // ---------------------------------------------------------------- 协议
    private fun nextSeq(): Int {
        seqCounter = (seqCounter + 1) and 0xFFFF
        return seqCounter
    }

    private fun packPacket(type: Int, payload: ByteArray): ByteArray {
        val size = 8 + payload.size
        val out = ByteArray(size)
        out[0] = 'V'.code.toByte()
        out[1] = 'X'.code.toByte()
        out[2] = 1
        out[3] = type.toByte()
        val seq = nextSeq()
        out[4] = (seq and 0xFF).toByte()
        out[5] = ((seq shr 8) and 0xFF).toByte()
        out[6] = (payload.size and 0xFF).toByte()
        out[7] = ((payload.size shr 8) and 0xFF).toByte()
        System.arraycopy(payload, 0, out, 8, payload.size)
        return out
    }

    private fun sendCtrl(cmd: String) {
        val json = JSONObject().put("cmd", cmd).toString().toByteArray()
        Log.i(TAG, "ctrl $cmd")
        // 不能只走 BLE：IP/USB 直连时蓝牙根本没连，rec_start 发不出去，
        // 电脑端就不会开识别会话，表现就是"按了说话没反应"
        val pkt = packPacket(TYPE_CTRL, json)
        if (!sendViaTcp(pkt)) ble.send(pkt)
    }

    // ---------------------------------------------------------------- 权限
    private fun blePermissions(): Array<String> {
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            arrayOf(
                Manifest.permission.BLUETOOTH_ADVERTISE,
                Manifest.permission.BLUETOOTH_CONNECT,
                Manifest.permission.BLUETOOTH_SCAN,
            )
        } else {
            arrayOf(Manifest.permission.ACCESS_FINE_LOCATION)
        }
    }

    private fun withPermissions(permissions: Array<String>, requestCode: Int, action: () -> Unit) {
        val missing = permissions.filter {
            activity.checkSelfPermission(it) != PackageManager.PERMISSION_GRANTED
        }
        if (missing.isEmpty()) {
            action()
            return
        }
        pendingAction = action
        activity.requestPermissions(missing.toTypedArray(), requestCode)
    }

    fun onPermissionsResult(requestCode: Int, grantResults: IntArray) {
        val granted = grantResults.isNotEmpty() && grantResults.all {
            it == PackageManager.PERMISSION_GRANTED
        }
        val action = pendingAction
        pendingAction = null
        if (granted && action != null) {
            action()
        } else {
            emit(
                mapOf(
                    "type" to if (requestCode == REQ_AUDIO) "audio" else "ble",
                    "state" to "error",
                    "event" to "error",
                    "message" to "权限被拒绝，请在系统设置里允许蓝牙与麦克风",
                )
            )
        }
    }
}
