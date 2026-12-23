package ua.alertsvitlo.app

import android.app.PendingIntent
import android.appwidget.AppWidgetManager
import android.appwidget.AppWidgetProvider
import android.content.Context
import android.content.Intent
import android.view.View
import android.widget.RemoteViews
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull
import org.json.JSONObject
import java.time.OffsetDateTime
import java.time.ZoneId

/**
 * Виджет главного экрана: тревоги в областях чата и свет по очередям. Что показывать, у каждого виджета
 * выбирают отдельно (WidgetSource), без настройки — и тревоги, и все очереди.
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
                    done?.finish()
                }
            }
            return
        }
        super.onReceive(context, intent)
    }

    override fun onDeleted(context: Context, ids: IntArray) = ids.forEach { Widgets.forget(context, it) }

    override fun onUpdate(context: Context, manager: AppWidgetManager, ids: IntArray) {
        val done = goAsync()
        Push.scope.launch {
            try {
                Widget.refresh(context)
            } finally {
                done?.finish()
            }
        }
    }
}

object Widget {
    const val ACTION_REFRESH = "ua.alertsvitlo.app.WIDGET_REFRESH"
    private const val MIN_GAP_MS = 5 * 60 * 1000L

    private fun ids(context: Context): IntArray = Widgets.ids(context)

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

    /** Изменили настройку виджета или подключили телефон: сразу последние данные, потом свежие. */
    fun changed(context: Context) {
        if (ids(context).isEmpty()) return
        Push.scope.launch {
            last(context)
            refresh(context)
        }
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
        if (ids(context).isNotEmpty()) message(context, R.string.widget_not_linked)
    }

    suspend fun refresh(context: Context) {
        if (ids(context).isEmpty()) return
        val sp = store(context)
        sp.edit().putLong("at", System.currentTimeMillis()).apply()
        val prefs = Prefs(context)
        val token = prefs.token
        if (!prefs.linked) return message(context, R.string.widget_not_linked)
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
            sp.edit().putString("data", d.toString()).putString("time", now).apply()
            draw(context, d, context.getString(R.string.widget_updated, hm(now)))
        } else if (!last(context)) {
            message(context, R.string.widget_offline, context.getString(R.string.widget_retry))
        }
    }

    /** Нет связи — остаются последние данные с пометкой, за какое они время. false — их ещё нет. */
    private fun last(context: Context): Boolean {
        val sp = store(context)
        val d = sp.getString("data", null)?.let { runCatching { JSONObject(it) }.getOrNull() } ?: return false
        draw(context, d, context.getString(R.string.widget_stale, hm(sp.getString("time", ""))))
        return true
    }

    // ----- рисование -----

    private fun views(context: Context, time: String) = RemoteViews(context.packageName, R.layout.widget).apply {
        val open = PendingIntent.getActivity(
            context, 0, Intent(context, MainActivity::class.java),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val again = PendingIntent.getBroadcast(
            context, 1,
            Intent(context, AlertsWidget::class.java).setAction(ACTION_REFRESH),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        setTextViewText(R.id.w_time, time)
        removeAllViews(R.id.w_rows)
        setOnClickPendingIntent(R.id.w_root, open)
        // строка времени — своя кнопка: обновить, а не открыть приложение
        setOnClickPendingIntent(R.id.w_time, again)
    }

    private fun message(context: Context, text: Int, time: String = "") {
        val v = views(context, time)
        v.setViewVisibility(R.id.w_alerts, View.VISIBLE)
        v.setTextViewText(R.id.w_alerts, context.getString(text))
        AppWidgetManager.getInstance(context).updateAppWidget(ids(context), v)
    }

    private fun draw(context: Context, d: JSONObject, time: String) = ids(context).forEach { id ->
        val setup = WidgetSetup.parse(Widgets.setup(context, id))
        val v = views(context, time)
        v.setViewVisibility(R.id.w_alerts, if (setup.alerts) View.VISIBLE else View.GONE)
        if (setup.alerts) v.setTextViewText(R.id.w_alerts, alertsLine(context, d))
        if (setup.power) powerRows(context, widgetQueues(d, setup.queues)).forEach { v.addView(R.id.w_rows, it) }
        AppWidgetManager.getInstance(context).updateAppWidget(id, v)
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

    /** Свет по очередям, каждая с новой строки, очередь и время — в своих колонках:
     *  «🔌 1.1 | без світла до 16:00», «💡 3.2 · Київська | 18:00–20:00». */
    private fun powerRows(context: Context, queues: List<JSONObject>): List<RemoteViews> {
        val manyOblasts = queues.map { it.optString("oblast") }.distinct().size > 1
        return queues.map { q ->
            val name = context.getString(R.string.queue, q.optString("queue")) +
                (if (manyOblasts && !q.str("oblast").isNullOrBlank()) " · ${q.optString("oblast")}" else "")
            val off = q.optBoolean("off_now")
            val state = when {
                off -> context.getString(R.string.widget_off, hm(q.optString("on_at")))
                !q.str("next_off").isNullOrBlank() ->
                    context.getString(R.string.widget_next, hm(q.optString("next_off")), hm(q.optString("next_on")))
                else -> context.getString(R.string.widget_on)
            }
            RemoteViews(context.packageName, R.layout.widget_row).apply {
                setTextViewText(R.id.r_name, (if (off) "🔌 " else "💡 ") + name)
                setTextViewText(R.id.r_state, state)
            }
        }
    }
}
