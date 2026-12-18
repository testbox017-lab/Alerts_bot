package ua.alertsvitlo.app

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.provider.Settings
import androidx.core.content.FileProvider
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.Request
import org.json.JSONArray
import java.io.File

/**
 * Обновление приложения из GitHub Releases: выпуски с тегом app-vX.Y.Z и файлом *.apk.
 * Ничего не делает в фоне — только по кнопке «Перевірити оновлення».
 */
object Updater {
    private const val RELEASES = "https://api.github.com/repos/testbox017-lab/alerts_bot/releases?per_page=20"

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

    suspend fun check(current: String): Check = withContext(Dispatchers.IO) {
        val req = Request.Builder().url(RELEASES).header("Accept", "application/vnd.github+json").build()
        val body = Api.client.newCall(req).execute().use { r ->
            if (!r.isSuccessful) throw ApiError.Server(r.code)
            r.body.string()
        }
        val list = JSONArray(body)
        for (i in 0 until list.length()) {
            val rel = list.getJSONObject(i)
            val tag = rel.optString("tag_name")
            if (!tag.startsWith("app-v") || rel.optBoolean("draft") || rel.optBoolean("prerelease")) continue
            val version = tag.removePrefix("app-v")
            if (!newer(version, current)) return@withContext Check.UpToDate
            val assets = rel.optJSONArray("assets") ?: JSONArray()
            for (j in 0 until assets.length()) {
                val a = assets.getJSONObject(j)
                if (a.optString("name").endsWith(".apk")) {
                    return@withContext Check.Found(version, a.getString("browser_download_url"))
                }
            }
            return@withContext Check.Building
        }
        Check.UpToDate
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
