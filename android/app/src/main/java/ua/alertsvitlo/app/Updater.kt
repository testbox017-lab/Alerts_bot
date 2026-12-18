package ua.alertsvitlo.app

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.provider.Settings
import androidx.core.content.FileProvider
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.Request
import java.io.File

/**
 * Обновление приложения из GitHub Releases: выпуски с тегом app-vX.Y.Z и файлом *.apk.
 * Ничего не делает в фоне — только по кнопке «Перевірити оновлення».
 */
object Updater {
    sealed class Check {
        data object UpToDate : Check()
        data object Building : Check()           // выпуск уже есть, а APK ещё собирается
        data class Found(val version: String, val apkUrl: String) : Check()
    }

    /** «1.2.10» → [1, 2, 10] для сравнения версий. */
    fun parts(v: String): List<Int> = v.removePrefix("app-v").split(".").map { it.toIntOrNull() ?: 0 }

    fun newer(a: String, b: String): Boolean {
        val x = parts(a)
        val y = parts(b)
        for (i in 0 until maxOf(x.size, y.size)) {
            val d = x.getOrElse(i) { 0 } - y.getOrElse(i) { 0 }
            if (d != 0) return d > 0
        }
        return false
    }

    private const val REPO = "https://github.com/testbox017-lab/Alerts_bot"

    /**
     * Последний выпуск — без api.github.com: у него лимит 60 запросов в час на IP без входа
     * (мобильный оператор даёт один IP многим, и проверка падала с HTTP 403).
     * github.com/…/releases/latest отвечает переадресацией на …/releases/tag/app-vX.Y.Z,
     * а APK лежит по постоянному адресу …/releases/download/app-vX.Y.Z/alerts-svitlo-X.Y.Z.apk.
     */
    suspend fun check(current: String): Check = withContext(Dispatchers.IO) {
        val noRedirect = Api.client.newBuilder().followRedirects(false).followSslRedirects(false).build()
        val location = noRedirect.newCall(Request.Builder().url("$REPO/releases/latest").head().build())
            .execute().use { r ->
                if (r.code !in 300..399) throw ApiError.Server(r.code)
                r.header("Location").orEmpty()
            }
        val tag = location.substringAfterLast("/tag/", "")
        if (!tag.startsWith("app-v")) return@withContext Check.UpToDate
        val version = tag.removePrefix("app-v")
        if (!newer(version, current)) return@withContext Check.UpToDate
        val apk = "$REPO/releases/download/$tag/alerts-svitlo-$version.apk"
        // выпуск создаётся вместе с APK, но на всякий случай: файла ещё нет — «ещё собирается»
        // github.com отвечает переадресацией на хранилище, если файл есть, и 404, если нет
        val ready = noRedirect.newCall(Request.Builder().url(apk).head().build()).execute().use { it.code in 300..399 }
        if (ready) Check.Found(version, apk) else Check.Building
    }

    suspend fun download(context: Context, url: String): File = withContext(Dispatchers.IO) {
        val dir = File(context.cacheDir, "updates").apply { mkdirs() }
        dir.listFiles()?.forEach { it.delete() }
        val file = File(dir, "update.apk")
        Api.client.newCall(Request.Builder().url(url).build()).execute().use { r ->
            if (!r.isSuccessful) throw ApiError.Server(r.code)
            file.outputStream().use { out -> r.body.byteStream().copyTo(out) }
        }
        file
    }

    /** true — установщик открыт; false — сначала нужно разрешить установку из этого приложения. */
    fun install(context: Context, file: File): Boolean {
        val pm = context.packageManager
        if (!pm.canRequestPackageInstalls()) {
            context.startActivity(
                Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:${context.packageName}"))
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            )
            return false
        }
        val uri = FileProvider.getUriForFile(context, "${context.packageName}.files", file)
        context.startActivity(
            Intent(Intent.ACTION_VIEW)
                .setDataAndType(uri, "application/vnd.android.package-archive")
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
        )
        return true
    }
}
