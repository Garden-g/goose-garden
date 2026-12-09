package cn.garden.goose_app

import android.content.Intent
import android.os.Build
import java.io.File
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel

/** 提供系统版本，Dart 据此只请求当前安卓实际需要的蓝牙/旧版定位权限。 */
class MainActivity : FlutterActivity() {
    private var wifiShare: WifiShare? = null

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        wifiShare = WifiShare(this, flutterEngine.dartExecutor.binaryMessenger)
        receiveWifiImage(intent)
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "goose/platform")
            .setMethodCallHandler { call, result ->
                when (call.method) {
                    "sdkInt" -> result.success(Build.VERSION.SDK_INT)
                    // 应用专属目录，仅提供本App日志路径，便于用户授权的 adb 调试。
                    "diagnosticLogPath" -> result.success(File(getExternalFilesDir(null) ?: filesDir, "goose-app.log").absolutePath)
                    else -> result.notImplemented()
                }
            }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        receiveWifiImage(intent)
    }

    private fun receiveWifiImage(incoming: Intent?) {
        if (wifiShare?.receive(incoming) == true) setIntent(Intent(this, MainActivity::class.java))
    }

    @Deprecated("FlutterActivity forwards legacy activity results to plugins")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        if (wifiShare?.onActivityResult(requestCode, resultCode, data) != true) {
            super.onActivityResult(requestCode, resultCode, data)
        }
    }

    override fun cleanUpFlutterEngine(flutterEngine: FlutterEngine) {
        wifiShare?.dispose()
        wifiShare = null
        super.cleanUpFlutterEngine(flutterEngine)
    }
}
