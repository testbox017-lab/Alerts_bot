package ua.alertsvitlo.app

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.LocalDate
import java.time.ZonedDateTime

class ScheduleTest {
    private fun queue(days: String) =
        queuesOf(JSONObject("""{"queues":[{"src":"chernihiv","oblast":null,"queue":"1.1","days":$days}]}""")).single()

    private fun at(s: String) = ZonedDateTime.parse("$s:00+02:00[Europe/Kyiv]")

    private val q = queue("""{"2026-12-23":[["00:00","02:30"]],"2026-12-22":[["09:00","12:00"],["22:00","24:00"]]}""")

    @Test fun midnightIsOneSpan() {
        assertNull(q.oblast)
        assertEquals(listOf("09:00", "22:00"), spans(q).map { it.from.toLocalTime().toString() })
        assertEquals(at("2026-12-23T02:30"), spans(q).last().to)
        assertEquals(300, offMinutes(q.days.getValue(LocalDate.of(2026, 12, 22))))
    }

    @Test fun nowAndNext() {
        assertEquals(PowerNow(false, at("2026-12-22T09:00")), powerNow(q, at("2026-12-22T08:00")))
        assertEquals(PowerNow(true, at("2026-12-22T12:00")), powerNow(q, at("2026-12-22T09:00")))
        assertEquals(PowerNow(false, at("2026-12-22T22:00")), powerNow(q, at("2026-12-22T12:00")))
        assertEquals(PowerNow(true, at("2026-12-23T02:30")), powerNow(q, at("2026-12-22T23:00")))
        assertEquals(PowerNow(false, null), powerNow(q, at("2026-12-23T03:00")))
        assertEquals(PowerNow(false, null), powerNow(queue("""{"2026-12-22":[]}"""), at("2026-12-22T03:00")))
    }

    @Test fun durations() {
        val t = at("2026-12-22T12:00")
        assertEquals(1, minutesLeft(t.minusSeconds(30), t))
        assertEquals(80, minutesLeft(t.minusMinutes(80), t))
        assertEquals(Dur(0, 1, 20), durOf(80))
        assertEquals(Dur(2, 3, 5), durOf(2 * 1440 + 185))
    }

    @Test fun zoomKeepsPictureInside() {
        assertEquals(0f, clampPan(500f, 1f, 1000), 0f)
        assertEquals(-500f, clampPan(-900f, 2f, 1000), 0f)
        assertEquals(200f, clampPan(200f, 2f, 1000), 0f)
    }

    @Test fun feedFilter() {
        assertTrue(FeedFilter.entries.all { f -> f == FeedFilter.All || !f.accepts("unknown") })
        assertTrue(FeedFilter.Alerts.accepts(null) && FeedFilter.Alerts.accepts("clear"))
        assertTrue(FeedFilter.Power.accepts("schedule") && FeedFilter.Other.accepts("report"))
        assertFalse(FeedFilter.Power.accepts("alert"))
        // каждый вид уведомлений попадает ровно в один фильтр
        Push.kinds.forEach { (k, _) -> assertEquals(1, FeedFilter.entries.count { it != FeedFilter.All && it.accepts(k) }) }
    }
}
