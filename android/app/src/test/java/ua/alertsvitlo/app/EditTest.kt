package ua.alertsvitlo.app

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.LocalDate
import java.time.ZoneId

class EditTest {
    private val ni = "Ніжинський район"
    private val ba = "Бахмацька територіальна громада"
    private val st = JSONObject("""{"oblasts":["Ч","К"],"power":{},"raions":{"Ч":[["$ni","$ba"]]},"raion_typed":["Мена"]}""")

    @Test fun raionToggle() {
        val h = Place(ni, ba)
        assertEquals("Бахмацька громада", h.title)
        assertEquals(listOf(h), toggle(emptyList(), h))
        assertEquals(emptyList<Place>(), toggle(listOf(h), h))
        // весь район заменяет свои громады, чужие не трогает
        val other = Place("Інший район", "Х")
        assertEquals(listOf(other, Place(ni)), toggle(listOf(h, other), Place(ni)))
    }

    @Test fun onlyChangedRaionsAreSent() {
        val d = draftOf(st)
        assertEquals(mapOf("Ч" to listOf(Place(ni, ba))), d.raions)
        assertEquals(0, changes(d, d.copy(raions = d.raions + ("К" to emptyList()))).length())
        assertEquals("""{"К":[["Р",""]]}""", changes(d, d.copy(raions = d.raions + ("К" to listOf(Place("Р"))))).getJSONObject("raions").toString())
        assertEquals("""{"Ч":[]}""", changes(d, d.copy(raions = emptyMap())).getJSONObject("raions").toString())
        // область убрали — её районы бот уберёт сам
        assertEquals(setOf("oblasts"), changes(d, d.copy(oblasts = listOf("К"), raions = emptyMap())).keys().asSequence().toSet())
        assertEquals("[]", changes(d, d.copy(typed = emptyList())).getJSONArray("raion_typed").toString())
        // старый бот этих полей не присылает
        assertEquals(emptyMap<String, List<Place>>(), draftOf(JSONObject("""{"oblasts":["Ч"]}""")).raions)
    }

    @Test fun cuts() {
        assertEquals("24:00", hhmm(1440))
        assertEquals(listOf(Cut(60, 240), Cut(600, 720)), merged(listOf(Cut(600, 720), Cut(60, 180), Cut(120, 240))))
        assertEquals(listOf(Cut(0, 120)), merged(listOf(Cut(60, 120), Cut(0, 60))))
        assertEquals(Cut(1080, 1200), nextCut(emptyList()))
        assertEquals(Cut(1380, 1440), nextCut(listOf(Cut(1200, 1380))))
        assertTrue(nextCut(listOf(Cut(1200, 1440))).ok)
        assertFalse(Cut(120, 60).ok)
    }

    @Test fun manualDays() {
        val q = queuesOf(JSONObject("""{"queues":[{"queue":"1.1","days":{},"main":true,"manual":["2026-12-22"]},{"queue":"2.1"}]}"""))
        assertEquals(setOf(LocalDate.of(2026, 12, 22)), q[0].manual)
        assertTrue(q[0].main && !q[1].main && q[1].manual.isEmpty())
    }

    @Test fun loudOnlyForAlertStart() {
        assertTrue(Push.isLoud("alert", silent = false, on = true))
        assertTrue(Push.isLoud("новий вид", silent = false, on = true))     // без вида — считаем тревогой
        assertFalse(Push.isLoud("alert", silent = false, on = false))
        assertFalse(Push.isLoud("alert", silent = true, on = true))
        listOf("clear", "power", "schedule", "report", "action").forEach { assertFalse(Push.isLoud(it, silent = false, on = true)) }
    }

    @Test fun tile() {
        val d = JSONObject("""{"items":[{"oblast_name":"Ч","level":"part"},{"oblast_name":"К","level":"part"},{"oblast_name":"Ч","level":"whole"}]}""")
        assertEquals(listOf("🔴 Ч", "🟡 К"), tileOblasts(d))
        val z = ZoneId.of("Europe/Kyiv")
        assertEquals("02:00", tileTime(0, 3600_000, ZoneId.of("GMT+2")))
        assertEquals("01.01 03:00", tileTime(0, 3 * 86400_000L, z))
    }
}
