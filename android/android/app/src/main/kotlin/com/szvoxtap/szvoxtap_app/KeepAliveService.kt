package com.szvoxtap.szvoxtap_app

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import android.os.PowerManager
import android.util.Log

/**
 * 连接保活：与电脑保持链路期间挂一个前台服务 + 部分唤醒锁。
 *
 * 为什么需要它：手机息屏后 CPU 会进入 Doze，Dart isolate 被挂起、TCP 心跳停发，
 * 电脑端会判定超时断开；用户点亮屏幕再操作时就得重新连接。
 * 前台服务（connectedDevice 类型）+ PARTIAL_WAKE_LOCK 能让 socket 在息屏期间
 * 继续收发，配合 Dart 侧的「回到前台自动重连」兜底。
 *
 * 实现注意：startForeground 必须在 onCreate 里就调（onStartCommand 里调，
 * 在冷启动 + Flutter 引擎初始化时容易超过系统的 5s 期限，抛
 * ForegroundServiceDidNotStartInTimeException 直接把进程带崩）。
 */
class KeepAliveService : Service() {

    companion object {
        private const val TAG = "VoxTap"
        private const val CHANNEL_ID = "voxtap_keepalive"
        private const val NOTIFICATION_ID = 1002
        private const val WAKE_TAG = "szVoxTap:keepalive"

        /** 返回 false 表示前台服务没能起来（权限/系统限制），调用方不必重试 */
        fun start(context: Context): Boolean {
            return try {
                val intent = Intent(context, KeepAliveService::class.java)
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                    context.startForegroundService(intent)
                } else {
                    context.startService(intent)
                }
                true
            } catch (t: Throwable) {
                Log.w(TAG, "keepalive start failed: $t")
                false
            }
        }

        fun stop(context: Context) {
            try {
                context.stopService(Intent(context, KeepAliveService::class.java))
            } catch (t: Throwable) {
                Log.w(TAG, "keepalive stop failed: $t")
            }
        }
    }

    private var wakeLock: PowerManager.WakeLock? = null

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        // 先把前台通知挂上，避免超过系统给的 5s 期限
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                startForeground(
                    NOTIFICATION_ID,
                    buildNotification(),
                    ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE,
                )
            } else {
                startForeground(NOTIFICATION_ID, buildNotification())
            }
            Log.i(TAG, "keepalive: foreground ok")
        } catch (t: Throwable) {
            Log.e(TAG, "keepalive: startForeground failed -> $t")
            stopSelf()
            return
        }
        try {
            val pm = getSystemService(Context.POWER_SERVICE) as PowerManager
            wakeLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, WAKE_TAG).apply {
                setReferenceCounted(false)
                acquire(12 * 60 * 60 * 1000L)  // 最长 12h，服务停止时释放
            }
        } catch (t: Throwable) {
            Log.w(TAG, "keepalive: wake lock failed -> $t")
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        // 被系统回收后尝试重建；唤醒锁由 onCreate 重新申请
        return START_STICKY
    }

    override fun onDestroy() {
        try {
            wakeLock?.let { if (it.isHeld) it.release() }
        } catch (_: Throwable) {
        }
        wakeLock = null
        Log.i(TAG, "keepalive: destroyed")
        super.onDestroy()
    }

    private fun buildNotification(): Notification {
        val manager = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val channel = NotificationChannel(
                CHANNEL_ID,
                "连接保活",
                NotificationManager.IMPORTANCE_LOW,
            ).apply {
                description = "与电脑保持连接时显示，避免息屏后断开"
                setShowBadge(false)
            }
            manager.createNotificationChannel(channel)
        }
        val open = PendingIntent.getActivity(
            this,
            0,
            Intent(this, MainActivity::class.java)
                .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
            PendingIntent.FLAG_IMMUTABLE,
        )
        return Notification.Builder(this, CHANNEL_ID)
            .setContentTitle("szVoxTap")
            .setContentText("已连接电脑，保持触控板与语音可用")
            .setSmallIcon(R.mipmap.ic_launcher)
            .setContentIntent(open)
            .setOngoing(true)
            .build()
    }
}
