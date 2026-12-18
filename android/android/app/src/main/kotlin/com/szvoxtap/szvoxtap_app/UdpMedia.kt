package com.szvoxtap.szvoxtap_app

import android.os.Looper
import android.util.Log
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress
import java.util.concurrent.Executors

/**
 * UDP 媒体面：音频帧、飞鼠增量、光标回传。
 *
 * 为什么要两条通道：TCP 一丢包就整条流等重传，20ms 的 Opus 帧会被队头阻塞
 * 拖到几百毫秒，听感就是"卡一下再猛补一截"。媒体包丢一个只是少了 20ms 声音，
 * 指针包丢一个下一帧就补上了，所以这类"新包覆盖旧包"的数据走 UDP 更合适；
 * 按键、宏、配置这些错一个就出事的，仍然留在 TCP 控制面。
 *
 * 协议：VX | VER | TYPE | SEQ(2) | LEN(2) | SESSION(8) | PAYLOAD
 * 会话号由电脑端在 TCP 鉴权通过后下发，UDP 没握手，每个包都得自己证明身份。
 */
class UdpMedia(
    private val onEvent: (Map<String, Any?>) -> Unit,
) {
    companion object {
        private const val TAG = "VoxTap"
        private const val HEADER_SIZE = 16      // 8 字节 VX 头 + 8 字节会话号
        private const val TYPE_CTRL = 0x04
        private const val SAFE_PAYLOAD = 1200   // 超过就别发，会触发 IP 分片
        private const val HEARTBEAT_MS = 3000L
    }

    @Volatile private var socket: DatagramSocket? = null
    @Volatile private var running = false
    @Volatile private var host: String = ""
    @Volatile private var port: Int = 0
    @Volatile private var session: ByteArray = ByteArray(0)
    private var rxThread: Thread? = null
    private var beatThread: Thread? = null
    // 主线程（Flutter 触控/传感器回调）不能直接做 socket 发送，否则会抛
    // NetworkOnMainThreadException 被误判成 UDP 不通而回落 TCP；统一丢给
    // 这条单线程发送队列（保序；指针帧丢一个下一帧就补上了）。
    private val txExec = Executors.newSingleThreadExecutor { r ->
        Thread(r, "voxtap-udp-tx").apply { isDaemon = true }
    }
    private val seqLock = Any()
    private var seq = 0

    /** 通道是否已经可以承载媒体包 */
    fun isReady(): Boolean = running && socket != null && session.size == 8

    /**
     * 按电脑端下发的参数开一条 UDP 通道。
     * @return true 表示已经就绪，可以开始发媒体包
     */
    fun start(targetHost: String, targetPort: Int, sessionHex: String): Boolean {
        stop()
        if (targetHost.isBlank() || targetPort <= 0) return false
        val sess = try {
            hexToBytes(sessionHex)
        } catch (_: Exception) {
            return false
        }
        if (sess.size != 8) {
            Log.w(TAG, "UDP 会话号长度不对: ${sess.size}")
            return false
        }
        return try {
            val sock = DatagramSocket()
            sock.soTimeout = 800
            socket = sock
            host = targetHost
            port = targetPort
            session = sess
            running = true
            rxThread = Thread({ receiveLoop(sock) }, "voxtap-udp-rx").apply {
                isDaemon = true
                start()
            }
            beatThread = Thread({ heartbeatLoop() }, "voxtap-udp-beat").apply {
                isDaemon = true
                start()
            }
            Log.i(TAG, "UDP 媒体通道开启 $targetHost:$targetPort")
            onEvent(mapOf(
                "type" to "udp", "state" to "ready",
                "address" to "$targetHost:$targetPort",
            ))
            true
        } catch (e: Exception) {
            Log.w(TAG, "UDP 开启失败: ${e.javaClass.simpleName} / ${e.message}")
            stop()
            false
        }
    }

    fun stop() {
        running = false
        try { socket?.close() } catch (_: Exception) {}
        socket = null
        session = ByteArray(0)
        rxThread?.interrupt()
        rxThread = null
        beatThread?.interrupt()
        beatThread = null
    }

    /**
     * 发一个完整的 VX 包（和走 TCP 时同一个字节串）。
     * @return false 表示没发出去，调用方应回落 TCP
     */
    fun send(packet: ByteArray): Boolean {
        val sock = socket ?: return false
        if (!isReady()) return false
        if (packet.size < 8) return false
        val type = packet[3].toInt() and 0xFF
        val frameLen = (packet[6].toInt() and 0xFF) or
            ((packet[7].toInt() and 0xFF) shl 8)
        if (packet.size < 8 + frameLen) return false
        if (frameLen > SAFE_PAYLOAD) return false   // 大 PCM 帧走 TCP

        val mySeq: Int
        synchronized(seqLock) {
            mySeq = seq and 0xFFFF
            seq = (seq + 1) and 0xFFFF
        }
        val out = ByteArray(HEADER_SIZE + frameLen)
        out[0] = 'V'.code.toByte()
        out[1] = 'X'.code.toByte()
        out[2] = 1                                   // VERSION
        out[3] = type.toByte()
        out[4] = (mySeq and 0xFF).toByte()
        out[5] = ((mySeq shr 8) and 0xFF).toByte()
        out[6] = (frameLen and 0xFF).toByte()
        out[7] = ((frameLen shr 8) and 0xFF).toByte()
        System.arraycopy(session, 0, out, 8, 8)
        System.arraycopy(packet, 8, out, HEADER_SIZE, frameLen)
        val targetHost = host
        val targetPort = port
        val onMain = try {
            Looper.myLooper() == Looper.getMainLooper()
        } catch (_: Throwable) {
            false
        }
        if (onMain) {
            return try {
                txExec.execute {
                    if (!isReady() || socket !== sock) return@execute
                    try {
                        sock.send(DatagramPacket(out, out.size,
                            InetAddress.getByName(targetHost), targetPort))
                    } catch (e: Exception) {
                        Log.w(TAG, "UDP 发送失败: ${e.javaClass.simpleName} / ${e.message}")
                    }
                }
                true
            } catch (e: Exception) {
                Log.w(TAG, "UDP 发送排队失败: ${e.javaClass.simpleName} / ${e.message}")
                false
            }
        }
        return try {
            sock.send(DatagramPacket(out, out.size,
                InetAddress.getByName(targetHost), targetPort))
            true
        } catch (e: Exception) {
            Log.w(TAG, "UDP 发送失败: ${e.javaClass.simpleName} / ${e.message}")
            false
        }
    }

    /**
     * 处理一条来自 TCP 的控制指令；是 udp 握手就吃掉并返回 true。
     * 返回 false 表示这条指令该继续下发给 Dart。
     */
    fun handleCtrl(ctrlJson: String): Boolean {
        if (!ctrlJson.contains("\"udp\"")) return false
        return try {
            val obj = org.json.JSONObject(ctrlJson)
            if (obj.optString("cmd") != "udp") return false
            val p = obj.optInt("port", 0)
            val hex = obj.optString("session", "")
            val targetHost = obj.optString("host", "")
            start(targetHost.ifBlank { lastHost }, p, hex)
            true
        } catch (e: Exception) {
            Log.w(TAG, "udp 握手解析失败: ${e.message}")
            false
        }
    }

    /** TCP 那条链路对端地址，握手时电脑端不一定回传 host，用它兜底 */
    @Volatile var lastHost: String = ""

    // ------------------------------------------------------------ 内部
    private fun receiveLoop(sock: DatagramSocket) {
        val buf = ByteArray(2048)
        while (running) {
            val pkt = DatagramPacket(buf, buf.size)
            try {
                sock.receive(pkt)
            } catch (e: Exception) {
                if (!running) break
                continue      // soTimeout 超时属正常，继续等
            }
            if (pkt.length < HEADER_SIZE) continue
            val magicOk = buf[0] == 'V'.code.toByte() && buf[1] == 'X'.code.toByte()
            if (!magicOk) continue
            val type = buf[3].toInt() and 0xFF
            val len = (buf[6].toInt() and 0xFF) or ((buf[7].toInt() and 0xFF) shl 8)
            if (pkt.length < HEADER_SIZE + len) continue
            if (len <= 0 || len > SAFE_PAYLOAD) continue
            // 会话号校验：防止同网段别人往这个端口乱打
            var match = true
            for (i in 0 until 8) {
                if (buf[8 + i] != session[i]) { match = false; break }
            }
            if (!match) continue
            if (type == TYPE_CTRL) {
                val text = String(buf, HEADER_SIZE, len, Charsets.UTF_8).trim()
                if (text.isNotEmpty()) {
                    onEvent(mapOf("type" to "tcp", "ctrl" to text))
                }
            }
        }
    }

    /**
     * 心跳：飞鼠/语音都不动的时候 UDP 可能一分钟没包，路由器会把 NAT 映射
     * 回收掉，下次要用就得等电脑端把地址重新学到。3 秒一个空 ping 成本可以忽略。
     */
    private fun heartbeatLoop() {
        while (running) {
            try {
                Thread.sleep(HEARTBEAT_MS)
            } catch (_: InterruptedException) {
                return
            }
            if (!running) return
            val body = "{\"cmd\":\"ping\",\"udp\":1}".toByteArray(Charsets.UTF_8)
            val out = ByteArray(HEADER_SIZE + body.size)
            out[0] = 'V'.code.toByte()
            out[1] = 'X'.code.toByte()
            out[2] = 1
            out[3] = TYPE_CTRL.toByte()
            out[4] = 0
            out[5] = 0
            out[6] = (body.size and 0xFF).toByte()
            out[7] = ((body.size shr 8) and 0xFF).toByte()
            System.arraycopy(session, 0, out, 8, 8)
            System.arraycopy(body, 0, out, HEADER_SIZE, body.size)
            try {
                socket?.send(DatagramPacket(out, out.size,
                    InetAddress.getByName(host), port))
            } catch (_: Exception) {
                // 一次失败不致命，下一轮再试
            }
        }
    }

    private fun hexToBytes(hex: String): ByteArray {
        val clean = hex.trim()
        if (clean.length % 2 != 0) throw IllegalArgumentException("odd hex")
        val out = ByteArray(clean.length / 2)
        for (i in out.indices) {
            out[i] = ((Character.digit(clean[i * 2], 16) shl 4) or
                Character.digit(clean[i * 2 + 1], 16)).toByte()
        }
        return out
    }
}
