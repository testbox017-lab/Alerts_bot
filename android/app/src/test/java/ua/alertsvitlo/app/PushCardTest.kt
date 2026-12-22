package ua.alertsvitlo.app

import org.junit.Assert.assertEquals
import org.junit.Test

class PushCardTest {
    @Test
    fun onlyAlarmsHidesEverythingElse() {
        val kinds = listOf(PushKind("alert", "🚨", true), PushKind("clear", "✅", true), PushKind("report", "📋", false))
        assertEquals(setOf("report"), quietKinds(kinds))
    }
}
