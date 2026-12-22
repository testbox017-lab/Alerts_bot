package ua.alertsvitlo.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class PushCardTest {
    @Test
    fun onlyAlarmsHidesEverythingElse() {
        val kinds = listOf(PushKind("alert", "🚨", true), PushKind("clear", "✅", true), PushKind("report", "📋", false))
        assertEquals(setOf("report"), quietKinds(kinds))
    }

    @Test
    fun probeStates() {
        val p = PushProbe("id", due = 30_000, got = 0)
        assertEquals(PushProbe.State.LOCK, p.state(1_000))
        assertEquals(PushProbe.State.WAIT, p.state(30_000))
        assertEquals(PushProbe.State.LOST, p.state(90_000))
        assertEquals(PushProbe.State.OK, p.copy(got = 31_300).state(99_000))
        assertEquals(1_300, p.copy(got = 31_300).took)
        assertEquals(PushProbe.State.SLOW, p.copy(got = 95_000).state(99_000))     // дошёл, но поздно
    }

    @Test
    fun knowsXiaomiPhones() {
        assertTrue(xiaomi("POCO") && xiaomi("Xiaomi"))
        assertFalse(xiaomi("Google"))
    }
}
