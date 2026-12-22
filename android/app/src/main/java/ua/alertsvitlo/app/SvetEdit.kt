package ua.alertsvitlo.app

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.FilterChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch
import java.time.LocalDate
import java.time.format.DateTimeFormatter

// Ручная правка графика (как /svet в боте): сегодня или завтра, очереди главной области.

/** Отрезок без света в правке, минуты от полуночи; пока правят, конец может быть раньше начала. */
data class Cut(val from: Int, val to: Int) {
    val ok: Boolean get() = from < to
}

fun hhmm(minute: Int): String = "%02d:%02d".format(java.util.Locale.ROOT, minute / 60, minute % 60)

/** По порядку, пересекающиеся и соседние — одним. */
fun merged(cuts: List<Cut>): List<Cut> {
    val out = mutableListOf<Cut>()
    cuts.sortedBy { it.from }.forEach { c ->
        val last = out.lastOrNull()
        if (last != null && c.from <= last.to) out[out.size - 1] = Cut(last.from, maxOf(last.to, c.to)) else out += c
    }
    return out
}

/** Новый отрезок: после последнего, по умолчанию вечером. */
fun nextCut(cuts: List<Cut>): Cut {
    val from = cuts.maxOfOrNull { it.to }?.takeIf { it < 1440 } ?: if (cuts.isEmpty()) 18 * 60 else 0
    return Cut(from, minOf(from + 120, 1440))
}

private const val STEP = 30
private val DAY_NAME = DateTimeFormatter.ofPattern("dd.MM")

/** [onDone] — текст итога или null, если передумали. */
@Composable
fun SvetEditor(api: Api, prefs: Prefs, queues: List<Queue>, today: LocalDate, onDone: (String?) -> Unit) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val main = queues.filter { it.main }
    var day by remember { mutableStateOf(today) }
    var cuts by remember(day) {
        mutableStateOf(main.firstNotNullOfOrNull { it.days[day] }.orEmpty().map { Cut(it.first, it.last) })
    }
    var send by remember { mutableStateOf<Pair<String, List<Cut>?>?>(null) }     // что спросить и что отправить
    var error by remember { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf(false) }
    val dayText = "${stringResource(if (day == today) R.string.today else R.string.tomorrow)} ${day.format(DAY_NAME)}"

    BackHandler { onDone(null) }
    Page {
        Text(stringResource(R.string.svet_title), style = MaterialTheme.typography.titleMedium)
        Text(
            stringResource(R.string.svet_text, main.mapNotNull { it.queue }.joinToString(", ").ifEmpty { "—" }),
            style = MaterialTheme.typography.bodySmall,
        )
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            listOf(today to R.string.today, today.plusDays(1) to R.string.tomorrow).forEach { (d, name) ->
                FilterChip(selected = d == day, onClick = { day = d; error = null }, label = { Text("${stringResource(name)} ${d.format(DAY_NAME)}") })
            }
        }
        if (cuts.isEmpty()) Text(stringResource(R.string.svet_none))
        cuts.forEachIndexed { i, c ->
            fun put(n: Cut) { cuts = cuts.toMutableList().also { it[i] = n } }
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                TimePick(c.from, 0..1440 - STEP) { put(c.copy(from = it)) }
                Text("–")
                TimePick(c.to, STEP..1440) { put(c.copy(to = it)) }
                TextButton(onClick = { cuts = cuts.filterIndexed { n, _ -> n != i } }) { Text(stringResource(R.string.remove)) }
            }
        }
        if (cuts.any { !it.ok }) Text(stringResource(R.string.svet_order), color = MaterialTheme.colorScheme.error)
        OutlinedButton(enabled = cuts.size < 24, onClick = { cuts = cuts + nextCut(cuts) }) { Text(stringResource(R.string.svet_add)) }
        error?.let { Text(it, color = MaterialTheme.colorScheme.error) }
        val none = stringResource(R.string.day_no_off)
        Button(enabled = !busy && cuts.all { it.ok }, modifier = Modifier.fillMaxWidth(), onClick = {
            val m = merged(cuts)
            send = "$dayText: " + m.joinToString(", ") { "${hhmm(it.from)}–${hhmm(it.to)}" }.ifEmpty { none } to m
        }) { Text(stringResource(R.string.save)) }
        val back = stringResource(R.string.svet_back)
        if (main.any { day in it.manual }) OutlinedButton(enabled = !busy, modifier = Modifier.fillMaxWidth(), onClick = {
            send = "$dayText: $back" to null
        }) { Text(stringResource(R.string.svet_drop)) }
        TextButton(onClick = { onDone(null) }) { Text(stringResource(R.string.cancel)) }
    }

    send?.let { (what, iv) ->
        AlertDialog(
            onDismissRequest = { send = null },
            title = { Text(stringResource(R.string.svet_ask)) },
            text = { Text(what + "\n\n" + stringResource(R.string.svet_ask_text)) },
            confirmButton = {
                TextButton(onClick = {
                    send = null
                    busy = true
                    error = null
                    scope.launch {
                        try {
                            if (!allowed(ctx, prefs, what)) {
                                error = ctx.getString(R.string.bio_failed)
                                return@launch
                            }
                            api.saveSvet(day, iv)
                            onDone(ctx.getString(R.string.saved))
                        } catch (e: CancellationException) {
                            throw e
                        } catch (e: Exception) {
                            error = errText(ctx, e)
                        } finally {
                            busy = false
                        }
                    }
                }) { Text(stringResource(R.string.yes)) }
            },
            dismissButton = { TextButton(onClick = { send = null }) { Text(stringResource(R.string.cancel)) } },
        )
    }
}

/** Время с шагом 30 минут, как в графиках; другое (18:10 из бота) остаётся в списке. */
@Composable
private fun TimePick(value: Int, range: IntRange, onPick: (Int) -> Unit) {
    var open by remember { mutableStateOf(false) }
    Box {
        OutlinedButton(onClick = { open = true }) { Text(hhmm(value)) }
        DropdownMenu(expanded = open, onDismissRequest = { open = false }, modifier = Modifier.heightIn(max = 360.dp)) {
            (range step STEP).toSet().plus(value).sorted().forEach { m ->
                DropdownMenuItem(
                    text = { Text(hhmm(m), color = if (m == value) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurface) },
                    onClick = { open = false; onPick(m) },
                )
            }
        }
    }
}
