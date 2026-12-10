package com.szvoxtap.szvoxtap_app

import android.content.Context
import android.net.ConnectivityManager
import android.net.LinkProperties
import android.net.NetworkCapabilities
import android.os.Build
import android.util.Log
import java.io.DataInputStream
import java.io.DataOutputStream
import java.net.Inet4Address
import java.net.NetworkInterface
import java.net.ServerSocket
import java.net.Socket
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

/**
 * IP 直连 TCP Server：手机端监听指定端口，等待电脑连接。
 * 两种模式：
 *   - 局域网暴力模式（USB Tethering / 同WiFi）：跳过UUID握手，直接发PCM原始流，无编码延迟
 *   - 互联网模式（移动热点 / 公网IP）：要求32字符UUID握手，发Opus编码帧
 *
 * 端口默认 5005。协议头与 BLE 版完全一致（VX / 8 字节头），电脑端同套解析器。
 */
class TcpServer(
    private val context: Context,
    private val onEvent: (Map<String, Any?>) -> Unit,
) {
    companion object {
        private const val TAG = "VoxTap"
        private const val DEFAULT_PORT = 5005
        // 协议头（与 protocol.dart 对齐）
        private const val HEADER_LEN = 8  // V(1)+X(1)+VER(1)+TYPE(1)+SEQ(2)+LEN(2)
        // 暴力模式固定UUID（局域网可信，不用每次生成随机值）
        const val LAN_UUID = "szvoxtap-lan-2026"
    }

    private var serverSocket: ServerSocket? = null
    private var clientSocket: Socket? = null
    private var out: DataOutputStream? = null
    private var inp: DataInputStream? = null
    private var running = false
    private val executor = Executors.newCachedThreadPool()

    // 当前模式
    private var _mode = Mode.LAN_BRUTE
    val mode: Mode get() = _mode

    // 局域网 = 跳过握手发 PCM；互联网 = 握手 + Opus
    enum class Mode { LAN_BRUTE, INTERNET }

    fun start(port: Int = DEFAULT_PORT): Boolean {
        if (running) return true
        try {
            _mode = detectMode()
            val ifaceAddr = getListenAddress()
            serverSocket = ServerSocket(port, 4096, ifaceAddr).also {
                it.soTimeout = 0
            }
            running = true
            Log.i(TAG, "TCP Server started on ${ifaceAddr.hostAddress}:$port mode=$_mode")
            onEvent(mapOf(
                "type" to "tcp",
                "state" to "listening",
                "address" to "${ifaceAddr.hostAddress}:$port",
                "host" to ifaceAddr.hostAddress,
                "port" to port,
                "mode" to _mode.name,
            ))
            executor.submit(::acceptLoop)
            return true
        } catch (e: Exception) {
            Log.e(TAG, "TCP Server start failed: ${e.message}", e)
            onEvent(mapOf("type" to "tcp", "state" to "error", "message" to e.message))
            return false
        }
    }

    fun stop() {
        running = false
        try { clientSocket?.close() } catch (_: Exception) {}
        try { serverSocket?.close() } catch (_: Exception) {}
        clientSocket = null; serverSocket = null; out = null; inp = null
        executor.shutdownNow()
        Log.i(TAG, "TCP Server stopped")
        onEvent(mapOf("type" to "tcp", "state" to "stopped"))
    }

    val connected: Boolean get() = clientSocket?.isConnected == true && !clientSocket?.isClosed!!

    /** 发送音频帧（PCM 或 Opus 都行，外层已经封好协议头） */
    fun sendPacket(packet: ByteArray): Boolean {
        val os = out ?: return false
        if (!connected) return false
        return try {
            os.write(packet)
            os.flush()
            true
        } catch (e: Exception) {
            Log.w(TAG, "TCP send failed: ${e.message}")
            scheduleReconnect()
            false
        }
    }

    // ---- 内部 ----

    private fun acceptLoop() {
        while (running) {
            try {
                val client = serverSocket?.accept() ?: break
                Log.i(TAG, "TCP accept from ${client.inetAddress}")
                // 单连接：新的进来就踢掉旧的（一期假设只有一台电脑连）
                try { clientSocket?.close() } catch (_: Exception) {}
                clientSocket = client
                out = DataOutputStream(client.getOutputStream())
                inp = DataInputStream(client.getInputStream())

                // 握手
                if (_mode == Mode.INTERNET) {
                    // Socket 级超时，不是 DataInputStream 的属性
                    client.soTimeout = 8000
                    if (!performHandshake(inp!!)) {
                        closeClient("UUID 握手失败")
                        continue
                    }
                    client.soTimeout = 0
                } else {
                    // 局域网暴力模式：跳过握手，直接发 ACK
                    out?.writeUTF("OK")
                    out?.flush()
                }

                Log.i(TAG, "TCP connected mode=$_mode")
                onEvent(mapOf(
                    "type" to "tcp",
                    "state" to "connected",
                    "address" to client.inetAddress.hostAddress,
                    "mode" to _mode.name,
                    "mcupload" to if (_mode == Mode.LAN_BRUTE) "PCM 暴力" else "Opus",
                ))
                // 开接收线程
                executor.submit { readCtrlLoop(inp!!) }
            } catch (e: Exception) {
                if (running) Log.w(TAG, "TCP accept loop: ${e.message}")
                break
            }
        }
    }

    private fun performHandshake(input: DataInputStream): Boolean {
        try {
            val peerUuid = input.readUTF()
            return peerUuid == LAN_UUID || peerUuid.length == 32
        } catch (_: Exception) {
            return false
        }
    }

    private fun closeClient(reason: String) {
        Log.w(TAG, "TCP close: $reason")
        try { clientSocket?.close() } catch (_: Exception) {}
        clientSocket = null; out = null; inp = null
        onEvent(mapOf("type" to "tcp", "state" to "disconnected", "reason" to reason))
    }

    private fun readCtrlLoop(input: DataInputStream) {
        val buf = ByteArray(1024)
        try {
            while (running && connected) {
                val n = input.read(buf)
                if (n <= 0) { closeClient("peer closed"); break }
                val cmd = String(buf, 0, n, Charsets.UTF_8).trim()
                Log.i(TAG, "TCP recv ctrl: $cmd")
                onEvent(mapOf("type" to "tcp", "ctrl" to cmd))
            }
        } catch (e: Exception) {
            closeClient("recv exception: ${e.message}")
        }
    }

    private fun scheduleReconnect() {
        Log.i(TAG, "TCP 重连（下一次 accept 到来会自动重新握手）")
    }

    // ---- 网络检测 ----

    /** 自动判定当前网络模式：局域网暴力 / 互联网 */
    private fun detectMode(): Mode {
        val manager = context.getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager
        if (manager == null) return Mode.INTERNET
        val caps = manager.getNetworkCapabilities(manager.activeNetwork)
        val isWifi = caps?.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) == true
        val isUsb = caps?.hasTransport(NetworkCapabilities.TRANSPORT_USB) == true
        val isEthernet = caps?.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET) == true
        // WiFi / USB Tethering / 有线 → 局域网暴力
        return if (isWifi || isUsb || isEthernet) Mode.LAN_BRUTE else Mode.INTERNET
    }

    /** 找一个 IPv4 地址，优先 WiFi，其次 USB Tethering，最后 127.0.0.1 */
    private fun getListenAddress(): java.net.InetAddress {
        val interfaces = NetworkInterface.getNetworkInterfaces() ?: return Inet4Address.getLoopbackAddress()
        var fallback: java.net.InetAddress? = null
        for (iface in interfaces) {
            if (!iface.isUp || iface.isLoopback || iface.isVirtual) continue
            for (addr in iface.inetAddresses) {
                if (addr is Inet4Address) {
                    // WiFi/USB Tethering 优先
                    val name = iface.name.lowercase()
                    if (name.contains("wlan") || name.contains("rndis") || name.contains("usb")) {
                        return addr
                    }
                    if (fallback == null) fallback = addr
                }
            }
        }
        return fallback ?: Inet4Address.getLoopbackAddress()
    }
}
