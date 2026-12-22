package ua.alertsvitlo.app

// Раздел «⬆️ Обновление приложения». Файл одинаковый во всех приложениях ботов («Монитор», «Тревоги и свет»,
// «Погода») — отличается только строка package. Своё у приложения — UpdateSource.kt и строки upd_* в ресурсах.
// Меняете здесь — перенесите в остальные репозитории.

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.provider.Settings
import androidx.annotation.StringRes
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.relocation.BringIntoViewRequester
import androidx.compose.foundation.relocation.bringIntoViewRequester
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.core.content.FileProvider
import androidx.lifecycle.compose.LifecycleResumeEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import okhttp3.Call
import okhttp3.Callback
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import java.io.File
import java.io.IOException
import java.security.MessageDigest
import java.time.Instant
import java.time.ZoneId
import java.time.ZonedDateTime
import java.time.format.DateTimeFormatter
import java.util.concurrent.TimeUnit

/** Последний выпуск на GitHub. ready — APK уже приложен; size — байт, released — когда выложен (мс), 0 — неизвестно. */
data class AppRelease(
    val version: String, val ready: Boolean, val size: Long = 0, val released: Long = 0, val notes: String = "",
)

enum class UpdateStep { IDLE, CHECKING, LATEST, BUILDING, FOUND, DOWNLOADING, READY, OPENED }

data class UpdateState(
    val step: UpdateStep = UpdateStep.IDLE,
    val release: AppRelease? = null,
    @param:StringRes val error: Int? = null,
    val done: Long = 0,
    val total: Long = 0,
    val speed: Long = 0,            // байт в секунду
    val checkedAt: Long = 0,
    val autoInstall: Boolean = false,
)

/**
 * Обновление из GitHub Releases. Не через api.github.com: там без входа 60 запросов в час на IP, а у мобильного
 * оператора IP общий. Номер — из переадресации releases/latest (у Funnel — из funnel-latest/funnel-version.txt),
 * размер и дата — из ответа на запрос первого байта APK. Состояние общее для приложения: загрузка не прерывается
 * при переходе на другую вкладку. В фоне само ничего не проверяется.
 */
object AppUpdate {
    val state = MutableStateFlow(UpdateState())

    /** «Открыть» на карточке о новой версии: прокрутить «Ещё» к этому разделу. */
    val focus = MutableStateFlow(false)

