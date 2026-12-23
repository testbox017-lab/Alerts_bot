package ua.alertsvitlo.app

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class WidgetTest {
    private val summary = JSONObject(
        """{"power":[{"src":"chernihiv","queue":"1.1","oblast":"Чернігівська"},{"src":"kyiv","queue":"1.1","oblast":"Київська"},
            {"src":"kyiv","queue":"3.2","oblast":"Київська"},{"src":"odesa","queue":null,"oblast":"Одеська"}]}"""
    )

    @Test
    fun setupSurvivesSaving() {
        val s = WidgetSetup(alerts = false, power = true, queues = setOf("kyiv:3.2", "chernihiv:1.1"))
        assertEquals(s, WidgetSetup.parse(s.text()))
    }

    @Test
    fun withoutSetupEverythingIsShown() {
        for (text in listOf("", "не JSON")) assertEquals(WidgetSetup(), WidgetSetup.parse(text))
        assertEquals(listOf("chernihiv:1.1", "kyiv:1.1", "kyiv:3.2"), widgetQueues(summary, emptySet()).map(::queueKey))
    }

    @Test
    fun onlyChosenQueues() {
        // «1.1» есть у двух поставщиков: выбрана только киевская
        assertEquals(listOf("kyiv:1.1"), widgetQueues(summary, setOf("kyiv:1.1")).map(::queueKey))
    }

    @Test
    fun chosenQueueIsGoneFromChat() {
        assertEquals(3, widgetQueues(summary, setOf("lviv:5.1")).size)
        assertEquals(0, widgetQueues(JSONObject("{}"), setOf("lviv:5.1")).size)
    }

    @Test
    fun lockAfterMinuteInBackground() {
        AppLock.unlock()
        AppLock.onStop(now = 1_000)
        AppLock.shown(now = 1_000 + AppLock.GRACE_MS)       // звонок или выбор фото: ещё открыто
        assertTrue(AppLock.open)
        AppLock.onStop(now = 100_000)
        AppLock.shown(now = 100_001 + AppLock.GRACE_MS)
        assertFalse(AppLock.open)
    }
}
