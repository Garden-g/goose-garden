package cn.garden.goose_app

import android.app.Activity
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.graphics.BitmapFactory
import android.net.Uri
import android.net.wifi.WifiManager
import android.os.Build
import android.provider.Settings
import com.google.zxing.BinaryBitmap
import com.google.zxing.DecodeHintType
import com.google.zxing.RGBLuminanceSource
import com.google.zxing.client.result.ResultParser
import com.google.zxing.client.result.WifiParsedResult
import com.google.zxing.common.HybridBinarizer
import com.google.zxing.qrcode.QRCodeReader
import io.flutter.plugin.common.BinaryMessenger
import io.flutter.plugin.common.MethodChannel

/** Reads Android's Wi-Fi sharing QR locally. Only receives images the user shares or selects. */
class WifiShare(private val activity: Activity, messenger: BinaryMessenger) {
    private val channel = MethodChannel(messenger, "goose/wifi")
    private var sharedImage: Uri? = null
    private var pickerResult: MethodChannel.Result? = null

    init {
        channel.setMethodCallHandler { call, result ->
            when (call.method) {
                "openSettings" -> launch(Intent(Settings.ACTION_WIFI_SETTINGS), result)
                "networkName" -> result.success(networkName())
                "pickImage" -> pickImage(result)
                "takeSharedImage" -> {
                    val image = sharedImage
                    sharedImage = null
                    if (image == null) result.success(null) else read(image, result)
                }
                else -> result.notImplemented()
            }
        }
    }

    @Suppress("DEPRECATION")
    fun receive(intent: Intent?): Boolean {
        if (intent?.action != Intent.ACTION_SEND || intent.type?.startsWith("image/") != true) return false
        val uri = if (Build.VERSION.SDK_INT >= 33) {
            intent.getParcelableExtra(Intent.EXTRA_STREAM, Uri::class.java)
        } else {
            intent.getParcelableExtra<Uri>(Intent.EXTRA_STREAM)
        } ?: return false
        if (uri.scheme != "content") return false
        sharedImage = uri
        channel.invokeMethod("imageShared", null)
        return true
    }

    private fun launch(intent: Intent, result: MethodChannel.Result) {
        try {
            activity.startActivity(intent)
            result.success(null)
        } catch (_: ActivityNotFoundException) {
            result.error("unavailable", null, null)
        }
    }

    @Suppress("DEPRECATION")
    private fun networkName(): String? {
        // Many Android versions redact the SSID. Use it only when existing permissions allow it.
        val wifi = activity.applicationContext.getSystemService(Context.WIFI_SERVICE) as? WifiManager
        return try {
            wifi?.connectionInfo?.ssid?.takeUnless { it.isEmpty() || it == WifiManager.UNKNOWN_SSID }
                ?.removeSurrounding("\"")
        } catch (_: SecurityException) {
            null
        }
    }

    @Suppress("DEPRECATION")
    private fun pickImage(result: MethodChannel.Result) {
        if (pickerResult != null) {
            result.error("picker_busy", null, null)
            return
        }
        val picker = Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
            addCategory(Intent.CATEGORY_OPENABLE)
            type = "image/*"
        }
        pickerResult = result
        try {
            activity.startActivityForResult(picker, imageRequest)
        } catch (_: ActivityNotFoundException) {
            pickerResult = null
            result.error("unavailable", null, null)
        }
    }

    fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?): Boolean {
        if (requestCode != imageRequest) return false
        val result = pickerResult ?: return true
        pickerResult = null
        val image = data?.data
        if (resultCode == Activity.RESULT_OK && image != null) read(image, result) else result.success(null)
        return true
    }

    private fun read(image: Uri, result: MethodChannel.Result) {
        Thread {
            val wifi = try {
                decode(image)
            } catch (_: Exception) {
                null
            }
            activity.runOnUiThread {
                if (wifi == null) {
                    result.error("no_wifi_qr", null, null)
                } else {
                    result.success(mapOf("ssid" to wifi.ssid, "password" to wifi.password, "type" to wifi.networkEncryption))
                }
            }
        }.start()
    }

    private fun decode(image: Uri): WifiParsedResult? {
        if (image.scheme != "content") return null
        val resolver = activity.contentResolver
        val options = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        resolver.openInputStream(image)?.use { BitmapFactory.decodeStream(it, null, options) }
        val size = maxOf(options.outWidth, options.outHeight)
        if (size <= 0) return null
        // A full-resolution screenshot can be much larger than the QR code needs.
        options.inSampleSize = 1
        while (size / options.inSampleSize > 2048) options.inSampleSize *= 2
        options.inJustDecodeBounds = false
        val bitmap = resolver.openInputStream(image)?.use { BitmapFactory.decodeStream(it, null, options) } ?: return null
        return try {
            val pixels = IntArray(bitmap.width * bitmap.height)
            bitmap.getPixels(pixels, 0, bitmap.width, 0, 0, bitmap.width, bitmap.height)
            val source = RGBLuminanceSource(bitmap.width, bitmap.height, pixels)
            val decoded = QRCodeReader().decode(BinaryBitmap(HybridBinarizer(source)), mapOf(DecodeHintType.TRY_HARDER to true))
            ResultParser.parseResult(decoded) as? WifiParsedResult
        } finally {
            bitmap.recycle()
        }
    }

    fun dispose() {
        pickerResult?.success(null)
        pickerResult = null
        sharedImage = null
        channel.setMethodCallHandler(null)
    }

    private companion object {
        const val imageRequest = 3168
    }
}