    internal var repo = UpdateSource.REPO      // тесты подставляют свой сервер
    private val scope by lazy { CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate) }
    private var job: Job? = null
    private const val DAY_MS = 24 * 60 * 60 * 1000L
    private const val FRESH_MS = 60_000L

    class BadHash : Exception("sha256")

    private val http = OkHttpClient.Builder()
        .connectTimeout(10, TimeUnit.SECONDS).readTimeout(30, TimeUnit.SECONDS).build()

    /** Отмена корутины сразу обрывает связь; [read] читает ответ в сетевом потоке. */
    private suspend fun <T> call(request: Request, redirects: Boolean = true, read: (Response) -> T): T {
        val call = http.newBuilder().followRedirects(redirects).followSslRedirects(redirects).build().newCall(request)
        return suspendCancellableCoroutine { cont ->
            cont.invokeOnCancellation { call.cancel() }
            call.enqueue(object : Callback {
                override fun onFailure(call: Call, e: IOException) = cont.resumeWith(Result.failure(e))
                override fun onResponse(call: Call, response: Response) =
                    cont.resumeWith(runCatching { response.use(read) })
            })
        }
    }

    private fun get(url: String) = Request.Builder().url(url).build()
    private fun text(r: Response): String? = if (r.isSuccessful) r.body!!.string().trim() else null

    fun apkUrl(version: String) =
        "$repo/releases/download/${UpdateSource.TAG}$version/${UpdateSource.APK}-$version.apk"

    /** a новее b? Сравниваются числа «x.y.z», суффикс -debug не мешает. */
    fun newer(a: String, b: String): Boolean {
        fun parts(v: String) = v.substringBefore('-').split('.').map { it.toIntOrNull() ?: 0 }
        val x = parts(a)
        val y = parts(b)
        for (i in 0 until maxOf(x.size, y.size)) {
            val d = x.getOrElse(i) { 0 } - y.getOrElse(i) { 0 }
            if (d != 0) return d > 0
        }
        return false
    }

    private val VERSION = Regex("""\d+\.\d+\.\d+""")

    /** Номер последнего выпуска; IOException — GitHub недоступен или ответил не то. */
    internal suspend fun latestVersion(funnel: Boolean = BuildConfig.FUNNEL): String {
        val v = if (funnel) call(get("$repo/releases/download/funnel-latest/funnel-version.txt"), read = ::text)
        else call(Request.Builder().url("$repo/releases/latest").head().build(), redirects = false) {
            it.header("Location")?.substringAfter("/tag/app-v", "")
        }
        return v?.takeIf { VERSION.matches(it) } ?: throw IOException("no release")
    }

    /** Что лежит в выпуске: есть ли APK, его размер и дата, список изменений (файла может не быть). */
    internal suspend fun details(version: String): AppRelease {
        // HEAD хранилище GitHub не принимает, поэтому GET одного байта: размер — в Content-Range
        val req = get(apkUrl(version)).newBuilder().header("Range", "bytes=0-0").build()
        val r = call(req) { r ->
            if (r.code == 404) return@call AppRelease(version, ready = false)
            if (!r.isSuccessful) throw IOException("HTTP ${r.code}")
            val size = r.header("Content-Range")?.substringAfter('/')?.toLongOrNull()
                ?: r.header("Content-Length")?.toLongOrNull()?.takeIf { r.code == 200 } ?: 0
            AppRelease(version, true, size, r.headers.getDate("Last-Modified")?.time ?: 0)
        }
        if (!r.ready) return r
        val notes = try {
            call(get(apkUrl(version).removeSuffix(".apk") + ".txt"), read = ::text)
        } catch (_: IOException) {
            null
        }
        return r.copy(notes = notes.orEmpty().take(1500))
    }

    private fun dir(ctx: Context) = File(ctx.cacheDir, "updates")
    private fun apk(dir: File, version: String) = File(dir, "${UpdateSource.APK}-$version.apk")

    /** Скачать APK и сверить SHA-256. Готовый файл появляется под своим именем только после проверки. */
    internal suspend fun fetch(dir: File, release: AppRelease, onProgress: (Long, Long) -> Unit): File {
        val url = apkUrl(release.version)
        val expected = call(get("$url.sha256"), read = ::text)?.split(Regex("\\s+"))?.first()?.lowercase()
            ?: throw IOException("no sha256")
        withContext(Dispatchers.IO) {
            dir.mkdirs()
            dir.listFiles()?.forEach { it.delete() }
        }
        val part = File(dir, "download.part")
        val sha = call(get(url)) { r ->
            if (!r.isSuccessful) throw IOException("HTTP ${r.code}")
            val total = r.body!!.contentLength().takeIf { it > 0 } ?: release.size
            val md = MessageDigest.getInstance("SHA-256")
            var done = 0L
            r.body!!.byteStream().use { input ->
                part.outputStream().use { out ->
                    val buf = ByteArray(64 * 1024)
                    while (true) {
                        val n = input.read(buf)
                        if (n < 0) break
                        out.write(buf, 0, n)
                        md.update(buf, 0, n)
                        done += n
                        onProgress(done, total)
                    }
                }
            }
            md.digest().joinToString("") { "%02x".format(it) }
        }
        if (sha != expected) {
            part.delete()
            throw BadHash()
        }
        val file = apk(dir, release.version)
        if (!part.renameTo(file)) throw IOException("rename")
        return file
    }

    private fun busy() = state.value.step == UpdateStep.CHECKING || state.value.step == UpdateStep.DOWNLOADING

    /** Проверить; [force] = false — при открытии раздела: не чаще раза в минуту. */
    fun check(ctx: Context, force: Boolean = true) {
        val before = state.value
        if (busy() || (!force && System.currentTimeMillis() - before.checkedAt in 0..FRESH_MS)) return
        val app = ctx.applicationContext
        state.value = before.copy(step = UpdateStep.CHECKING, error = null)
        job = scope.launch {
            try {
                val version = latestVersion()
                val now = System.currentTimeMillis()
                if (!newer(version, BuildConfig.VERSION_NAME)) {
                    withContext(Dispatchers.IO) { dir(app).listFiles()?.forEach { it.delete() } }
                    state.value = UpdateState(UpdateStep.LATEST, checkedAt = now)
                    return@launch
                }
                val r = details(version)
                val saved = withContext(Dispatchers.IO) { apk(dir(app), version).length() }
                val step = when {
                    !r.ready -> UpdateStep.BUILDING
                    saved > 0 && saved == r.size -> UpdateStep.READY     // уже скачан и проверен
                    else -> UpdateStep.FOUND
                }
                state.value = UpdateState(step, r, checkedAt = now)
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                // прежний результат остаётся, рядом — причина
                val old = if (before.release?.ready == true) before.step else UpdateStep.IDLE
                state.value = before.copy(step = old, error = R.string.upd_no_network)
            }
        }
    }

    fun download(ctx: Context) {
        val release = state.value.release ?: return
        if (busy()) return
        val dir = dir(ctx.applicationContext)
        state.update { it.copy(step = UpdateStep.DOWNLOADING, error = null, done = 0, total = release.size, speed = 0) }
        job = scope.launch {
            try {
                var at = System.nanoTime()
                var from = 0L
                var speed = 0L
                var shown = at
                fetch(dir, release) { done, total ->
                    val now = System.nanoTime()
                    if (now - at >= 500_000_000L) {        // скорость — за последние полсекунды, сглаженная
                        val s = (done - from) * 1_000_000_000L / (now - at)
                        speed = if (speed == 0L) s else (speed + s) / 2
                        at = now
                        from = done
                    }
                    if (now - shown >= 100_000_000L || done == total) {
                        shown = now
                        state.update {
                            if (it.step == UpdateStep.DOWNLOADING) it.copy(done = done, total = total, speed = speed) else it
                        }
                    }
                }
                state.update { it.copy(step = UpdateStep.READY, autoInstall = true) }
            } catch (e: CancellationException) {
                throw e
            } catch (_: BadHash) {
                state.update { it.copy(step = UpdateStep.FOUND, error = R.string.upd_bad_hash) }
            } catch (_: Exception) {
                state.update { it.copy(step = UpdateStep.FOUND, error = R.string.upd_dl_failed) }
            }
        }
    }

    fun cancel() {
        job?.cancel()
        state.update { if (it.step == UpdateStep.DOWNLOADING) it.copy(step = UpdateStep.FOUND, error = null) else it }
    }

    /** Открыть системный установщик; нет разрешения — открыть его настройку, файл остаётся скачанным. */
    fun install(ctx: Context) {
        val release = state.value.release ?: return
        val file = apk(dir(ctx), release.version)
        if (!file.exists()) {          // Android почистил кэш
            state.update { it.copy(step = UpdateStep.FOUND, autoInstall = false) }
            return
        }
        if (!ctx.packageManager.canRequestPackageInstalls()) {
            state.update { it.copy(step = UpdateStep.READY, error = R.string.upd_allow, autoInstall = false) }
            ctx.startActivity(
                Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:" + ctx.packageName))
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            )
            return
        }
        state.update { it.copy(step = UpdateStep.OPENED, error = null, autoInstall = false) }
        ctx.startActivity(
            Intent(Intent.ACTION_VIEW)
                .setDataAndType(
                    FileProvider.getUriForFile(ctx, ctx.packageName + ".files", file),
                    "application/vnd.android.package-archive",
                )
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
        )
    }

    /** Раз в сутки при открытии приложения: номер новой версии для карточки сверху или null. */
    suspend fun daily(ctx: Context): String? {
        val prefs = ctx.getSharedPreferences("updates", Context.MODE_PRIVATE)
        val now = System.currentTimeMillis()
        if (now - prefs.getLong("checked", 0) in 0 until DAY_MS) return null
        return try {
            val v = latestVersion()
            val new = newer(v, BuildConfig.VERSION_NAME)
            if (new && !details(v).ready) return null      // ещё собирается — проверим в следующий раз
            prefs.edit().putLong("checked", now).apply()
            v.takeIf { new }
        } catch (_: IOException) {
            null
        }
    }
}

