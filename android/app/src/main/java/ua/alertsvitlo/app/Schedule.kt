package ua.alertsvitlo.app

import org.json.JSONArray
import org.json.JSONObject
import java.time.Duration
import java.time.LocalDate
import java.time.LocalTime
import java.time.ZoneId
import java.time.ZonedDateTime

// График света и длительности: чистые функции без Android, проверяются в ScheduleTest.

val KYIV: ZoneId = ZoneId.of("Europe/Kyiv")

/** Отрезок без света. */
data class Span(val from: ZonedDateTime, val to: ZonedDateTime)

/** График одной очереди (GET /power → queues[]). days: день → интервалы без света в минутах от полуночи;
 *  дня нет — графика на него нет, пустой список — отключений не будет. */
data class Queue(
    val src: String?, val oblast: String?, val queue: String?,
    val days: Map<LocalDate, List<IntRange>>,
    val reference: Boolean,     // график для справки (Херсон): когда его применяют, неизвестно
    val main: Boolean = false,  // очередь главной области: на неё действуют ручные правки
    val manual: Set<LocalDate> = emptySet(),    // дни, исправленные вручную
)

/** «09:30» → 570, «24:00» → 1440. */
fun minuteOf(hhmm: String): Int = hhmm.split(":").let { it[0].toInt() * 60 + it[1].toInt() }

fun queuesOf(d: JSONObject): List<Queue> {
    val a = d.optJSONArray("queues") ?: JSONArray()
    return (0 until a.length()).map { a.getJSONObject(it) }.map { q ->
        val days = q.optJSONObject("days") ?: JSONObject()
        Queue(
            q.str("src"), q.str("oblast"), q.str("queue"),
            days.keys().asSequence().associate { day ->
                val iv = days.getJSONArray(day)
                LocalDate.parse(day) to (0 until iv.length()).map { iv.getJSONArray(it) }
                    .map { minuteOf(it.getString(0))..minuteOf(it.getString(1)) }
            }.toSortedMap(),
            q.optBoolean("reference"),
            q.optBoolean("main"),
            q.optJSONArray("manual").strings().map(LocalDate::parse).toSet(),
        )
    }
}

private fun at(day: LocalDate, minute: Int): ZonedDateTime =
    if (minute >= 1440) day.plusDays(1).atStartOfDay(KYIV)
    else day.atTime(LocalTime.of(minute / 60, minute % 60)).atZone(KYIV)

/** Отрезки всех дней подряд; через полночь — одним (22:00–24:00 и 00:00–02:00). */
fun spans(q: Queue): List<Span> {
    val out = mutableListOf<Span>()
    q.days.flatMap { (day, iv) -> iv.map { Span(at(day, it.first), at(day, it.last)) } }
        .sortedBy { it.from }
        .forEach { s ->
            val last = out.lastOrNull()
            if (last != null && !s.from.isAfter(last.to)) {
                if (s.to.isAfter(last.to)) out[out.size - 1] = last.copy(to = s.to)
            } else out += s
        }
    return out
}

/** Что со светом сейчас: [off] — нет; [until] — когда изменится (null — по графику не видно). */
data class PowerNow(val off: Boolean, val until: ZonedDateTime?)

fun powerNow(q: Queue, now: ZonedDateTime): PowerNow {
    val all = spans(q)
    all.firstOrNull { !it.from.isAfter(now) && it.to.isAfter(now) }?.let { return PowerNow(true, it.to) }
    return PowerNow(false, all.firstOrNull { it.from.isAfter(now) }?.from)
}

/** Сколько минут осталось, вверх: за 30 секунд до включения — «1 мин», а не «0». */
fun minutesLeft(now: ZonedDateTime, to: ZonedDateTime): Long =
    (Duration.between(now, to).seconds + 59).coerceAtLeast(0) / 60

fun offMinutes(iv: List<IntRange>): Int = iv.sumOf { it.last - it.first }

/** Длительность: дни, часы, минуты; у многодневной минуты не нужны. */
data class Dur(val days: Long, val hours: Long, val minutes: Long)

fun durOf(minutes: Long): Dur = Dur(minutes / 1440, minutes % 1440 / 60, minutes % 60)
