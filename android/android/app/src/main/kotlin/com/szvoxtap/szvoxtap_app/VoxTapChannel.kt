package com.szvoxtap.szvoxtap_app

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.content.pm.PackageInfo
import android.content.pm.PackageManager
import android.os.Build
import android.os.SystemClock
import android.os.VibrationEffect
import android.os.Vibrator
import android.os.VibratorManager
import android.provider.Settings
import android.util.Log
import androidx.core.content.FileProvider
import io.flutter.plugin.common.BinaryMessenger
import io.flutter.plugin.common.EventChannel
import io.flutter.plugin.common.MethodCall
import io.flutter.plugin.common.MethodChannel
import org.json.JSONObject
import java.io.File
import java.security.MessageDigest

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
        private const val REQ_HID = 1003

        private const val TYPE_TEXT = 0x01
        private const val TYPE_AUDIO_OPUS = 0x02
        private const val TYPE_AUDIO_PCM = 0x03
        private const val TYPE_CTRL = 0x04
        private const val TYPE_MACRO = 0x05
        private const val TYPE_INPUT = 0x07  // 鼠标/键盘事件（HID 的 IP/USB 替代通道）

        private const val MODE_AUDIO_STREAM = 4
        private const val MODE_IME_TEXT = 1
        private const val MODE_IME_AUTO_SEND = 2
    }

    private val methodChannel = MethodChannel(messenger, METHOD_CHANNEL)
    private val eventChannel = EventChannel(messenger, EVENT_CHANNEL)

    /** 记住上次成功连接的连接码，App 重启后自动连回 */
    private val prefs by lazy {
        activity.getSharedPreferences("szvoxtap", android.content.Context.MODE_PRIVATE)
    }

    private var sink: EventChannel.EventSink? = null
    private var pendingRequest: PendingPerm? = null
    private val pendingQueue = ArrayDeque<PendingPerm>()
    private var permDispatching = false
    private var seqCounter = 0

    private class PendingPerm(
        val permissions: Array<String>,
        val requestCode: Int,
        val action: () -> Unit,
        val onDenied: () -> Unit,
    )

    private val ble = BlePeripheral(activity.applicationContext) { emit(it) }
    private val hid = HidPointer(activity.applicationContext) { emit(it) }
    private val tcpServer = TcpServer(activity.applicationContext) { emit(it) }
    // 媒体面：音频帧、飞鼠增量、光标回传。必须在 tcpClient 之前声明，
    // 下面 tcpClient 的事件回调会用到它。
    private val udp = UdpMedia { emit(it) }
    private val tcpClient = TcpClient { ev -> onTcpEvent(ev) }
    @Volatile private var discoveryPeers: List<Map<String, Any?>> = emptyList()
    private val discovery = LanDiscovery(activity.applicationContext) { peers ->
        discoveryPeers = peers
        emit(mapOf("type" to "discovery", "peers" to peers))
    }
    private var audio: AudioEncoder? = null
    private var mode = MODE_AUDIO_STREAM
    // 硬规则（写死）：默认网络模式（tcp），且不持久化蓝牙模式——
    // App 每次启动都不做任何蓝牙活动；只有用户在设置页显式点击「蓝牙 BLE」
    // 才进来，并且每次只做一次有界广播/一次性 HID 注册，不循环重试。
    private var transport = "tcp"  // "ble" | "tcp" | "tcp_server" | "tcp_client"
    private val bluetoothMode: Boolean get() = transport == "ble"
    /** 手机端当前输入模式：touchpad / airmouse / off，随输入包以 `m` 下发 */
    private var inputMode = "touchpad"

    init {
        methodChannel.setMethodCallHandler(this)
        eventChannel.setStreamHandler(this)
        // 设备身份：电脑端按这个 id 分别保存每台手机的配置（多设备接入）
        TcpClient.deviceId = ensureDeviceId()
        TcpClient.deviceName = listOf(Build.MANUFACTURER, Build.MODEL)
            .filter { it.isNotBlank() }
            .joinToString(" ")
            .take(32)
        discovery.start()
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
        audio?.stopNow()
        audio = null
        udp.stop()
        discovery.stop()
        ble.stop()
        tcpServer.stop()
        tcpClient.disconnect()
        hid.unregister()
        methodChannel.setMethodCallHandler(null)
        eventChannel.setStreamHandler(null)
    }

    /** 回到前台时补一次 TCP 连接（蓝牙模式下不自动重连 TCP） */
    fun ensureTcp() {
        if (bluetoothMode) return
        tcpClient.ensureConnected()
    }

    /** 离开蓝牙模式时彻底停止 BLE 广播与 HID 注册（停止看门狗/重连任务） */
    private fun stopBluetoothServices() {
        runCatching { ble.stop() }
        runCatching { hid.unregister() }
    }

    private fun bluetoothPermissionsGranted(): Boolean =
        blePermissions().all {
            activity.checkSelfPermission(it) == PackageManager.PERMISSION_GRANTED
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
        ble.isConnected -> "ble"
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
     * 把语义输入事件转成 HID 报告（仅蓝牙 HID 在线时有效）。
     */
    private fun tryHid(obj: JSONObject): Boolean {
        if (!hid.isReady) return false
        return when (obj.optString("k")) {
            "move" -> hid.move(obj.optInt("dx", 0), obj.optInt("dy", 0))
            "wheel" -> when {
                obj.has("n") -> hid.scroll(obj.optInt("n", 0))
                obj.has("h") -> hid.scrollHorizontal(obj.optInt("h", 0))
                // 平滑像素滚动交给 TCP/BLE 链路
                obj.has("px") || obj.has("py") -> false
                else -> hid.scroll(0)
            }
            "button" -> hid.button(obj.optString("b", "left"), obj.optBoolean("d", false))
            "macro" -> hid.macro(obj.optString("m", ""))
            "gesture" -> hid.shortcut(obj.optString("g", ""), obj.optString("mode", "win"))
            else -> false
        }
    }

    /**
     * 统一输入分发：蓝牙 HID 优先（零延迟、系统级），失败或不可用时按
     * TCP（媒体面/控制面）→ BLE GATT → HID 兜底的顺序尝试，避免任何一条
     * 链路"看起来在线但按键被静默丢弃"。
     */
    private fun dispatchInput(obj: JSONObject): Boolean {
        val kind = obj.optString("k")
        if (hid.isReady) {
            if (tryHid(obj)) {
                if (inputDiag++ % 20 == 1) Log.i(TAG, "输入(HID) k=$kind")
                return true
            }
        }
        val pkt = packPacket(TYPE_INPUT, obj.toString().toByteArray(Charsets.UTF_8))
        if (tcpReady()) {
            val ok = if (kind == "move") sendMedia(pkt) else sendViaTcp(pkt)
            if (ok) {
                if (inputDiag++ % 20 == 1) Log.i(TAG, "输入(TCP) k=$kind len=${pkt.size}")
                return true
            }
        }
        if (ble.isConnected) {
            val ok = ble.send(pkt)
            if (ok) {
                if (inputDiag++ % 20 == 1) Log.i(TAG, "输入(BLE) k=$kind len=${pkt.size}")
                return true
            }
        }
        if (!hid.isReady && tryHid(obj)) {
            return true
        }
        if (inputDiag++ % 20 == 1) {
            Log.w(
                TAG,
                "输入丢弃：无可用通道 k=$kind hidReady=${hid.isReady} tcp=${tcpReady()} ble=${ble.isConnected}",
            )
        }
        return false
    }

    private var inputDiag = 0

    // ---------------------------------------------------------------- 方法
    override fun onMethodCall(call: MethodCall, result: MethodChannel.Result) {
        when (call.method) {
            "ble.start" -> {
                // 非蓝牙模式硬闸门：绝不启动 GATT 服务/广播或注册 HID
                if (!bluetoothMode) {
                    result.success(null)
                } else {
                    val silent = call.argument<Boolean>("silent") == true
                    if (silent) {
                        // 硬规则：不再支持“静默保活”补广播；只能由用户显式点击开启
                        result.success(null)
                    } else {
                        withPermissions(
                            blePermissions(),
                            REQ_BLE,
                            onDenied = { result.success(null) },
                        ) {
                            // 只负责启动一次有界广播；HID 由 Dart 侧按用户开关
                            // 单独调用 hid.register（避免一次点击重复注册两次）
                            ble.start(requestEnable = true)
                            result.success(null)
                        }
                    }
                }
            }

            // 硬规则：不存在“后台自动注册/自动广播”的静默保活；
            // 这里只回报状态，绝不触发 BLE 广播或 HID 注册。
            "base.ensure" -> {
                result.success(bluetoothMode && bluetoothPermissionsGranted())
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
                val next = call.argument<String>("transport") ?: "tcp"
                if (next != "ble") {
                    // 离开蓝牙模式：先彻底停掉蓝牙广播/HID，再记录新传输模式
                    transport = next
                    stopBluetoothServices()
                } else {
                    transport = next
                }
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
                    if (transport == "ble") stopBluetoothServices()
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

            // 200ms pong 超时 / 手动刷新重连：立即关闭旧 socket 并快速补连
            "tcp.reconnect" -> {
                val reason = call.argument<String>("reason") ?: ""
                tcpClient.reconnect(reason)
                result.success(null)
            }

            // 局域网发现（参考 LocalSend）：启动/停止/立即刷新/取当前设备列表
            "discovery.start" -> result.success(discovery.start())
            "discovery.stop" -> { discovery.stop(); result.success(null) }
            "discovery.rescan" -> { discovery.rescan(); result.success(null) }
            "discovery.peers" -> result.success(ArrayList(discoveryPeers))

            "hid.register" -> {
                // 非蓝牙模式硬闸门：不管 Dart 还是设置页按钮，都不允许注册 HID
                if (!bluetoothMode) {
                    result.success(false)
                } else {
                    val silent = call.argument<Boolean>("silent") == true
                    if (silent) {
                        // 后台保活：未授权直接返回 false，绝不弹权限框（避免与相机权限请求冲突）
                        result.success(
                            if (bluetoothPermissionsGranted()) hid.register() else false
                        )
                    } else {
                        withPermissions(
                            blePermissions(),
                            REQ_HID,
                            onDenied = { result.success(false) },
                        ) {
                            result.success(hid.register())
                        }
                    }
                }
            }

            "hid.unregister" -> {
                hid.unregister()
                result.success(null)
            }

            // 手机端模式变化：原生记住它，输入包统一带 `m` 字段
            "input.mode" -> {
                inputMode = call.argument<String>("mode") ?: "touchpad"
                result.success(null)
            }

            "hid.move" -> {
                val dx = call.argument<Int>("dx") ?: 0
                val dy = call.argument<Int>("dy") ?: 0
                val obj = JSONObject().put("k", "move").put("dx", dx)
                    .put("dy", dy).put("m", inputMode)
                // 弱网缓存校验：指针帧序号 + 累计位移快照（老客户端没有这些字段）
                call.argument<Int>("ps")?.let { obj.put("ps", it) }
                call.argument<Int>("ax")?.let { obj.put("ax", it) }
                call.argument<Int>("ay")?.let { obj.put("ay", it) }
                dispatchInput(obj)
                result.success(null)
            }

            "hid.scroll" -> {
                val delta = call.argument<Int>("delta") ?: 0
                val horizontal = call.argument<Boolean>("horizontal") ?: false
                val obj = JSONObject().put("k", "wheel").put("m", inputMode)
                if (horizontal) obj.put("h", delta) else obj.put("n", delta)
                dispatchInput(obj)
                result.success(null)
            }

            // 平滑滚动：像素增量（浮点），交给电脑端按系统做像素级滚动
            "hid.scrollPixels" -> {
                val px = call.argument<Double>("px") ?: 0.0
                val py = call.argument<Double>("py") ?: 0.0
                dispatchInput(
                    JSONObject().put("k", "wheel").put("px", px).put("py", py)
                        .put("m", inputMode)
                )
                result.success(null)
            }

            // 触控板语义手势：TCP 下交给电脑端按实际系统翻译；
            // 蓝牙 HID 下按手机选择的 Mac/Win 模式发快捷键。
            "input.gesture" -> {
                val action = call.argument<String>("action") ?: ""
                val mode = call.argument<String>("mode") ?: "win"
                val sent = dispatchInput(
                    JSONObject().put("k", "gesture").put("g", action)
                        .put("mode", mode).put("m", inputMode)
                )
                result.success(sent)
            }

            "hid.button" -> {
                val btn = call.argument<String>("button") ?: "left"
                val down = call.argument<Boolean>("down") ?: false
                dispatchInput(JSONObject().put("k", "button").put("b", btn).put("d", down))
                result.success(null)
            }

            "hid.macro" -> {
                val macro = call.argument<String>("macro") ?: ""
                result.success(dispatchInput(JSONObject().put("k", "macro").put("m", macro)))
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

            "audio.start" -> startAudio(
                call.argument<Int>("mode") ?: MODE_AUDIO_STREAM,
                call.argument<Boolean>("alwaysOn") ?: false,
                result,
            )

            "audio.stop" -> {
                stopAudio()
                result.success(null)
            }

            "audio.always_on" -> {
                val on = call.argument<Boolean>("on") ?: false
                sendCtrl("voice_mode", JSONObject().put("always_on", on))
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

            // 用系统浏览器打开外部链接（关于页 GitHub 仓库），仅允许 http/https
            "open.url" -> {
                val url = call.argument<String>("url")?.trim().orEmpty()
                if (!url.startsWith("http://") && !url.startsWith("https://")) {
                    result.error("bad_args", "仅支持 http/https 链接", null)
                } else {
                    try {
                        val intent = Intent(Intent.ACTION_VIEW, android.net.Uri.parse(url))
                            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                        activity.startActivity(intent)
                        result.success(true)
                    } catch (e: Exception) {
                        result.error("open_failed", e.message ?: "无法打开链接", null)
                    }
                }
            }

            // 保活：连接期间挂前台服务 + 部分唤醒锁，避免息屏后链路被系统掐掉
            "keepalive.start" -> {
                result.success(KeepAliveService.start(activity))
            }

            "keepalive.stop" -> {
                KeepAliveService.stop(activity)
                result.success(true)
            }

            // 读取外部配置文件（正式版通过它打开 Debug 入口，无需重新打包）：
            // 依次查找应用外部私有目录与内部目录下的 config.json
            "config.read" -> {
                val files = listOfNotNull(
                    activity.getExternalFilesDir(null)?.let { java.io.File(it, "config.json") },
                    java.io.File(activity.filesDir, "config.json"),
                )
                val file = files.firstOrNull { it.isFile }
                result.success(
                    try {
                        file?.readText(Charsets.UTF_8) ?: ""
                    } catch (_: Exception) {
                        ""
                    }
                )
            }

            // 触控板触感反馈：按 Dart 侧传入的分段时长/幅度波形调用系统振动器
            "haptic" -> {
                val durations = (call.argument<List<*>>("durations") ?: emptyList<Any>())
                    .mapNotNull { (it as? Number)?.toLong() }
                val amplitudes = (call.argument<List<*>>("amplitudes") ?: emptyList<Any>())
                    .mapNotNull { (it as? Number)?.toInt() }
                result.success(doHaptic(durations, amplitudes))
            }

            // 应用更新：下载的 APK 存放在应用缓存目录，由系统安装器安装
            "update.cacheDir" -> {
                result.success(activity.cacheDir.absolutePath)
            }

            "update.install" -> {
                val path = call.argument<String>("path")?.trim().orEmpty()
                val file = File(path)
                if (path.isEmpty() || !file.isFile) {
                    result.error("bad_args", "安装包不存在", null)
                } else if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O &&
                    !activity.packageManager.canRequestPackageInstalls()
                ) {
                    // 未授予「安装未知应用」：跳到对应系统设置页，授权后返回再点安装
                    try {
                        val intent = Intent(
                            Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                            android.net.Uri.parse("package:" + activity.packageName),
                        ).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                        activity.startActivity(intent)
                    } catch (_: Exception) {
                    }
                    result.success("need_permission")
                } else if (!isSameSigner(file)) {
                    // GitHub Release 提供的是 CI 的 debug 签名包，与用户已安装的本地
                    // release 包（或另一台机器生成的 debug 包）证书不同，系统安装器会
                    // 直接拒绝覆盖安装。提前给出明确原因，避免「点了更新没任何反应」。
                    Log.w(TAG, "update.install: signature mismatch for ${file.name}")
                    result.success("signature_mismatch")
                } else {
                    try {
                        val uri = FileProvider.getUriForFile(
                            activity, activity.packageName + ".fileprovider", file)
                        val intent = Intent(Intent.ACTION_VIEW)
                            .setDataAndType(uri, "application/vnd.android.package-archive")
                            .addFlags(
                                Intent.FLAG_ACTIVITY_NEW_TASK or
                                    Intent.FLAG_GRANT_READ_URI_PERMISSION,
                            )
                        activity.startActivity(intent)
                        result.success("started")
                    } catch (e: Exception) {
                        result.error("install_failed", e.message ?: "无法启动安装器", null)
                    }
                }
            }

            else -> result.notImplemented()
        }
    }

    /** 取 APK 与当前应用的签名证书 SHA-256 摘要集合，用于覆盖安装前的兼容性判断。 */
    private fun signerDigests(info: PackageInfo?): Set<String> {
        val signers = info?.signingInfo?.apkContentsSigners ?: return emptySet()
        return signers.map { signature ->
            val digest = MessageDigest.getInstance("SHA-256").digest(signature.toByteArray())
            digest.joinToString("") { "%02x".format(it) }
        }.toSet()
    }

    /**
     * 待安装 APK 与当前应用是否同签名。读取失败时不阻断，交由系统安装器判断。
     */
    private fun isSameSigner(file: File): Boolean = try {
        val pm = activity.packageManager
        val flags = PackageManager.GET_SIGNING_CERTIFICATES
        val target = signerDigests(pm.getPackageArchiveInfo(file.absolutePath, flags))
        val current = signerDigests(pm.getPackageInfo(activity.packageName, flags))
        target.isNotEmpty() && target == current
    } catch (e: Exception) {
        Log.w(TAG, "update.install: cannot read signers, let installer decide: ${e.message}")
        true
    }

    /**
     * 触控板震动反馈。API 26+ 用 VibrationEffect 波形（幅度 0=静音间隔，
     * -1=系统默认幅度，1~255=指定强度）；低版本退回旧 vibrate。
     */
    private fun doHaptic(durations: List<Long>, amplitudes: List<Int>): Boolean {
        val timings = durations.filter { it > 0 }.toLongArray()
        if (timings.isEmpty()) return false
        return try {
            val vibrator: Vibrator? = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                val manager = activity.getSystemService(android.content.Context.VIBRATOR_MANAGER_SERVICE)
                    as? VibratorManager
                manager?.defaultVibrator
            } else {
                @Suppress("DEPRECATION")
                activity.getSystemService(android.content.Context.VIBRATOR_SERVICE) as? Vibrator
            }
            if (vibrator == null || !vibrator.hasVibrator()) return false
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                val amps = IntArray(timings.size) { i ->
                    val raw = amplitudes.getOrElse(i) { -1 }.coerceIn(-1, 255)
                    if (raw < 0) VibrationEffect.DEFAULT_AMPLITUDE else raw
                }
                val effect = if (timings.size == 1 && amps[0] == VibrationEffect.DEFAULT_AMPLITUDE) {
                    VibrationEffect.createOneShot(timings[0], VibrationEffect.DEFAULT_AMPLITUDE)
                } else {
                    VibrationEffect.createWaveform(timings, amps, -1)
                }
                vibrator.vibrate(effect)
            } else {
                @Suppress("DEPRECATION")
                vibrator.vibrate(timings, -1)
            }
            true
        } catch (e: Throwable) {
            Log.w(TAG, "震动反馈失败: ${e.message}")
            false
        }
    }

    private fun startAudio(
        requestedMode: Int,
        alwaysOn: Boolean,
        result: MethodChannel.Result,
    ) {
        mode = requestedMode
        if (mode != MODE_AUDIO_STREAM) {
            // 模式 1 / 模式 2 是手机输入法出字模式（手动 / 自动发送），不走采集上传；
            // 这里若被五指语音等入口触发录音，提示用户去输入框用输入法语音，而不是报错。
            val msg = if (mode == MODE_IME_TEXT || mode == MODE_IME_AUTO_SEND) {
                "当前是手机输入法出字模式：请点输入框唤起手机输入法，用输入法的语音键说话"
            } else {
                "模式 $mode 尚未实现，请在设置里使用模式 4"
            }
            emit(
                mapOf(
                    "type" to "audio",
                    "event" to "error",
                    "message" to msg,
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
        withPermissions(
            arrayOf(Manifest.permission.RECORD_AUDIO),
            REQ_AUDIO,
            onDenied = { result.success(false) },
        ) {
            var replied = false
            try {
                // 先停掉可能残留的旧录音，避免两个 AudioRecord / 前台服务叠加。
                audio?.stopNow()
                audio = null
                sendCtrl("rec_start", JSONObject().put("always_on", alwaysOn))
                // 本次录音已发出的音频帧数：每秒向电脑端报一次，供状态灯区分
                // 「已发帧」与「已收帧」（差值就是丢掉的帧）。
                var audioSent = 0
                var lastStatAt = 0L
                val encoder = AudioEncoder(
                    bruteMode = bruteMode,
                    onFrame = { frame, isOpus ->
                        try {
                            audioSent++
                            val nowAt = SystemClock.elapsedRealtime()
                            if (nowAt - lastStatAt >= 1000L) {
                                lastStatAt = nowAt
                                sendCtrl("audio_stat", JSONObject().put("sent", audioSent))
                            }
                            val type = if (bruteMode) TYPE_AUDIO_PCM else if (isOpus) TYPE_AUDIO_OPUS else TYPE_AUDIO_PCM
                            val pkt = packPacket(type, frame)
                            if (!sendMedia(pkt)) ble.send(pkt)
                        } catch (t: Throwable) {
                            Log.w(TAG, "audio frame send failed: $t")
                        }
                    },
                    onEvent = { emit(it) },
                )
                audio = encoder
                val started = try {
                    encoder.start()
                } catch (t: Throwable) {
                    Log.e(TAG, "AudioEncoder.start failed", t)
                    false
                }
                if (started) {
                    runCatching { VoiceForegroundService.start(activity) }
                } else {
                    audio = null
                    runCatching { encoder.stop() }
                }
                result.success(started)
                replied = true
            } catch (t: Throwable) {
                Log.e(TAG, "startAudio failed", t)
                audio = null
                runCatching { VoiceForegroundService.stop(activity) }
                emit(
                    mapOf(
                        "type" to "audio",
                        "event" to "error",
                        "message" to "录音启动失败：${t.message ?: "未知错误"}",
                    )
                )
                if (!replied) result.success(false)
            }
        }
    }

    private fun stopAudio() {
        // stop() 在有人声时会进入约 200ms 尾音宽限期，采集线程在宽限期内
        // 继续把尾音帧推给电脑端；stop() 返回后再发 rec_stop 通知收尾，
        // 保证「尾音帧在前、停止识别信号在后」的时序。
        runCatching { audio?.stop() }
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

    private fun sendCtrl(cmd: String, extra: JSONObject? = null) {
        val body = JSONObject().put("cmd", cmd)
        if (extra != null) {
            for (key in extra.keys()) {
                body.put(key, extra.get(key))
            }
        }
        val json = body.toString().toByteArray()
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

    private fun withPermissions(
        permissions: Array<String>,
        requestCode: Int,
        onDenied: () -> Unit = {},
        action: () -> Unit,
    ) {
        val missing = permissions.filter {
            activity.checkSelfPermission(it) != PackageManager.PERMISSION_GRANTED
        }
        if (missing.isEmpty()) {
            action()
            return
        }
        // 串行排队申请权限：多个请求同时到达时依次执行，不互相取消/误判拒绝
        pendingQueue.addLast(
            PendingPerm(missing.toTypedArray(), requestCode, action, onDenied)
        )
        requestNextPermission()
    }

    private fun requestNextPermission() {
        if (pendingRequest != null || permDispatching) return
        while (pendingQueue.isNotEmpty()) {
            val req = pendingQueue.removeFirst()
            val stillMissing = req.permissions.filter {
                activity.checkSelfPermission(it) != PackageManager.PERMISSION_GRANTED
            }
            if (stillMissing.isEmpty()) {
                req.action()
                continue
            }
            pendingRequest = req
            activity.requestPermissions(stillMissing.toTypedArray(), req.requestCode)
            return
        }
    }

    fun onPermissionsResult(requestCode: Int, grantResults: IntArray) {
        val req = pendingRequest
        // 不是本 Channel 当前等待的权限请求（例如 mobile_scanner 的相机权限），
        // 直接忽略，不能清掉我们的 pendingRequest。
        if (req == null || req.requestCode != requestCode) return
        pendingRequest = null
        val granted = grantResults.isNotEmpty() && grantResults.all {
            it == PackageManager.PERMISSION_GRANTED
        }
        permDispatching = true
        try {
            if (granted) {
                req.action()
            } else {
                req.onDenied()
                val type = when (requestCode) {
                    REQ_AUDIO -> "audio"
                    REQ_HID -> "hid"
                    else -> "ble"
                }
                emit(
                    mapOf(
                        "type" to type,
                        "state" to "error",
                        "event" to "error",
                        "message" to "权限被拒绝，请在系统设置里允许蓝牙与麦克风",
                    )
                )
            }
        } finally {
            permDispatching = false
        }
        requestNextPermission()
    }
}