private val DATE_TIME = DateTimeFormatter.ofPattern("dd.MM.yyyy HH:mm")
private val CLOCK = DateTimeFormatter.ofPattern("HH:mm")
private fun local(ms: Long): ZonedDateTime = Instant.ofEpochMilli(ms).atZone(ZoneId.systemDefault())

@Composable
private fun mb(bytes: Long) = stringResource(R.string.upd_mb, bytes / 1048576.0)

@Composable
private fun Small(text: String, error: Boolean = false) = Text(
    text, style = MaterialTheme.typography.bodySmall,
    color = if (error) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant,
)

/** Раздел на вкладке «Ещё». [ready] — всё выше уже загрузилось: можно прокручивать сюда. */
@Composable
fun UpdateCard(ready: Boolean = true) {
    val ctx = LocalContext.current
    val s by AppUpdate.state.collectAsStateWithLifecycle()
    val focus by AppUpdate.focus.collectAsStateWithLifecycle()
    val view = remember { BringIntoViewRequester() }
    LaunchedEffect(Unit) { AppUpdate.check(ctx, force = false) }
    LaunchedEffect(focus, ready, s.step) {
        if (!focus || !ready || s.step == UpdateStep.CHECKING) return@LaunchedEffect
        withFrameNanos { }          // до первого кадра прокручивать ещё нечего
        view.bringIntoView()
        AppUpdate.focus.value = false
    }
    // Установщик открывается, только когда раздел на экране: докачалось в фоне — откроется при возврате
    LifecycleResumeEffect(s.step, s.autoInstall) {
        if (s.step == UpdateStep.READY && s.autoInstall) AppUpdate.install(ctx)
        onPauseOrDispose { }
    }
    val installed = remember {
        val info = ctx.packageManager.getPackageInfo(ctx.packageName, 0)
        File(ctx.applicationInfo.sourceDir).length() to info.lastUpdateTime
    }
    Card(Modifier.fillMaxWidth().bringIntoViewRequester(view)) {
        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(stringResource(R.string.upd_title), style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold)
            Text(stringResource(R.string.upd_installed, BuildConfig.VERSION_NAME))
            Small(stringResource(R.string.upd_installed_info, mb(installed.first), local(installed.second).format(DATE_TIME)))
            val r = s.release
            if (r != null) {
                Text(stringResource(R.string.upd_available, r.version), fontWeight = FontWeight.Bold)
                if (r.ready) Small(
                    listOfNotNull(
                        r.size.takeIf { it > 0 }?.let { mb(it) },
                        r.released.takeIf { it > 0 }?.let { stringResource(R.string.upd_released, local(it).format(DATE_TIME)) },
                    ).joinToString(" · ")
                )
                if (r.notes.isNotEmpty()) {
                    Text(stringResource(R.string.upd_notes), style = MaterialTheme.typography.titleSmall)
                    Small(r.notes)
                }
            }
            when (s.step) {
                UpdateStep.CHECKING -> {
                    LinearProgressIndicator(Modifier.fillMaxWidth())
                    Small(stringResource(R.string.upd_checking))
                }
                UpdateStep.LATEST -> Text(stringResource(R.string.upd_latest))
                UpdateStep.BUILDING -> Text(stringResource(R.string.upd_building))
                UpdateStep.DOWNLOADING -> Progress(s)
                UpdateStep.READY -> Text(stringResource(R.string.upd_ready))
                UpdateStep.OPENED -> Text(stringResource(R.string.upd_confirm))
                else -> { }
            }
            s.error?.let {
                Small(
                    stringResource(it) + if (it == R.string.upd_allow) "" else "\n" +
                        UpdateSource.REPO.removePrefix("https://") + "/releases/" +
                        if (BuildConfig.FUNNEL) "tag/funnel-latest" else "latest",
                    error = true,
                )
            }
            when (s.step) {
                UpdateStep.FOUND -> Button(onClick = { AppUpdate.download(ctx) }, modifier = Modifier.fillMaxWidth()) {
                    Text(stringResource(R.string.upd_download, r?.version.orEmpty()))
                }
                UpdateStep.READY, UpdateStep.OPENED ->
                    Button(onClick = { AppUpdate.install(ctx) }, modifier = Modifier.fillMaxWidth()) {
                        Text(stringResource(R.string.upd_install, r?.version.orEmpty()))
                    }
                UpdateStep.DOWNLOADING -> OutlinedButton(onClick = { AppUpdate.cancel() }, modifier = Modifier.fillMaxWidth()) {
                    Text(stringResource(R.string.upd_cancel))
                }
                else -> { }
            }
            if (s.step != UpdateStep.DOWNLOADING) OutlinedButton(
                onClick = { AppUpdate.check(ctx) }, enabled = s.step != UpdateStep.CHECKING, modifier = Modifier.fillMaxWidth(),
            ) { Text(stringResource(R.string.upd_check)) }
            if (s.checkedAt > 0) Small(stringResource(R.string.upd_checked_at, local(s.checkedAt).let {
                if (it.toLocalDate() == ZonedDateTime.now().toLocalDate()) it.format(CLOCK) else it.format(DATE_TIME)
            }))
            if (BuildConfig.DEBUG) Small(stringResource(R.string.upd_debug))
        }
    }
}

