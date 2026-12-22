package ua.alertsvitlo.app

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.provider.Settings
import androidx.core.content.FileProvider
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.withContext
import okhttp3.Request
import java.io.File

/**
 * Обновление приложения из GitHub Releases. Основное приложение — выпуски app-vX.Y.Z
 * (alerts-svitlo-X.Y.Z.apk), сборка Funnel — funnel-vX.Y.Z (alerts-svitlo-funnel-X.Y.Z.apk).
 * Ничего не делает в фоне — только по кнопке «Перевірити оновлення».
 */
object Updater {
    sealed class Check {
        data object UpToDate : Check()
        data object Building : Check()           // выпуск уже есть, а APK ещё собирается
        data class Found(val version: String, val apkUrl: String) : Check()
    }

    /** «1.2.10» → [1, 2, 10] для сравнения версий. */
    fun parts(v: String): List<Int> = v.substringAfterLast("-v").split(".").map { it.toIntOrNull() ?: 0 }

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
        val version = (if (BuildConfig.FUNNEL) funnelVersion() else latestVersion(noRedirect))
            ?: return@withContext Check.UpToDate
        if (!newer(version, current)) return@withContext Check.UpToDate
        val apk = "$REPO/releases/download/${BuildConfig.RELEASE_PREFIX}$version/${BuildConfig.APK_NAME}-$version.apk"
        // выпуск создаётся вместе с APK, но на всякий случай: файла ещё нет — «ещё собирается»
        // github.com отвечает переадресацией на хранилище, если файл есть, и 404, если нет
        val ready = noRedirect.newCall(Request.Builder().url(apk).head().build()).execute().use { it.code in 300..399 }
        if (ready) Check.Found(version, apk) else Check.Building
    }

    /** Основное приложение: тег последнего выпуска («Latest» на GitHub — всегда app-v*). */
    private fun latestVersion(noRedirect: okhttp3.OkHttpClient): String? {
        val location = noRedirect.newCall(Request.Builder().url("$REPO/releases/latest").head().build())
            .execute().use { r ->
                if (r.code !in 300..399) throw ApiError.Server(r.code)
                r.header("Location").orEmpty()
            }
        val tag = location.substringAfterLast("/tag/", "")
        return if (tag.startsWith("app-v")) tag.removePrefix("app-v") else null
    }

    /**
     * Сборка Funnel: её выпуски не помечаются «Latest» (чтобы не сбить основное приложение),
     * поэтому номер последней версии лежит файлом в постоянном выпуске funnel-latest
     * (его обновляет android.yml). GET по ссылке на файл выпуска — переадресация на хранилище.
     */
    private fun funnelVersion(): String? =
        Api.client.newCall(Request.Builder().url("$REPO/releases/download/funnel-latest/funnel-version.txt").build())
            .execute().use { r ->
                if (!r.isSuccessful) throw ApiError.Server(r.code)
                r.body.string().trim().takeIf { Regex("""\d+\.\d+\.\d+""").matches(it) }
            }

    /**
     * Скачивает APK, сообщая прогресс (скачано, всего байт; всего = -1, если сервер не сказал),
     * и сверяет SHA-256 с файлом .sha256 из выпуска (его кладёт android.yml). Не совпало — ошибка.
     */
    suspend fun download(context: Context, url: String, onProgress: (Long, Long) -> Unit = { _, _ -> }): File =
        withContext(Dispatchers.IO) {
            val dir = File(context.cacheDir, "updates").apply { mkdirs() }
            dir.listFiles()?.forEach { it.delete() }
            val file = File(dir, "update.apk")
            val digest = java.security.MessageDigest.getInstance("SHA-256")
            Api.client.newCall(Request.Builder().url(url).build()).execute().use { r ->
                if (!r.isSuccessful) throw ApiError.Server(r.code)
                val total = r.body.contentLength()
                var done = 0L
                var shown = -1L
                r.body.byteStream().use { input ->
                    file.outputStream().use { out ->
                        val buf = ByteArray(64 * 1024)
                        while (true) {
                            val n = input.read(buf)
                            if (n < 0) break
                            ensureActive()      // ушли с экрана — докачивать незачем
                            out.write(buf, 0, n)
                            digest.update(buf, 0, n)
                            done += n
                            if (done - shown >= 64 * 1024 || done == total) { shown = done; onProgress(done, total) }
                        }
                    }
                }
            }
            val expected = runCatching {
                Api.client.newCall(Request.Builder().url("$url.sha256").build()).execute().use { r ->
                    if (r.isSuccessful) r.body.string().trim().substringBefore(" ").lowercase() else null
                }
            }.getOrNull()
            val actual = digest.digest().joinToString("") { "%02x".format(it) }
            if (expected != null && expected.length == 64 && expected != actual) {
                file.delete()
                throw IllegalStateException("SHA-256")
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
