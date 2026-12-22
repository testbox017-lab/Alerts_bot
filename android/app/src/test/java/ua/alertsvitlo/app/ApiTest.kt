package ua.alertsvitlo.app

import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeoutOrNull
import mockwebserver3.MockResponse
import mockwebserver3.MockWebServer
import mockwebserver3.SocketEffect
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import java.nio.file.Files
import java.util.concurrent.TimeUnit
import kotlin.system.measureTimeMillis

/** Сеть приложения: отмена, обрыв, повторы и разбор ответов — на настоящем OkHttp. */
class ApiTest {
    private val server = MockWebServer()
    private var rejected = 0

    @Before fun start() = server.start()
    @After fun stop() = server.close()

    private fun api() = Api(server.url("/").toString().trimEnd('/'), "TOK") { rejected++ }
    private fun answer(code: Int, body: String) = server.enqueue(MockResponse(code = code, body = body))
    private fun drop() =
        server.enqueue(MockResponse.Builder().onResponseStart(SocketEffect.CloseSocket()).build())

    private fun errorOf(block: suspend () -> Unit): Throwable? =
        runBlocking { runCatching { block() }.exceptionOrNull() }

    @Test fun sendsTokenAndReadsJson() = runBlocking {
        answer(200, """{"device":"POCO"}""")
        assertEquals("POCO", api().me().getString("device"))
        val r = server.takeRequest()
        assertEquals("Bearer TOK", r.headers["Authorization"])
        assertEquals("/api/v1/me", r.url.encodedPath)
    }

    @Test fun timeoutCancelsAtOnce() {
        server.enqueue(MockResponse.Builder().code(200).body("{}").headersDelay(5, TimeUnit.SECONDS).build())
        val ms = measureTimeMillis { assertNull(runBlocking { withTimeoutOrNull(300) { api().me() } }) }
        assertTrue("ждали $ms мс", ms < 3000)
    }

    @Test fun brokenPostIsNotRepeated() {
        drop()
        answer(200, "{}")
        assertTrue(errorOf { api().saveSettings(JSONObject().put("remind", 5)) } is ApiError.Network)
        assertEquals(1, server.requestCount)
    }

    @Test fun linkIsRepeatedOnce() = runBlocking {
        drop()
        answer(200, """{"token":"NEW"}""")
        assertEquals("NEW", api().link())
        assertEquals(2, server.requestCount)
    }

    @Test fun onlyBotCanRejectToken() {
        answer(401, "<html>Увійдіть у Wi-Fi</html>")
        assertTrue(errorOf { api().me() } is ApiError.Server)
        assertEquals(0, rejected)
        answer(401, """{"error":"bad_token"}""")
        assertTrue(errorOf { api().me() } is ApiError.BadToken)
        assertEquals(1, rejected)
    }

    @Test fun lastAnswersStayOnPhone() {
        val files = Files.createTempDirectory("offline").toFile()
        fun bot() = Api(server.url("/").toString().trimEnd('/'), "TOK", Offline(Offline.dir(files), "TOK"))
        assertTrue(errorOf { bot().saved().summary() } is NotSaved)
        answer(200, """{"n":1}""")
        runBlocking { bot().summary() }
        answer(500, "{}")                               // сбой — на телефоне прежний ответ
        assertTrue(errorOf { bot().summary() } is ApiError.Server)
        answer(200, "<html>портал</html>")              // и чужая страница его не портит
        assertTrue(errorOf { bot().summary() } is ApiError.Network)
        val asked = server.requestCount
        val phone = bot().saved()
        assertEquals(1, runBlocking { phone.summary() }.getInt("n"))
        assertTrue(System.currentTimeMillis() - phone.savedAt < 60_000)
        assertTrue(errorOf { phone.saveSettings(JSONObject()) } is NotSaved)
        assertEquals(asked, server.requestCount)        // без сети
        answer(200, "{}")
        runBlocking { bot().saveSettings(JSONObject()) }
        assertTrue(errorOf { bot().saved().summary() } is NotSaved)     // настройки другие — прежнее забыто
        files.deleteRecursively()
    }

    @Test fun pushTestCodes() = runBlocking {
        answer(200, """{"ok":true}""")
        assertEquals(200, api().pushTest("id", 30))
        assertEquals(30, JSONObject(server.takeRequest().body!!.utf8()).getInt("delay"))
        answer(404, "404: Not Found")
        assertEquals(404, api().pushTest("id", 0))
        answer(409, """{"error":"no_push"}""")
        assertEquals(409, api().pushTest("id", 0))
        answer(429, """{"error":"too_many_requests"}""")
        assertEquals(429, api().pushTest("id", 0))
        drop()
        assertEquals(0, api().pushTest("id", 0))
    }

    @Test fun otherAnswers() {
        answer(404, "404: Not Found")
        assertTrue(errorOf { api().link() } is ApiError.NotFound)
        answer(403, """{"error":"funnel_off"}""")
        assertTrue(errorOf { api().me() } is ApiError.FunnelOff)
        answer(403, """{"error":"read_only"}""")
        assertTrue(errorOf { api().me() } is ApiError.ReadOnly)
        answer(429, """{"error":"too_many_requests"}""")
        assertTrue(errorOf { api().me() } is ApiError.Busy)
        answer(200, "<html>портал</html>")
        assertTrue(errorOf { api().me() } is ApiError.Network)
        assertTrue(errorOf { Api("http://100.1.2.3:99999", "T").me() } is ApiError.BadUrl)
        assertEquals(0, rejected)
    }
}
