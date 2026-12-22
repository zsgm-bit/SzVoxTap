package com.szvoxtap.szvoxtap_app

import android.annotation.SuppressLint
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaCodec
import android.media.MediaCodecInfo
import android.media.MediaFormat
import android.media.MediaRecorder
import android.os.SystemClock
import android.util.Log
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.abs

/**
 * 模式 4 音频采集：AudioRecord 16kHz 单声道 PCM → MediaCodec(Opus) 20ms/帧。
 * 硬编码器不可用时自动降级为 PCM 直传，由协议层标 AUDIO_PCM。
 */
@SuppressLint("MissingPermission")
class AudioEncoder(
    private val onFrame: (ByteArray, Boolean) -> Unit,
    private val onEvent: (Map<String, Any?>) -> Unit,
    private val bruteMode: Boolean = false,
) {
    companion object {
        private const val TAG = "VoxTap"
        const val SAMPLE_RATE = 16000
        const val FRAME_SAMPLES = 320       // 20ms @ 16kHz
        const val FRAME_BYTES = FRAME_SAMPLES * 2  // 640 bytes
        private const val BITRATE = 32000
        private const val OPUS_MIME = "audio/opus"
        // 尾音保护：停止时若最近有人声，多录一小段再关麦，避免截掉最后一个字的尾音。
        // 做法对齐 say-it：按「最近是否有 voice」决定，已经停顿过再按停止不增加等待。
        private const val VOICE_RMS = 0.02          // 归一化 rms 超过此值视为有人声
        private const val TAIL_VOICE_WINDOW_MS = 200L  // 最近 200ms 内有人声
        private const val TAIL_GRACE_MS = 200L          // 多录 200ms
    }

    private var record: AudioRecord? = null
    private var codec: MediaCodec? = null
    private var thread: Thread? = null

    @Volatile
    private var running = false

    // 最近一次检测到人声的时刻（elapsedRealtime），采集线程写、停止逻辑读。
    @Volatile
    private var lastVoiceAtMs = 0L

    // 宽限期截止时刻：>0 时即使 running=false，loop 仍继续采集到该时刻再退出。
    @Volatile
    private var tailDeadlineMs = 0L

    var opusSupported = true
        private set
    private var usingOpus = !bruteMode  // 暴力模式直接 PCM，不启 MediaCodec

    fun start(): Boolean {
        if (running) {
            return true
        }
        val minBuffer = AudioRecord.getMinBufferSize(
            SAMPLE_RATE,
            AudioFormat.CHANNEL_IN_MONO,
            AudioFormat.ENCODING_PCM_16BIT,
        )
        if (minBuffer <= 0) {
            onEvent(mapOf("type" to "audio", "event" to "error", "message" to "麦克风不可用"))
            return false
        }
        val recorder = try {
            AudioRecord(
                MediaRecorder.AudioSource.VOICE_RECOGNITION,
                SAMPLE_RATE,
                AudioFormat.CHANNEL_IN_MONO,
                AudioFormat.ENCODING_PCM_16BIT,
                maxOf(minBuffer * 2, FRAME_BYTES * 20),
            )
        } catch (error: Exception) {
            Log.e(TAG, "AudioRecord create failed", error)
            onEvent(mapOf("type" to "audio", "event" to "error", "message" to "无法创建录音器"))
            return false
        }
        if (recorder.state != AudioRecord.STATE_INITIALIZED) {
            recorder.release()
            onEvent(mapOf("type" to "audio", "event" to "error", "message" to "录音器初始化失败"))
            return false
        }
        // 暴力模式直接 PCM，跳过 Opus 编码省延迟
        codec = if (bruteMode) null else createOpusEncoder()
        opusSupported = codec != null
        record = recorder
        try {
            recorder.startRecording()
        } catch (error: Exception) {
            Log.e(TAG, "startRecording failed", error)
            releaseAll()
            onEvent(mapOf("type" to "audio", "event" to "error", "message" to "录音启动失败"))
            return false
        }
        running = true
        thread = Thread { loop() }.also { it.start() }
        onEvent(mapOf("type" to "audio", "event" to "started", "opus" to opusSupported))
        Log.i(TAG, "audio started opus=$opusSupported")
        return true
    }

    /**
     * 正常停止。若最近 [TAIL_VOICE_WINDOW_MS] 内有人声，先进入宽限期多录
     * [TAIL_GRACE_MS]，再真正关麦，避免把最后一个字的尾音截掉；若已经停顿，
     * 立即停止，不增加延迟。
     *
     * 注意：不要直接 stop() 某个正在跑的采集线程，宽限期由 loop 依据
     * [tailDeadlineMs] 自行收尾，发送侧在宽限期内继续把尾音帧推给电脑端。
     */
    fun stop() {
        val wasRunning = running
        if (wasRunning) {
            val now = SystemClock.elapsedRealtime()
            if (lastVoiceAtMs > 0 && now - lastVoiceAtMs <= TAIL_VOICE_WINDOW_MS) {
                tailDeadlineMs = now + TAIL_GRACE_MS
                Log.i(TAG, "audio stop: tail voice detected, grace ${TAIL_GRACE_MS}ms")
            }
        }
        // running=false 让采集循环进入收尾判定；宽限期内 loop 仍继续读帧。
        running = false
        val worker = thread
        thread = null
        try {
            // 宽限期需要额外等待，join 时长覆盖宽限 + 常规收尾。
            worker?.join(TAIL_GRACE_MS + 800)
        } catch (_: InterruptedException) {
        }
        tailDeadlineMs = 0L
        releaseAll()
        if (wasRunning) {
            onEvent(mapOf("type" to "audio", "event" to "stopped"))
            Log.i(TAG, "audio stopped")
        }
    }

    /**
     * 立即停止，不等待尾音。用于取消、切换会话、启动失败等不需要保留尾音的场景。
     */
    fun stopNow() {
        running = false
        tailDeadlineMs = 0L
        val worker = thread
        thread = null
        try {
            worker?.interrupt()
            worker?.join(800)
        } catch (_: InterruptedException) {
        }
        releaseAll()
    }

    private fun releaseAll() {
        runCatching { record?.stop() }
        runCatching { record?.release() }
        record = null
        val encoder = codec
        codec = null
        if (encoder != null) {
            runCatching { encoder.stop() }
            runCatching { encoder.release() }
        }
    }

    private fun createOpusEncoder(): MediaCodec? {
        return try {
            val encoder = MediaCodec.createEncoderByType(OPUS_MIME)
            val format = MediaFormat.createAudioFormat(OPUS_MIME, SAMPLE_RATE, 1)
            format.setInteger(MediaFormat.KEY_BIT_RATE, BITRATE)
            format.setInteger(MediaFormat.KEY_MAX_INPUT_SIZE, FRAME_BYTES)
            runCatching {
                format.setInteger(
                    MediaFormat.KEY_AAC_PROFILE,
                    MediaCodecInfo.CodecProfileLevel.AACObjectLC,
                )
            }
            encoder.configure(format, null, null, MediaCodec.CONFIGURE_FLAG_ENCODE)
            encoder.start()
            encoder
        } catch (error: Exception) {
            Log.w(TAG, "opus encoder unavailable, fallback to PCM", error)
            null
        }
    }

    private fun safeOnFrame(data: ByteArray, isOpus: Boolean) {
        try {
            onFrame(data, isOpus)
        } catch (t: Throwable) {
            // 发送侧异常（断链/权限/蓝牙 close）绝不能冒泡到采集线程导致整进程崩溃
            Log.w(TAG, "onFrame failed: $t")
        }
    }

    private fun loop() {
        val buffer = ShortArray(FRAME_SAMPLES)
        var ptsUs = 0L
        var frames = 0
        try {
            // 宽限期内虽然 running 已置 false，仍继续读帧把尾音送给电脑端。
            while (running || tailActive()) {
                val recorder = record ?: break
                val read = try {
                    recorder.read(buffer, 0, FRAME_SAMPLES)
                } catch (t: Throwable) {
                    if (running || tailActive()) Log.w(TAG, "AudioRecord.read failed: $t")
                    break
                }
                if (!running && !tailActive()) break
                if (read < 0) {
                    Log.w(TAG, "AudioRecord.read error=$read")
                    break
                }
                if (read == 0) continue
                val pcm = pcmBytes(buffer, read)
                if (read >= FRAME_SAMPLES) {
                    runCatching { emitLevel(buffer, read) }
                }
                val encoder = codec
                if (encoder == null) {
                    safeOnFrame(pcm, false)
                } else {
                    ptsUs += read * 1_000_000L / SAMPLE_RATE
                    encode(encoder, pcm, ptsUs)
                }
                frames++
                if (frames % 250 == 0) {
                    Log.i(TAG, "captured ${frames * FRAME_SAMPLES / SAMPLE_RATE}s")
                }
            }
        } catch (t: Throwable) {
            Log.w(TAG, "audio loop stopped: $t")
        } finally {
            // 正常停止时把编码器里剩余的帧冲出来；释放统一由 stop() 负责，
            // 避免在采集线程里与 AudioRecord.read 竞态。
            runCatching { codec?.let { drain(it, flush = true) } }
        }
    }

    private fun pcmBytes(samples: ShortArray, count: Int): ByteArray {
        val out = ByteArray(count * 2)
        var index = 0
        for (i in 0 until count) {
            val value = samples[i].toInt()
            out[index++] = (value and 0xFF).toByte()
            out[index++] = ((value shr 8) and 0xFF).toByte()
        }
        return out
    }

    /** 是否处于尾音宽限期（stop 已请求但截止时间未到）。 */
    private fun tailActive(): Boolean {
        val deadline = tailDeadlineMs
        return deadline > 0 && SystemClock.elapsedRealtime() < deadline
    }

    private fun emitLevel(samples: ShortArray, count: Int) {
        var sum = 0.0
        for (i in 0 until count) {
            val value = abs(samples[i].toInt())
            sum += value.toDouble() * value
        }
        val rms = kotlin.math.sqrt(sum / count) / 32768.0
        if (rms >= VOICE_RMS) {
            lastVoiceAtMs = SystemClock.elapsedRealtime()
        }
        onEvent(mapOf("type" to "audio", "event" to "level", "value" to rms))
    }

    private fun encode(encoder: MediaCodec, pcm: ByteArray, ptsUs: Long) {
        try {
            val index = encoder.dequeueInputBuffer(10_000)
            if (index >= 0) {
                val input = encoder.getInputBuffer(index) ?: return
                input.clear()
                input.put(pcm)
                encoder.queueInputBuffer(index, 0, pcm.size, ptsUs, 0)
            }
            drain(encoder, flush = false)
        } catch (error: Exception) {
            Log.w(TAG, "encode error", error)
        }
    }

    private fun drain(encoder: MediaCodec, flush: Boolean) {
        val info = MediaCodec.BufferInfo()
        while (true) {
            val index = encoder.dequeueOutputBuffer(info, if (flush) 10_000 else 0)
            if (index < 0) {
                return
            }
            val buffer = encoder.getOutputBuffer(index)
            if (buffer != null && info.size > 0 && (info.flags and MediaCodec.BUFFER_FLAG_CODEC_CONFIG) == 0) {
                buffer.position(info.offset)
                val data = ByteArray(info.size)
                buffer.get(data)
                safeOnFrame(data, true)
            }
            encoder.releaseOutputBuffer(index, false)
            if (!flush && (info.flags and MediaCodec.BUFFER_FLAG_END_OF_STREAM) != 0) {
                return
            }
        }
    }

    /** 调试用：把当前录音指向 wav 数据（不需要设备麦克风）。 */
    fun byteBuffer(capacity: Int): ByteBuffer = ByteBuffer.allocate(capacity).order(ByteOrder.LITTLE_ENDIAN)
}
