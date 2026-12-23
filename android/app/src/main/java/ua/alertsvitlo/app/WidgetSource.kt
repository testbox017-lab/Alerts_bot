package ua.alertsvitlo.app

import android.content.Context
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.material3.Button
import androidx.compose.material3.Checkbox
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import org.json.JSONArray
import org.json.JSONObject

/** Что показывает один виджет. [queues] — ключи очередей ([queueKey]); пусто — все очереди чата. */
data class WidgetSetup(val alerts: Boolean = true, val power: Boolean = true, val queues: Set<String> = emptySet()) {
    fun text(): String = JSONObject().put("alerts", alerts).put("power", power).put("queues", JSONArray(queues.sorted())).toString()

    companion object {
        /** Из сохранённой строки; пустая или непонятная — обычный вид: и тревоги, и все очереди. */
        fun parse(text: String): WidgetSetup = runCatching {
            val o = JSONObject(text)
            val q = o.optJSONArray("queues") ?: JSONArray()
            WidgetSetup(o.optBoolean("alerts", true), o.optBoolean("power", true), (0 until q.length()).map { q.getString(it) }.toSet())
        }.getOrDefault(WidgetSetup())
    }
}

/** Ключ очереди в настройке виджета: поставщик и номер — одинаковые номера есть у разных поставщиков. */
fun queueKey(q: JSONObject): String = q.str("src").orEmpty() + ":" + q.optString("queue")

/** Очереди для виджета из ответа бота. Выбранных в чате больше нет (их поменяли) — показываем все, а не пустой виджет. */
fun widgetQueues(summary: JSONObject, chosen: Set<String>): List<JSONObject> {
    val list = summary.optJSONArray("power") ?: return emptyList()
    val all = (0 until list.length()).map { list.getJSONObject(it) }.filter { !it.str("queue").isNullOrBlank() }
    return all.filter { queueKey(it) in chosen }.ifEmpty { all }
}

/** Своё для общего WidgetCard: какой виджет у этого приложения и что в нём выбирают. */
object WidgetSource {
    val provider = AlertsWidget::class.java

    fun linked(ctx: Context): Boolean = Prefs(ctx).linked

    /** Подпись виджета в списке: «🚨 тривоги · 💡 1.1, 3.2». */
    fun title(ctx: Context, setup: String): String {
        val s = WidgetSetup.parse(setup)
        return listOfNotNull(
            if (s.alerts) ctx.getString(R.string.widget_show_alerts) else null,
            if (s.power) s.queues.map { it.substringAfter(":") }.joinToString(", ").ifEmpty { null }?.let { "💡 $it" }
                ?: ctx.getString(R.string.widget_show_power) else null,
        ).joinToString(" · ")
    }

    fun changed(ctx: Context) = Widget.changed(ctx)

    @Composable
    fun Settings(setup: String, onSave: (String) -> Unit) {
        val ctx = LocalContext.current
        var text by rememberSaveable { mutableStateOf(setup) }
        val now = WidgetSetup.parse(text)
        fun set(s: WidgetSetup) { text = s.text() }
        val s = rememberLoad(remember { Session.api(ctx) }, "widget", 0) { it.summary() }
        Page {
            Check(stringResource(R.string.widget_show_alerts), now.alerts) { set(now.copy(alerts = it)) }
            Check(stringResource(R.string.widget_show_power), now.power) { set(now.copy(power = it)) }
            LoadLine(s)
            val all = s.data?.let { widgetQueues(it, emptySet()) }.orEmpty()
            // одна очередь — выбирать не из чего
            if (now.power && all.size > 1) {
                Text(stringResource(R.string.widget_queues), style = MaterialTheme.typography.titleSmall)
                Check(stringResource(R.string.widget_all_queues), now.queues.isEmpty()) { if (it) set(now.copy(queues = emptySet())) }
                all.forEach { q ->
                    val key = queueKey(q)
                    Check(listOfNotNull(q.optString("queue"), q.str("oblast")).joinToString(" · "), key in now.queues) {
                        set(now.copy(queues = if (it) now.queues + key else now.queues - key))
                    }
                }
            }
            Button(onClick = { onSave(text) }, enabled = now.alerts || now.power, modifier = Modifier.fillMaxWidth()) {
                Text(stringResource(R.string.save))
            }
        }
    }

    @Composable
    private fun Check(text: String, on: Boolean, onChange: (Boolean) -> Unit) = Row(
        Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        Checkbox(checked = on, onCheckedChange = onChange)
        Text(text)
    }
}
