package ua.alertsvitlo.app

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import mockwebserver3.Dispatcher
import mockwebserver3.MockResponse
import mockwebserver3.MockWebServer
import mockwebserver3.RecordedRequest
import okio.Buffer
import org.junit.After
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import java.io.File
import java.nio.file.Files
import java.security.MessageDigest
import java.util.concurrent.TimeUnit

/** Обновление приложения: ответы как у GitHub Releases, загрузка с прогрессом, SHA-256, отмена. */
class AppUpdateTest {
    private val server = MockWebServer()
    private val apk = ByteArray(500_000) { (it % 251).toByte() }
    private var sha = MessageDigest.getInstance("SHA-256").digest(apk).joinToString("") { "%02x".format(it) }
    private var slow = false
    private val dir: File = Files.createTempDirectory("upd").toFile()

    @Before fun start() {
        val path = "/releases/download/${UpdateSource.TAG}1.2.3/${UpdateSource.APK}-1.2.3"
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse = when (request.url.encodedPath) {
                "/releases/latest" -> MockResponse.Builder().code(302)
                    .addHeader("Location", "https://github.com/o/r/releases/tag/app-v1.2.3").build()
                "/releases/download/funnel-latest/funnel-version.txt" -> MockResponse(body = "1.2.3\n")
                "$path.apk" -> if (request.headers["Range"] != null) MockResponse.Builder().code(206).body("x")
                    .addHeader("Content-Range", "bytes 0-0/${apk.size}")
                    .addHeader("Last-Modified", "Tue, 22 Dec 2026 06:42:38 GMT").build()
                else MockResponse.Builder().body(Buffer().write(apk)).apply {
                    if (slow) throttleBody(1000, 1, TimeUnit.SECONDS)
                }.build()
                "$path.apk.sha256" -> MockResponse(body = "$sha  file.apk\n")
                "$path.txt" -> MockResponse(body = "• Новая карточка\n")
                else -> MockResponse(code = 404)
            }
        }
        server.start()
        AppUpdate.repo = server.url("/").toString().trimEnd('/')
    }

    @After fun stop() {
        server.close()
        dir.deleteRecursively()
        AppUpdate.repo = UpdateSource.REPO
    }

    @Test fun versionSizeDateAndNotes() = runBlocking {
        assertEquals("1.2.3", AppUpdate.latestVersion(funnel = false))
        assertEquals("1.2.3", AppUpdate.latestVersion(funnel = true))
        assertEquals(AppRelease("1.2.3", true, 500_000, 1_797_921_758_000, "• Новая карточка"), AppUpdate.details("1.2.3"))
        assertFalse(AppUpdate.details("9.9.9").ready)      // тег есть, APK ещё собирается
    }

    @Test fun downloadsWithProgress() = runBlocking {
        var last = 0L to 0L
        val f = AppUpdate.fetch(dir, AppRelease("1.2.3", true)) { d, t -> last = d to t }
        assertArrayEquals(apk, f.readBytes())
        assertEquals("${UpdateSource.APK}-1.2.3.apk", f.name)
        assertEquals(500_000L to 500_000L, last)
    }

    @Test fun brokenFileIsRejected() = runBlocking {
        sha = "0".repeat(64)
        val e = runCatching { AppUpdate.fetch(dir, AppRelease("1.2.3", true)) { _, _ -> } }.exceptionOrNull()
        assertTrue("$e", e is AppUpdate.BadHash)
        assertEquals(0, dir.listFiles()!!.size)
    }

    @Test fun cancelStopsDownload() = runBlocking {
        slow = true
        var error: Throwable? = null
        val job = launch {
            try {
                AppUpdate.fetch(dir, AppRelease("1.2.3", true)) { _, _ -> }
            } catch (e: CancellationException) {
                error = e
                throw e
            }
        }
        delay(700)
        job.cancel()
        job.join()
        assertTrue(error is CancellationException)
        assertFalse(File(dir, "${UpdateSource.APK}-1.2.3.apk").exists())
    }
}
