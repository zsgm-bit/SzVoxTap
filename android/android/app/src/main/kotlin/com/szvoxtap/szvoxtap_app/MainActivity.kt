package com.szvoxtap.szvoxtap_app

import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine

class MainActivity : FlutterActivity() {

    private var channel: VoxTapChannel? = null

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        channel = VoxTapChannel(this, flutterEngine.dartExecutor.binaryMessenger)
    }

    override fun onRequestPermissionsResult(
        requestCode: Int,
        permissions: Array<out String>,
        grantResults: IntArray,
    ) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        channel?.onPermissionsResult(requestCode, grantResults)
    }

    /**
     * 回到前台时立刻补一次连接：切到后台时系统会把 TCP 连接掐掉，
     * 不补的话用户回到 App 还以为连着，其实早就断了。
     */
    override fun onResume() {
        super.onResume()
        channel?.ensureTcp()
    }

    override fun onDestroy() {
        channel?.dispose()
        channel = null
        super.onDestroy()
    }
}
