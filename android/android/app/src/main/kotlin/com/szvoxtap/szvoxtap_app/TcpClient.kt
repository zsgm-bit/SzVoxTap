package com.szvoxtap.szvoxtap_app

import android.util.Log
import java.io.DataInputStream
import java.io.DataOutputStream
import java.io.PushbackInputStream
import java.net.InetSocketAddress
import java.net.Socket
import java.net.SocketTimeoutException
import java.net.URI
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger

/** 连接码解析结果 */
data class ConnectionInfo(
    val host: String, val port: Int, val uuid: String, val mode: String,
    val token: String = "",
)

/**
 * 手机端 TCP Client：连接电脑端 szVoxTap Server。
 *
 * 连接码格式：szvoxtap://connect?host=<IP>&port=<PORT>&uuid=<UUID>&mode=lan|usb|internet
 *
 * 连接管理只有一条工作线程：同一时刻最多存在一条 socket。
 * （之前每条失败分支各自起一个重连任务，两条链互相 closeCurrent()，
 *   导致 4~6 秒一次"连上—被踢—重连"的抖动，输入/语音全废。）
 */
class TcpClient(
    private val onEvent: (Map<String, Any?>) -> Unit,
) {
    companion object {
        private const val TAG = "VoxTap"

        /**
         * 设备身份：多设备接入时电脑端按 id 分别保存配置。
         * 由 VoxTapChannel 在启动时写入（稳定的随机 id + 机型名）。
         */
        @Volatile var deviceId: String = ""
        @Volatile var deviceName: String = ""

        /** 解析 szvoxtap://connect?host=...&port=...&uuid=...&mode=lan|usb|internet */
        fun parseConnectionCode(code: String): ConnectionInfo? {
            return try {
                val uri = URI(code)
                // 兼容两种格式：
                //   szvoxtap://connect?host=...&port=...   （App 内扫码 / 手动粘贴）
                //   http://<ip>:<port>/pair?host=...&port=... （系统相机扫码）
                if (uri.scheme != "szvoxtap" && uri.scheme != "http") return null
                val query = uri.query ?: return null
                val params = query.split("&").associate {
                    val idx = it.indexOf('=')
                    if (idx < 0) it to "" else it.substring(0, idx) to it.substring(idx + 1)
                }
                val host = params["host"] ?: return null
                val port = (params["port"] ?: "5005").toIntOrNull() ?: 5005
                val uuid = params["uuid"] ?: "szvoxtap-lan-2026"
                val mode = params["mode"] ?: "lan"
                val token = params["token"] ?: ""
                ConnectionInfo(host, port, uuid, mode, token)
            } catch (_: Exception) {
                null
            }
        }
    }

    @Volatile private var socket: Socket? = null
    @Volatile private var out: DataOutputStream? = null
    private val connected = AtomicBoolean(false)

    /** 唯一的发送线程：所有写包串行化，避免主线程网络 I/O 与交错写 */
    private val sender = Executors.newSingleThreadExecutor()
    private val writeLock = Any()
    private val backlog = AtomicInteger(0)

    /** 唯一的连接/重连工作线程 */
    private val worker = Executors.newSingleThreadExecutor()
    private val busy = AtomicBoolean(false)
    @Volatile private var wake = false

    /** 连接代号：每次新建连接 +1 */
    private val gen = AtomicInteger(0)

    var mode: String = "lan"
        private set
    var host: String = ""
        private set
    var port: Int = 5005
        private set

    /** 用户期望保持连接（连接码 / 自动重连置 true） */
    @Volatile private var wantConnected = false
    @Volatile private var retryDelayMs = 600L
    @Volatile private var lastInfo: ConnectionInfo? = null

    fun isConnected(): Boolean = connected.get()

    // ---------------------------------------------------------------- 对外
    fun connect(connectionCode: String): Boolean {
        val parsed = parseConnectionCode(connectionCode)
        if (parsed == null) {
            Log.e(TAG, "连接码解析失败: $connectionCode")
            onEvent(mapOf("type" to "tcp", "state" to "error",
                "message" to "连接码格式错误，应该是 szvoxtap://connect?host=...&port=...&uuid=..."))
            return false
        }
        start(parsed)
        return true
    }

    fun connect(host: String, port: Int, token: String = ""): Boolean {
        start(ConnectionInfo(host, port, "szvoxtap-lan-2026", "lan", token))
        return true
    }

    fun disconnect() {
        wantConnected = false
        lastInfo = null
        gen.incrementAndGet()
        closeCurrent()
        onEvent(mapOf("type" to "tcp", "state" to "stopped"))
    }

    /** 回到前台/刚启动时调用：期望连接但当前断开 → 立刻重试 */
    fun ensureConnected() {
        val info = lastInfo ?: return
        if (!wantConnected || connected.get()) return
        Log.i(TAG, "TCP Client 立即补连 ${info.host}:${info.port}")
        retryDelayMs = 600L
        wake = true
        ensureLoop()
    }

    /**
     * 强制立即重连：关闭当前 socket 并唤醒唯一的重连循环（不等待退避）。
     * 用于 200ms pong 超时、手动刷新重连、切换电脑等场景。
     */
    fun reconnect(reason: String = "") {
        val wasConnected = connected.get()
        wantConnected = true
        gen.incrementAndGet()
        closeCurrent()
        retryDelayMs = 600L
        wake = true
        if (wasConnected) {
            onEvent(mapOf(
                "type" to "tcp", "state" to "disconnected",
                "reason" to reason.ifEmpty { "重连中" }))
        }
        ensureLoop()
    }

    /**
     * 发送一个 VX 包（异步）。
     *
     * 必须异步：手势/按键的回调跑在 Android 主线程，直接 write 会抛
     * NetworkOnMainThreadException，连接随即被我们自己关掉，
     * 表现就是"一碰屏幕就掉线、所有按键都没反应"。
     * 用单线程串行发送，顺序与调用顺序一致（音频帧不会乱序）。
     */
    fun sendPacket(packet: ByteArray): Boolean {
        if (!connected.get()) return false
        if (backlog.get() > 240) return false   // 链路卡住时不要无限堆积
        backlog.incrementAndGet()
        sender.execute {
            try {
                writeNow(packet)
            } finally {
                backlog.decrementAndGet()
            }
        }
        return true
    }

    private fun writeNow(packet: ByteArray) {
        synchronized(writeLock) {
            val o = out ?: return
            try {
                o.write(packet)
                o.flush()
            } catch (e: Exception) {
                Log.w(TAG, "TCP Client 发送失败: ${e.javaClass.simpleName} / ${e.message}")
                // 关掉后读循环会感知，由唯一的重连循环负责恢复
                closeCurrentLocked()
            }
        }
    }

    // ---------------------------------------------------------------- 内部
    private fun start(info: ConnectionInfo) {
        wantConnected = true
        lastInfo = info
        retryDelayMs = 600L
        wake = true
        ensureLoop()
    }

    private fun ensureLoop() {
        if (!busy.compareAndSet(false, true)) return
        worker.submit { loop() }
    }

    /** 单线程循环：连上 → 阻塞在读循环 → 断开后按退避重连 */
    private fun loop() {
        try {
            while (wantConnected) {
                val info = lastInfo ?: break
                wake = false
                val everConnected = connectOnce(info)
                if (!wantConnected) break
                if (everConnected) retryDelayMs = 600L
                // 信号弱时积极重连：连上过只等 250ms，未连上最多退避到 3s
                val delay = if (everConnected) 250L else retryDelayMs
                if (!everConnected) retryDelayMs = (retryDelayMs * 2).coerceAtMost(3_000L)
                sleepUnlessWoken(delay)
            }
        } finally {
            busy.set(false)
        }
    }

    private fun sleepUnlessWoken(ms: Long) {
        val endAt = System.currentTimeMillis() + ms
        while (wantConnected) {
            if (wake) {
                wake = false
                return
            }
            val left = endAt - System.currentTimeMillis()
            if (left <= 0) return
            try {
                Thread.sleep(minOf(left, 120L))
            } catch (_: InterruptedException) {
                return
            }
        }
    }

    /** 建立一条连接并读到断开为止；返回 true 表示这次确实连上过 */
    private fun connectOnce(info: ConnectionInfo): Boolean {
        val myGen = gen.incrementAndGet()
        closeCurrent()
        var everConnected = false
        var s: Socket? = null
        try {
            mode = info.mode
            host = info.host
            port = info.port
            Log.i(TAG, "TCP Client 连接 ${info.host}:${info.port} mode=${info.mode}")
            s = Socket()
            s.tcpNoDelay = true
            s.keepAlive = true
            s.connect(InetSocketAddress(info.host, info.port), 8000)
            if (gen.get() != myGen || !wantConnected) {
                try { s.close() } catch (_: Exception) {}
                return everConnected
            }
            val rawIn = PushbackInputStream(s.getInputStream(), 256)
            val o = DataOutputStream(s.getOutputStream())
            val i = DataInputStream(rawIn)
            synchronized(writeLock) {
                socket = s
                out = o
            }

            // 握手：等电脑发 "OK"，再回传一行随机 token（P0-1）
            var authFailed = false
            var blocked = false
            try {
                s.soTimeout = 5000
                val greeting = ByteArray(2)
                i.readFully(greeting)
                if (String(greeting, Charsets.US_ASCII) != "OK") authFailed = true
                s.soTimeout = 0
            } catch (e: Exception) {
                Log.w(TAG, "握手 OK 超时（继续）: ${e.message}")
                try { s.soTimeout = 0 } catch (_: Exception) {}
            }

            if (!authFailed) {
                if (info.token.isEmpty()) Log.w(TAG, "连接码缺少 token，电脑端会拒绝")
                // 鉴权行：token|deviceId|设备名。带设备身份，电脑端才能按设备存配置。
                val authLine = buildString {
                    append(info.token)
                    if (deviceId.isNotEmpty()) {
                        append('|').append(deviceId)
                        append('|').append(deviceName.ifEmpty { "手机" })
                        // 第 4 段是能力标记：电脑端看到 udp 才会下发媒体面会话号。
                        // 老版本 App 不带这一段，电脑端就完全不发，避免它被多出来的
                        // 一行 JSON 打乱读循环。
                        append("|udp")
                    }
                    append('\n')
                }
                o.write(authLine.toByteArray(Charsets.UTF_8))
                o.flush()
                // 服务端只在拒绝时回 ERR auth；正常时不回包，不能把下发配置吞掉
                try {
                    s.soTimeout = 250
                    val probe = ByteArray(16)
                    val n = i.read(probe)
                    if (n > 0) {
                        rawIn.unread(probe, 0, n)
                        val err = String(probe, 0, n, Charsets.US_ASCII)
                        if (err.startsWith("ERR")) {
                            authFailed = true
                            blocked = err.startsWith("ERR blocked")
                        }
                    }
                } catch (_: SocketTimeoutException) {
                    // 正常：通过鉴权
                } finally {
                    try { s.soTimeout = 0 } catch (_: Exception) {}
                }
            }
            if (authFailed) {
                // token 过期/错误就停止重试，否则会每 30s 再被拒一次
                wantConnected = false
                lastInfo = null
                onEvent(mapOf("type" to "tcp", "state" to "error",
                    "message" to if (blocked)
                        "电脑端已禁用或拉黑此设备，请联系电脑端管理员解除"
                    else "配对码校验失败，请重新扫描电脑上的二维码"))
                throw IllegalStateException("TCP token auth rejected")
            }

            // 只有互联网模式才发 UUID 校验；局域网/USB 直接开始发包
            if (info.mode == "internet") {
                o.writeUTF(info.uuid)
                o.flush()
            }

            connected.set(true)
            everConnected = true
            retryDelayMs = 600L
            Log.i(TAG, "TCP Client 已连接 ${info.host}:${info.port}")
            onEvent(mapOf(
                "type" to "tcp", "state" to "connected",
                "address" to "${info.host}:${info.port}",
                "host" to info.host, "port" to info.port,
                "mode" to info.mode,
            ))
            readLoop(myGen, i)
        } catch (e: Exception) {
            Log.w(TAG, "TCP Client 连接失败: ${e.message}")
        } finally {
            if (gen.get() == myGen) {
                closeCurrent()
                if (everConnected) {
                    onEvent(mapOf("type" to "tcp", "state" to "disconnected",
                        "reason" to "peer closed"))
                }
            }
        }
        return everConnected
    }

    @Synchronized
    private fun closeCurrent() {
        synchronized(writeLock) { closeCurrentLocked() }
    }

    /** 调用方必须已持有 writeLock */
    private fun closeCurrentLocked() {
        connected.set(false)
        try { socket?.close() } catch (_: Exception) {}
        socket = null
        out = null
    }

    private fun readLoop(myGen: Int, i: DataInputStream) {
        val buf = ByteArray(1024)
        // 电脑端按行下发（每行一个 JSON，行尾 \n）。光标位置回传是 15Hz，
        // 多个 JSON 会被 TCP 合并进一次 read，必须按行切分后再派发，
        // 否则 jsonDecode 会整包失败、飞鼠参数/光标全部收不到。
        val acc = StringBuilder()
        try {
            while (gen.get() == myGen && connected.get()) {
                val n = i.read(buf)
                if (n <= 0) break
                acc.append(String(buf, 0, n, Charsets.UTF_8))
                while (true) {
                    val nl = acc.indexOf("\n")
                    if (nl >= 0) {
                        val line = acc.substring(0, nl).trim()
                        acc.delete(0, nl + 1)
                        if (line.isNotEmpty()) dispatch(line)
                        continue
                    }
                    // 兼容旧版电脑端：一次 read 就是一个完整 JSON，没有换行
                    val pending = acc.toString().trim()
                    if (pending.startsWith("{") && jsonComplete(pending)) {
                        acc.setLength(0)
                        dispatch(pending)
                    }
                    break
                }
                // 鉴权被拒时 dispatch 已把 wantConnected 置 false，必须跳出读循环，
                // 否则会一直挂在 read 上不关闭这条无效连接
                if (!wantConnected) break
            }
        } catch (_: Exception) {
            // 断开由 connectOnce 的 finally 统一处理
        }
        connected.set(false)
    }

    /** 判断一段文本是不是一个括号配平、字符串已闭合的完整 JSON 对象 */
    private fun jsonComplete(s: String): Boolean {
        var depth = 0
        var inStr = false
        var esc = false
        for (c in s) {
            if (inStr) {
                when {
                    esc -> esc = false
                    c == '\\' -> esc = true
                    c == '"' -> inStr = false
                }
                continue
            }
            when (c) {
                '"' -> inStr = true
                '{', '[' -> depth++
                '}', ']' -> depth--
            }
        }
        return depth == 0 && !inStr
    }

    private fun dispatch(cmd: String) {
        if (cmd.startsWith("ERR blocked")) {
            Log.w(TAG, "TCP Client 被电脑端禁用/拉黑: $cmd")
            wantConnected = false
            lastInfo = null
            onEvent(mapOf("type" to "tcp", "state" to "error",
                "message" to "电脑端已禁用或拉黑此设备，请联系电脑端管理员解除"))
            return
        }
        if (cmd.startsWith("ERR auth")) {
            Log.w(TAG, "TCP Client 鉴权被拒: $cmd")
            wantConnected = false
            lastInfo = null
            onEvent(mapOf("type" to "tcp", "state" to "error",
                "message" to "配对码校验失败，请重新扫码连接"))
            return
        }
        Log.i(TAG, "TCP Client recv ctrl: $cmd")
        onEvent(mapOf("type" to "tcp", "ctrl" to cmd))
    }
}
