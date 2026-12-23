package com.szvoxtap.szvoxtap_app

import android.content.Context
import android.net.wifi.WifiManager
import android.util.Log
import org.json.JSONObject
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.NetworkInterface
import java.net.SocketException
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean

/**
 * 手机端局域网发现（参考 LocalSend 的 UDP 广播/多播 + 定期宣告 + 主动探测）。
 *
 * 与电脑端 [win/voxtap_win/discovery.py] 协议对称：
 *   {"v":1,"t":"announce"|"discover"|"bye",
 *    "kind":"pc"|"phone","id":"...","name":"...","host":"...",
 *    "port":5005,"code":"szvoxtap://connect?...","ts":<epoch>}
 *
 * 手机宣告自己（供电脑端发现/拉黑管理），同时周期性发 discover 找电脑；
 * 电脑端单播回 announce（含 host/port/token 连接码），App 据此列出可连接的电脑。
 */
class LanDiscovery(
    private val context: Context,
    private val onPeers: (List<Map<String, Any?>>) -> Unit,
) {
    companion object {
        private const val TAG = "VoxTap"
        const val DEFAULT_PORT = 53318
        private const val MULTICAST_GROUP = "224.0.0.168"
        private const val BROADCAST_ADDR = "255.255.255.255"
        private const val PROTOCOL_VERSION = 1
        private const val ANNOUNCE_INTERVAL_MS = 2000L
        private const val PEER_TTL_MS = 7000L
    }

    private data class Peer(
        val id: String, val kind: String, val name: String,
        val host: String, val port: Int, val code: String,
        var seenAt: Long,
    ) {
        fun toMap(): Map<String, Any?> = mapOf(
            "id" to id, "kind" to kind, "name" to name,
            "host" to host, "port" to port, "code" to code,
        )
    }

    private val peers = ConcurrentHashMap<String, Peer>()
    private val running = AtomicBoolean(false)
    private val worker = Executors.newSingleThreadExecutor { r ->
        Thread(r, "voxtap-lan-discovery").apply { isDaemon = true }
    }
    private var socket: DatagramSocket? = null
    private var multicastLock: WifiManager.MulticastLock? = null

    private val selfId: String
        get() = TcpClient.deviceId.ifEmpty { "phone-unknown" }
    private val selfName: String
        get() = TcpClient.deviceName.ifEmpty { "手机" }

    @Volatile private var lastNotifyAt = 0L
    @Volatile private var rescanRequested = false

    fun start(): Boolean {
        if (running.compareAndSet(false, true)) {
            worker.submit { loop() }
        }
        return true
    }

    fun stop() {
        running.set(false)
        try { socket?.close() } catch (_: Exception) {}
        socket = null
        try { multicastLock?.release() } catch (_: Exception) {}
        multicastLock = null
        peers.clear()
        onPeers(emptyList())
    }

    /** 用户手动刷新：立刻发一次宣告 + 探测，不等 2 秒周期。 */
    fun rescan() {
        if (running.get()) {
            rescanRequested = true
            Log.i(TAG, "局域网发现：手动刷新")
        }
    }

    private fun sameSubnet(a: String, b: String): Boolean {
        val pa = a.split(".")
        val pb = b.split(".")
        return pa.size == 4 && pb.size == 4 && pa.take(3) == pb.take(3)
    }

    private fun localIp(): String {
        try {
            val wifi = context.applicationContext.getSystemService(Context.WIFI_SERVICE) as? WifiManager
            val ip = wifi?.connectionInfo?.ipAddress ?: 0
            if (ip != 0) {
                return String.format(
                    "%d.%d.%d.%d", ip and 0xFF, (ip shr 8) and 0xFF,
                    (ip shr 16) and 0xFF, (ip shr 24) and 0xFF)
            }
        } catch (_: Exception) {}
        try {
            for (ni in NetworkInterface.getNetworkInterfaces()) {
                if (!ni.isUp || ni.isLoopback || ni.isVirtual) continue
                for (addr in ni.inetAddresses) {
                    if (!addr.isLoopbackAddress && addr is java.net.Inet4Address
                        && !addr.hostAddress.startsWith("169.254.")) {
                        return addr.hostAddress
                    }
                }
            }
        } catch (_: Exception) {}
        return ""
    }

    private fun message(type: String): JSONObject {
        return JSONObject().apply {
            put("v", PROTOCOL_VERSION)
            put("t", type)
            put("kind", "phone")
            put("id", selfId)
            put("name", selfName)
            put("host", localIp())
            put("port", 5005)
            put("code", "")
            put("ts", System.currentTimeMillis() / 1000)
        }
    }

    private fun send(sock: DatagramSocket, msg: JSONObject, addr: String, port: Int) {
        val bytes = msg.toString().toByteArray(Charsets.UTF_8)
        val pkt = DatagramPacket(bytes, bytes.size, InetSocketAddress(addr, port))
        try { sock.send(pkt) } catch (_: Exception) {}
    }

    private fun broadcastAll(sock: DatagramSocket) {
        val ann = message("announce")
        val probe = message("discover")
        for (addr in listOf(BROADCAST_ADDR, MULTICAST_GROUP)) {
            send(sock, ann, addr, DEFAULT_PORT)
            send(sock, probe, addr, DEFAULT_PORT)
        }
    }

    private fun loop() {
        var sock: DatagramSocket? = null
        try {
            sock = DatagramSocket(null).apply {
                reuseAddress = true
                broadcast = true
                soTimeout = 250
                bind(InetSocketAddress(DEFAULT_PORT))
            }
            this.socket = sock
            try {
                val wifi = context.applicationContext.getSystemService(Context.WIFI_SERVICE) as? WifiManager
                multicastLock = wifi?.createMulticastLock("szvoxap-discovery")?.apply { acquire() }
            } catch (_: Exception) {}
            broadcastAll(sock)
            var lastSend = System.currentTimeMillis()
            val buf = ByteArray(4096)
            while (running.get()) {
                try {
                    val pkt = DatagramPacket(buf, buf.size)
                    sock.receive(pkt)
                    onDatagram(pkt)
                } catch (e: SocketException) {
                    if (!running.get()) break
                } catch (_: Exception) {}
                val now = System.currentTimeMillis()
                if (rescanRequested || now - lastSend >= ANNOUNCE_INTERVAL_MS) {
                    rescanRequested = false
                    broadcastAll(sock)
                    lastSend = now
                }
                if (now - lastNotifyAt >= 500L) {
                    notifyPeers(now)
                    lastNotifyAt = now
                }
            }
        } catch (e: Exception) {
            Log.w(TAG, "局域网发现启动失败: ${e.message}")
        } finally {
            val closing = socket
            if (closing != null) {
                try { send(closing, message("bye"), BROADCAST_ADDR, DEFAULT_PORT) } catch (_: Exception) {}
                try { send(closing, message("bye"), MULTICAST_GROUP, DEFAULT_PORT) } catch (_: Exception) {}
            }
            try { socket?.close() } catch (_: Exception) {}
            socket = null
            try { multicastLock?.release() } catch (_: Exception) {}
            multicastLock = null
            peers.clear()
            onPeers(emptyList())
        }
    }

    private fun onDatagram(pkt: DatagramPacket) {
        val msg = try {
            JSONObject(String(pkt.data, pkt.offset, pkt.length, Charsets.UTF_8))
        } catch (_: Exception) { return }
        if (msg.optInt("v", 0) != PROTOCOL_VERSION) return
        val type = msg.optString("t", "")
        val kind = msg.optString("kind", "")
        val id = msg.optString("id", "")
        if (id.isEmpty() || id == selfId) return
        if (kind != "pc" && kind != "phone") return
        if (type != "announce" && type != "discover" && type != "bye") return

        val s = socket ?: return
        when (type) {
            "bye" -> { peers.remove(id); notifyPeers(System.currentTimeMillis()); return }
            "discover" -> {
                // 电脑在主动探测：立刻单播回自己的宣告
                val ans = message("announce")
                send(s, ans, pkt.address.hostAddress, pkt.port)
            }
        }
        // 用实际送达的源 IP 修正 host 与连接码里的 host，避免手机连到不可达的
        // 虚拟网卡地址。仅当报文 host 为空或源 IP 与手机同网段时才采信源 IP，
        // 防止 Windows 广播默认从 VMware 虚拟网卡出包（192.168.178.1）污染结果。
        val srcIp = pkt.address.hostAddress.orEmpty()
        val myIp = localIp()
        val hostInMsg = msg.optString("host", "")
        var code = msg.optString("code", "")
        val srcUsable = srcIp.isNotEmpty() && srcIp != "127.0.0.1" &&
            !srcIp.startsWith("169.254.")
        val inMySubnet = { ip: String ->
            myIp.isEmpty() || (ip.isNotEmpty() && sameSubnet(myIp, ip))
        }
        val host = if (myIp.isNotEmpty()) {
            // 手机只接受与自身同网段的电脑地址，优先取源 IP，其次取报文字段
            val candidate = if (srcUsable && inMySubnet(srcIp)) srcIp else hostInMsg
            if (!inMySubnet(candidate)) return
            candidate
        } else if (srcUsable) {
            srcIp
        } else {
            hostInMsg
        }
        if (host.isNotEmpty() && code.startsWith("szvoxtap://")) {
            code = code.replace(Regex("([?&]host=)[^&]+")) { m ->
                m.groupValues[1] + host
            }
        }
        peers[id] = Peer(
            id = id,
            kind = kind,
            name = msg.optString("name", "").ifEmpty { "电脑" },
            host = host,
            port = msg.optInt("port", 5005),
            code = code,
            seenAt = System.currentTimeMillis(),
        )
    }

    private fun notifyPeers(now: Long) {
        val snapshot = peers.values
            .filter { now - it.seenAt <= PEER_TTL_MS }
            .sortedBy { it.name }
            .map { it.toMap() }
        val stale = peers.entries.filter { now - it.value.seenAt > PEER_TTL_MS }
            .map { it.key }
        stale.forEach { peers.remove(it) }
        onPeers(snapshot)
    }
}
