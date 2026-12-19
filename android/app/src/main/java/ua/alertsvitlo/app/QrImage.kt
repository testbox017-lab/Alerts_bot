package ua.alertsvitlo.app

import android.content.Context
import android.graphics.ImageDecoder
import android.net.Uri
import com.google.zxing.BarcodeFormat
import com.google.zxing.BinaryBitmap
import com.google.zxing.DecodeHintType
import com.google.zxing.MultiFormatReader
import com.google.zxing.RGBLuminanceSource
import com.google.zxing.common.HybridBinarizer
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/**
 * QR-код с картинки (снимок экрана Telegram с сообщением /app add) — когда команду отправили
 * с этого же телефона и камерой код не отсканировать. Тот же zxing, что и в сканере.
 */
object QrImage {
    private const val MAX_SIDE = 1600   // больше не нужно, а память на полноразмерный снимок тратить незачем

    suspend fun decode(context: Context, uri: Uri): String? = withContext(Dispatchers.Default) {
        runCatching {
            val src = ImageDecoder.createSource(context.contentResolver, uri)
            val bmp = ImageDecoder.decodeBitmap(src) { decoder, info, _ ->
                decoder.allocator = ImageDecoder.ALLOCATOR_SOFTWARE   // из «железного» bitmap пиксели не прочитать
                val side = maxOf(info.size.width, info.size.height)
                if (side > MAX_SIDE) {
                    val k = MAX_SIDE.toFloat() / side
                    decoder.setTargetSize((info.size.width * k).toInt(), (info.size.height * k).toInt())
                }
            }
            val px = IntArray(bmp.width * bmp.height)
            bmp.getPixels(px, 0, bmp.width, 0, 0, bmp.width, bmp.height)
            val bitmap = BinaryBitmap(HybridBinarizer(RGBLuminanceSource(bmp.width, bmp.height, px)))
            val hints = mapOf(
                DecodeHintType.POSSIBLE_FORMATS to listOf(BarcodeFormat.QR_CODE),
                DecodeHintType.TRY_HARDER to true,
            )
            MultiFormatReader().decode(bitmap, hints).text
        }.getOrNull()
    }
}