/** Полоса загрузки: «1,4 МБ из 3,2 МБ · 44%» и «2,1 МБ/с · осталось 1 с». */
@Composable
private fun Progress(s: UpdateState) {
    if (s.total > 0) {
        LinearProgressIndicator(progress = { s.done.toFloat() / s.total }, modifier = Modifier.fillMaxWidth())
        Text(stringResource(R.string.upd_progress, mb(s.done), mb(s.total), (s.done * 100 / s.total).toInt()))
    } else {
        LinearProgressIndicator(Modifier.fillMaxWidth())
        Text(mb(s.done))
    }
    if (s.speed > 0) {
        val left = ((s.total - s.done) / s.speed).coerceAtLeast(0).toInt() + 1
        Small(
            stringResource(R.string.upd_speed, mb(s.speed)) + if (s.total <= 0) "" else " · " +
                if (left < 60) stringResource(R.string.upd_left_s, left) else stringResource(R.string.upd_left_m, left / 60 + 1)
        )
    }
}

/** Карточка сверху экрана: «⬆️ Вышла версия приложения X · Открыть · ✕». */
@Composable
fun UpdateBanner(version: String, onOpen: () -> Unit, onClose: () -> Unit) {
    Card(Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 6.dp)) {
        Row(Modifier.padding(start = 12.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(stringResource(R.string.upd_banner, version), Modifier.weight(1f))
            TextButton(onClick = { AppUpdate.focus.value = true; onOpen() }) { Text(stringResource(R.string.upd_open)) }
            TextButton(onClick = onClose) { Text("✕") }
        }
    }
}
