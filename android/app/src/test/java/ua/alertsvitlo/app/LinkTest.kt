package ua.alertsvitlo.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Ссылка подключения и сравнение версий. funnel задаём явно: тесты одни для обеих сборок. */
class LinkTest {
    private val uri = "alertsvitlo://link?t=T-_1&u=http%3A%2F%2F100.1.2.3%3A8081&f=https%3A%2F%2Fx.tail.ts.net%3A8443"

    @Test fun eachBuildTakesItsAddress() {
        assertEquals(LinkInfo("T-_1", "http://100.1.2.3:8081"), parseLink(uri, funnel = false))
        assertEquals(LinkInfo("T-_1", "https://x.tail.ts.net:8443"), parseLink(uri, funnel = true))
    }

    @Test fun linkInsideCopiedMessage() {
        assertEquals("T-_1", parseLink("📱 Відскануй цей код\n\n$uri\nще текст", funnel = false)?.token)
    }

    @Test fun notALink() {
        assertNull(parseLink("https://example.com/?t=1", funnel = false))
        assertNull(parseLink("alertsvitlo://link?u=http%3A%2F%2Fa", funnel = false))
        assertEquals(LinkInfo("T", null), parseLink("alertsvitlo://link?t=T", funnel = true))
        assertNull(parseLink("alertsvitlo://link?t=%ZZ", funnel = false))
    }

    @Test fun manualAddress() {
        assertEquals("http://100.1.2.3:8081", normUrl(" 100.1.2.3:8081/ ", funnel = false))
        assertEquals("https://x.ts.net", normUrl("x.ts.net", funnel = true))
        assertTrue(goodUrl("http://100.1.2.3:8081"))
        assertFalse(goodUrl("http://100.1.2.3:80811"))
        assertFalse(goodUrl("http://my server:80"))
    }

    @Test fun versions() {
        assertTrue(AppUpdate.newer("1.0.10", "1.0.9"))
        assertFalse(AppUpdate.newer("1.0.9", "1.0.10"))
        assertFalse(AppUpdate.newer("1.0.9", "1.0.9"))
    }
}
