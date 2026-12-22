package ua.alertsvitlo.app

import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File

/** Последние ответы бота на телефоне. Файл одинаков во всех приложениях, как и Offline.kt. */
class OfflineTest {
    @get:Rule val tmp = TemporaryFolder()
    private val dir get() = Offline.dir(tmp.root)

    private fun text(o: Offline, path: String): String? = runBlocking {
        try { String(o.get(path).body) } catch (_: NotSaved) { null }
    }

    private fun put(o: Offline, path: String, s: String) = runBlocking { o.put(path, s.toByteArray()) }

    @Test fun keepsLastAnswerAndItsTime() {
        put(Offline(dir, "T"), "/a", "one")
        val o = Offline(dir, "T")               // приложение открыли заново
        assertEquals("one", text(o, "/a"))
        put(o, "/a", "two")
        assertEquals("two", text(o, "/a"))
        assertEquals(null, text(o, "/b"))
        assertTrue(System.currentTimeMillis() - runBlocking { o.get("/a") }.at < 60_000)
    }

    @Test fun otherPhoneTokenSeesNothing() {
        put(Offline(dir, "T"), "/a", "secret")
        assertEquals(null, text(Offline(dir, "OTHER"), "/a"))
    }

    @Test fun logoutErasesAndLateAnswerIsNotSaved() {
        val o = Offline(dir, "T")
        put(o, "/a", "one")
        Offline.wipe(tmp.root)
        put(o, "/a", "late")
        assertEquals(null, text(o, "/a"))
        assertTrue(dir.listFiles().isNullOrEmpty())
        put(Offline(dir, "T"), "/a", "new")     // подключились снова
        assertEquals("new", text(Offline(dir, "T"), "/a"))
    }

    @Test fun oldAndExtraAnswersAreDropped() {
        val o = Offline(dir, "T")
        put(o, "/old", "x")
        dir.listFiles()!!.single().setLastModified(System.currentTimeMillis() - Offline.MAX_AGE - 1000)
        assertEquals(null, text(o, "/old"))
        repeat(Offline.MAX_FILES + 5) { put(o, "/n$it", "x") }
        assertEquals(Offline.MAX_FILES, dir.listFiles()!!.count { it.name != "tmp" })
        assertTrue(File(dir, "tmp").exists().not())
    }
}
