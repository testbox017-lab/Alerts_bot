package ua.alertsvitlo.app

import android.app.PendingIntent
import android.appwidget.AppWidgetManager
import android.appwidget.AppWidgetProvider
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.widget.RemoteViews
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull
import org.json.JSONObject
import java.time.OffsetDateTime
import java.time.ZoneId

/**
 * Виджет главного экрана: тревоги в областях чата и свет по всем очередям.
 * Обновляется: системой раз в 30 мин (updatePeriodMillis), при открытии приложения и после push
 * (после тревоги/відбою — сразу, после остального — не чаще раза в 5 мин), а также по нажатию
 * на строку «🔄 оновлено HH:mm». Своих таймеров нет.
 */
class AlertsWidget : AppWidgetProvider() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action == Widget.ACTION_REFRESH) {
            // нажали «🔄 оновлено…» — показываем «Оновлення…» и сразу берём свежие данные
            val done = goAsync()
            Push.scope.launch {
                try {
                    Widget.showLoading(context)
                    Widget.refresh(context)
                } finally {
                    done.finish()
                }
            }
            return
        }
        super.onReceive(context, intent)
    }

    override fun onUpdate(context: Context, manager: AppWidgetManager, ids: IntArray) {
        val done = goAsync()
        Push.scope.launch {
            try {
                Widget.refresh(context)
            } finally {
                done.finish()
            }
        }
    }
}

object Widget {
    const val ACTION_REFRESH = "ua.alertsvitlo.app.WIDGET_REFRESH"
    private const val MIN_GAP_MS = 5 * 60 * 1000L

    private fun ids(context: Context): IntArray =
        AppWidgetManager.getInstance(context).getAppWidgetIds(ComponentName(context, AlertsWidget::class.java))

    /** После push: тревоги/відбої — сразу, остальное — не чаще раза в 5 мин (батарея). */
    fun afterPush(context: Context, kind: String) {
        if (ids(context).isEmpty()) return
        val sp = context.getSharedPreferences("widget", Context.MODE_PRIVATE)
        val now = System.currentTimeMillis()
        if (kind !in setOf("alert", "clear") && now - sp.getLong("at", 0) < MIN_GAP_MS) return
        Push.scope.launch { refresh(context) }
    }

    /** Открыли приложение — обновить виджет, если он есть. */
    fun onAppOpen(context: Context) {
        if (ids(context).isNotEmpty()) Push.scope.launch { refresh(context) }
    }

    /** Пока идёт запрос после нажатия — в строке времени «🔄 Оновлення…». */
    fun showLoading(context: Context) {
        val ids = ids(context)
        if (ids.isEmpty()) return
        val views = RemoteViews(context.packageName, R.layout.widget).apply {
            setTextViewText(R.id.w_time, "🔄 " + context.getString(R.string.widget_loading))
        }
        AppWidgetManager.getInstance(context).partiallyUpdateAppWidget(ids, views)
    }

    private const val LOAD_MS = 25_000L     // дольше Android сам остановит обновление виджета

    private fun store(context: Context) = context.getSharedPreferences("widget", Context.MODE_PRIVATE)

    /** Отключились от бота: последние данные стираем и сразу убираем их с экрана. */
    fun wipe(context: Context) {
        store(context).edit().clear().apply()
        if (ids(context).isNotEmpty()) draw(context, context.getString(R.string.widget_not_linked), "", "")
    }

    suspend fun refresh(context: Context) {
        if (ids(context).isEmpty()) return
        val sp = store(context)
        sp.edit().putLong("at", System.currentTimeMillis()).apply()
        val prefs = Prefs(context)
        val token = prefs.token
        if (!prefs.linked) return draw(context, context.getString(R.string.widget_not_linked), "", "")
        val d = try {
            withTimeoutOrNull(LOAD_MS) { Session.api(context).summary() }
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            null
        }
        if (prefs.token != token) return    // пока грузили, телефон отключили или подключили заново
        if (d != null) {
            val now = OffsetDateTime.now(ZoneId.of("Europe/Kyiv")).toString()
            val alerts = alertsLine(context, d)
            val power = powerLine(context, d)
            sp.edit().putString("alerts", alerts).putString("power", power).putString("time", now).apply()
            draw(context, alerts, power, context.getString(R.string.widget_updated, hm(now)))
        } else {
            // нет связи — остаются последние данные с пометкой, за какое они время
            val alerts = sp.getString("alerts", null)
            if (alerts == null) {
                draw(context, context.getString(R.string.widget_offline), "", context.getString(R.string.widget_retry))
            } else {
                draw(context, alerts, sp.getString("power", "").orEmpty(),
                    context.getString(R.string.widget_stale, hm(sp.getString("time", ""))))
            }
        }
    }

    private fun draw(context: Context, alerts: String, power: String, time: String) {
        val open = PendingIntent.getActivity(
            context, 0, Intent(context, MainActivity::class.java),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val again = PendingIntent.getBroadcast(
            context, 1,
            Intent(context, AlertsWidget::class.java).setAction(ACTION_REFRESH),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val views = RemoteViews(context.packageName, R.layout.widget).apply {
            setTextViewText(R.id.w_alerts, alerts)
            setTextViewText(R.id.w_power, power)
            setTextViewText(R.id.w_time, time)
            setOnClickPendingIntent(R.id.w_root, open)
            // строка времени — своя кнопка: обновить, а не открыть приложение
            setOnClickPendingIntent(R.id.w_time, again)
        }
        AppWidgetManager.getInstance(context).updateAppWidget(ids(context), views)
    }

    /** «🟢 Тривог немає» или «🔴 Чернігівська» / «🟡 Сумська: Шосткинський р-н, Конотопська громада»
     *  (у части области — сами места, как в «Тривоги зараз»; каждая область с новой строки). */
    private fun alertsLine(context: Context, d: JSONObject): String {
        val items = d.optJSONObject("alerts")?.optJSONArray("items") ?: return ""
        if (items.length() == 0) return context.getString(R.string.widget_no_alerts)
        val by = LinkedHashMap<String, MutableList<JSONObject>>()
        for (i in 0 until items.length()) {
            val a = items.getJSONObject(i)
            by.getOrPut(a.optString("oblast_name")) { mutableListOf() }.add(a)
        }
        return by.entries.joinToString("\n") { (name, list) ->
            if (list.any { it.optString("level") == "whole" }) "🔴 $name"
            else "🟡 $name: " + list.map { a -> a.optString("place").ifBlank { a.optString("title") } }
                .distinct().joinToString(", ")
        }
    }

    /** Свет по всем очередям чата, каждая с новой строки:
     *  «🔌 Черга 1.1: без світла до 16:00» / «💡 Черга 3.2 (Київська): відключення 18:00–20:00». */
    private fun powerLine(context: Context, d: JSONObject): String {
        val pw = d.optJSONArray("power") ?: return ""
        val qs = (0 until pw.length()).map { pw.getJSONObject(it) }.filter { it.optString("queue").isNotBlank() }
        val manyOblasts = qs.map { it.optString("oblast") }.distinct().size > 1
        return qs.joinToString("\n") { q ->
            val label = q.optString("queue") +
                (if (manyOblasts && q.optString("oblast").isNotBlank()) " (${q.optString("oblast")})" else "")
            when {
                q.optBoolean("off_now") -> context.getString(R.string.widget_off, label, hm(q.optString("on_at")))
                q.optString("next_off").isNotBlank() ->
                    context.getString(R.string.widget_next, label, hm(q.optString("next_off")), hm(q.optString("next_on")))
                else -> context.getString(R.string.widget_on, label)
            }
        }
    }
}
