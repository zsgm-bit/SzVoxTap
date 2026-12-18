package com.szvoxtap.szvoxtap_app

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import android.util.Log

/** 录音期间保活：前台服务 + 麦克风类型，避免息屏后 BLE 被限流。 */
class VoiceForegroundService : Service() {

    companion object {
        private const val TAG = "VoxTap"
        private const val CHANNEL_ID = "voxtap_voice"
        private const val NOTIFICATION_ID = 1001

        fun start(context: Context) {
            try {
                val intent = Intent(context, VoiceForegroundService::class.java)
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                    context.startForegroundService(intent)
                } else {
                    context.startService(intent)
                }
            } catch (t: Throwable) {
                // 系统限制前台服务时只记日志，绝不能影响录音流程
                Log.w(TAG, "voice: startForegroundService failed -> $t")
            }
        }

        fun stop(context: Context) {
            try {
                context.stopService(Intent(context, VoiceForegroundService::class.java))
            } catch (t: Throwable) {
                Log.w(TAG, "voice: stopService failed -> $t")
            }
        }
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        // 与 KeepAliveService 一致：必须在 onCreate 里就调 startForeground，
        // 放到 onStartCommand 在冷启动/主线程繁忙时容易超过 5s 期限，抛
        // ForegroundServiceDidNotStartInTimeException 直接把进程带崩。
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                startForeground(
                    NOTIFICATION_ID,
                    buildNotification(),
                    ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE,
                )
            } else {
                startForeground(NOTIFICATION_ID, buildNotification())
            }
        } catch (t: Throwable) {
            // 权限/系统策略不允许前台服务时优雅退出，不能让异常冒到主线程
            Log.w(TAG, "voice: startForeground failed -> $t")
            stopSelf()
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        return START_NOT_STICKY
    }

    private fun buildNotification(): Notification {
        val manager = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val channel = NotificationChannel(
                CHANNEL_ID,
                "语音输入",
                NotificationManager.IMPORTANCE_LOW,
            )
            manager.createNotificationChannel(channel)
        }
        return Notification.Builder(this, CHANNEL_ID)
            .setContentTitle("szVoxTap")
            .setContentText("正在采集并发送语音")
            .setSmallIcon(android.R.drawable.ic_btn_speak_now)
            .setOngoing(true)
            .build()
    }
}
