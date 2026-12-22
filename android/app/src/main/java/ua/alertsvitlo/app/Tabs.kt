package ua.alertsvitlo.app

import android.content.Context
import android.graphics.ImageDecoder
import android.graphics.drawable.AnimatedImageDrawable
import android.graphics.drawable.Drawable
import android.widget.ImageView
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.gestures.rememberTransformableState
import androidx.compose.foundation.gestures.transformable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Card
import androidx.compose.material3.FilterChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.repeatOnLifecycle
import kotlinx.coroutines.delay
import org.json.JSONObject
import java.nio.ByteBuffer
import java.time.Duration
import java.time.LocalDate
import java.time.OffsetDateTime
import java.time.ZonedDateTime
import java.time.format.DateTimeFormatter

/** Текущее время, пока экран открыт: «идёт 45 мин» и отметка «сейчас» двигаются сами. */
@Composable
fun rememberNow(): ZonedDateTime {
    var now by remember { mutableStateOf(ZonedDateTime.now(KYIV)) }
    val owner = LocalLifecycleOwner.current
    LaunchedEffect(owner) {
        owner.lifecycle.repeatOnLifecycle(Lifecycle.State.RESUMED) {
            while (true) {
                now = ZonedDateTime.now(KYIV)
                delay(20_000)
            }
        }
    }
    return now
}

fun durText(ctx: Context, minutes: Long): String {
    val d = durOf(minutes)
    return when {
        d.days > 0 && d.hours == 0L -> ctx.getString(R.string.dur_d, d.days)
        d.days > 0 -> ctx.getString(R.string.dur_dh, d.days, d.hours)
        d.hours > 0 && d.minutes == 0L -> ctx.getString(R.string.dur_h, d.hours)
        d.hours > 0 -> ctx.getString(R.string.dur_hm, d.hours, d.minutes)
        else -> ctx.getString(R.string.dur_m, d.minutes)
    }
}

// ---------- Тревоги сейчас: каждая с длительностью ----------

@Composable
fun AlertsNow(al: JSONObject, title: String?) {
    val foot = al.str("source")?.let { stringResource(R.string.source, it) }
    val a = al.optJSONArray("items")
    // нет тревог, ошибка источника или не выбрана область — готовый текст бота
    if (a == null || a.length() == 0) return TextCard(title, al.optString("text"), foot)
    val items = (0 until a.length()).map { a.getJSONObject(it) }
    val ctx = LocalContext.current
    val now = rememberNow()
    val byOblast = items.groupBy { it.str("oblast_name").orEmpty() }
    Card(Modifier.fillMaxWidth()) {
        SelectionContainer {
            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                title?.let { Text(it, style = MaterialTheme.typography.titleMedium) }
                byOblast.forEach { (oblast, list) ->
                    if (byOblast.size > 1) Text("📍 $oblast", style = MaterialTheme.typography.titleSmall)
                    list.forEach { i ->
                        Column {
                            val mark = if (i.optString("level") == "whole") "🔴" else "🟡"
                            Text("${i.optString("type_name")}: $mark ${i.str("place") ?: i.optString("title")}")
                            startedText(ctx, i.str("started_at"), now)?.let {
                                Text(it, style = MaterialTheme.typography.bodySmall)
                            }
                        }
                    }
                }
                foot?.let { Text(it, style = MaterialTheme.typography.bodySmall) }
            }
        }
    }
}

/** «идёт 45 мин, с 14:10»; источник не дал времени — null. */
private fun startedText(ctx: Context, iso: String?, now: ZonedDateTime): String? {
    val from = runCatching { OffsetDateTime.parse(iso) }.getOrNull() ?: return null
    val min = Duration.between(from, now).toMinutes().coerceAtLeast(0)
    return ctx.getString(R.string.alert_since, durText(ctx, min), hm(iso))
}

// ---------- Свет: шкала на сутки ----------

private val DAY = DateTimeFormatter.ofPattern("dd.MM")
private val CLOCK = DateTimeFormatter.ofPattern("HH:mm")

@Composable
fun PowerTab(api: Api, reload: Int) {
    val prefs = Prefs(LocalContext.current)
    var saved by remember { mutableIntStateOf(0) }
    var editing by rememberSaveable { mutableStateOf(false) }
    var result by remember { mutableStateOf<String?>(null) }
    Loader(api, "power", reload + saved, load = { it.power() }) { d ->
        val now = rememberNow()
        val queues = remember(d) { queuesOf(d) }
        // бот старой версии или /app read — кнопки правки нет
        val canEdit = d.optBoolean("edit") && queues.any { it.main }
        if (editing && canEdit) {
            SvetEditor(api, prefs, queues, now.toLocalDate()) { msg ->
                editing = false
                result = msg
                if (msg != null) saved++
            }
            return@Loader
        }
        Page {
            result?.let { Text(it) }
            queues.filter { it.days.isNotEmpty() }.forEach { PowerCard(it, queues.size > 1, now) }
            // текст бота остаётся: в нём ручные правки (✍️) и примечания к графику
            TextCard(null, d.optString("text"))
            if (canEdit) OutlinedButton(modifier = Modifier.fillMaxWidth(), onClick = { result = null; editing = true }) {
                Text(stringResource(R.string.svet_edit))
            }
        }
    }
}

@Composable
private fun PowerCard(q: Queue, many: Boolean, now: ZonedDateTime) {
    val ctx = LocalContext.current
    val head = when {
        q.queue == null -> q.oblast
        many && q.oblast != null -> stringResource(R.string.queue_ob, q.oblast, q.queue)
        else -> stringResource(R.string.queue, q.queue)
    }
    Card(Modifier.fillMaxWidth()) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            head?.let { Text("💡 $it", style = MaterialTheme.typography.titleMedium) }
            Text(
                if (q.reference) stringResource(R.string.power_reference)
                else {
                    val p = powerNow(q, now)
                    val left = p.until?.let { durText(ctx, minutesLeft(now, it)) }
                    val clock = p.until?.let { if (it.toLocalDate() == now.toLocalDate()) it.format(CLOCK) else hm(it.toOffsetDateTime().toString()) }
                    when {
                        p.off -> stringResource(R.string.power_off_left, left.orEmpty(), clock.orEmpty())
                        left != null -> stringResource(R.string.power_on_left, left, clock.orEmpty())
                        // графика на сегодня нет — не утверждаем, что свет есть
                        now.toLocalDate() !in q.days -> stringResource(R.string.power_no_today)
                        else -> stringResource(R.string.on_now) + "\n" + stringResource(R.string.no_next)
                    }
                }
            )
            q.days.filterKeys { !it.isBefore(now.toLocalDate()) }.forEach { (day, iv) -> DayBar(day, iv, now, day in q.manual) }
        }
    }
}

/** Сутки полосой: часы без света — цветом, вертикальная черта — сейчас. */
@Composable
private fun DayBar(day: LocalDate, iv: List<IntRange>, now: ZonedDateTime, manual: Boolean) {
    val ctx = LocalContext.current
    val today = now.toLocalDate()
    val name = when (day) {
        today -> stringResource(R.string.today)
        today.plusDays(1) -> stringResource(R.string.tomorrow)
        else -> ""
    }
    val sum = if (iv.isEmpty()) stringResource(R.string.day_no_off)
    else stringResource(R.string.day_off_sum, durText(ctx, offMinutes(iv).toLong()))
        .let { if (manual) "$it · " + stringResource(R.string.day_manual) else it }
    val c = MaterialTheme.colorScheme
    val on = c.surfaceContainerLowest
    val off = c.error
    val mark = c.onSurface
    val grid = c.outlineVariant
    val hours = iv.joinToString(", ") { "%02d:%02d–%02d:%02d".format(it.first / 60, it.first % 60, it.last / 60, it.last % 60) }
    Column(Modifier.semantics(mergeDescendants = true) { contentDescription = "$name ${day.format(DAY)}: $sum. $hours" }) {
        Text("$name ${day.format(DAY)} · $sum".trim(), style = MaterialTheme.typography.bodySmall)
        Canvas(Modifier.fillMaxWidth().padding(vertical = 4.dp).height(26.dp)) {
            val r = CornerRadius(4.dp.toPx())
            fun x(minute: Int) = size.width * minute / 1440f
            drawRoundRect(on, size = size, cornerRadius = r)
            iv.forEach {
                drawRoundRect(off, Offset(x(it.first), 0f), Size(x(it.last) - x(it.first), size.height), r)
            }
            for (h in listOf(6, 12, 18)) drawLine(grid, Offset(x(h * 60), 0f), Offset(x(h * 60), size.height), 1.dp.toPx())
            if (day == today) {
                val at = x(now.hour * 60 + now.minute)
                drawLine(mark, Offset(at, -3.dp.toPx()), Offset(at, size.height + 3.dp.toPx()), 3.dp.toPx())
            }
        }
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
            listOf("0", "6", "12", "18", "24").forEach { Text(it, style = MaterialTheme.typography.labelSmall) }
        }
    }
}

// ---------- Карта: сейчас, за сутки (по типам), по часам ----------

private enum class MapMode(val label: Int) { Now(R.string.map_now), Day(R.string.map_24), Hours(R.string.map_hours) }

@Composable
fun Chips(content: @Composable () -> Unit) {
    Row(
        Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 12.dp),
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) { content() }
}

@Composable
fun MapTab(api: Api, reload: Int) {
    var mode by rememberSaveable { mutableStateOf(MapMode.Now) }
    var type by rememberSaveable { mutableStateOf<String?>(null) }
    var types by remember { mutableStateOf(emptyList<Pair<String, String>>()) }
    Column(Modifier.fillMaxSize()) {
        Chips {
            MapMode.entries.forEach { m ->
                FilterChip(selected = mode == m, onClick = { mode = m }, label = { Text(stringResource(m.label)) })
            }
        }
        if (mode == MapMode.Day && (types.size > 1 || type != null)) Chips {
            FilterChip(selected = type == null, onClick = { type = null }, label = { Text(stringResource(R.string.filter_all)) })
            types.forEach { (id, name) ->
                FilterChip(selected = type == id, onClick = { type = id }, label = { Text(name) })
            }
        }
        Loader(api, "map/$mode/${type.takeIf { mode == MapMode.Day }}", reload, load = { bot ->
            if (mode == MapMode.Day) {
                // старый бот списка типов не знает — тогда просто карта без выбора
                try {
                    types = bot.map24Types()
                } catch (_: ApiError.NotFound) {
                }
            }
            val bytes = when (mode) {
                MapMode.Now -> bot.map()
                MapMode.Day -> bot.map24(type)
                MapMode.Hours -> bot.mapGif()
            }
            runCatching {
                ImageDecoder.decodeDrawable(ImageDecoder.createSource(ByteBuffer.wrap(bytes)))
            }.getOrNull() ?: throw ApiError.Server(503)
        }) { pic ->
            Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(8.dp)) {
                Zoom(mode) { MapPicture(pic) }
                Text(
                    stringResource(R.string.map_zoom_hint), Modifier.padding(4.dp),
                    style = MaterialTheme.typography.bodySmall,
                )
            }
        }
    }
}

@Composable
private fun MapPicture(pic: Drawable) {
    val name = stringResource(R.string.tab_map)
    val shape = Modifier.fillMaxWidth()
        .aspectRatio(pic.intrinsicWidth.toFloat() / pic.intrinsicHeight.coerceAtLeast(1))
    if (pic is AnimatedImageDrawable) {
        DisposableEffect(pic) {
            pic.start()
            onDispose { pic.stop() }
        }
    }
    AndroidView(
        factory = { ImageView(it).apply { scaleType = ImageView.ScaleType.FIT_CENTER } },
        update = { if (it.drawable !== pic) it.setImageDrawable(pic); it.contentDescription = name },
        modifier = shape,
    )
}

/** Насколько можно сдвинуть увеличенную картинку, чтобы не показалось пустое место. */
fun clampPan(pan: Float, scale: Float, side: Int): Float {
    val max = side * (scale - 1) / 2
    return pan.coerceIn(-max, max)
}

private const val ZOOM_MAX = 6f
private const val ZOOM_TAP = 2.5f

/** Увеличение двумя пальцами или двойным нажатием. Пока не увеличено, жест одним пальцем
 *  остаётся экрану: прокрутка и «потянуть вниз — обновить». */
@Composable
fun Zoom(key: Any, content: @Composable () -> Unit) {
    var scale by rememberSaveable(key) { mutableFloatStateOf(1f) }
    var x by rememberSaveable(key) { mutableFloatStateOf(0f) }
    var y by rememberSaveable(key) { mutableFloatStateOf(0f) }
    var size by remember { mutableStateOf(IntSize.Zero) }
    fun set(s: Float, nx: Float, ny: Float) {
        scale = s.coerceIn(1f, ZOOM_MAX)
        x = clampPan(nx, scale, size.width)
        y = clampPan(ny, scale, size.height)
    }
    val state = rememberTransformableState { zoom, pan, _ ->
        val s = (scale * zoom).coerceIn(1f, ZOOM_MAX)
        set(s, x * s / scale + pan.x, y * s / scale + pan.y)
    }
    Box(
        Modifier.fillMaxWidth().clipToBounds().onSizeChanged { size = it }
            .pointerInput(key) {
                detectTapGestures(onDoubleTap = { p ->
                    if (scale > 1f) set(1f, 0f, 0f)
                    // место, куда нажали, остаётся под пальцем
                    else set(ZOOM_TAP, (size.width / 2f - p.x) * (ZOOM_TAP - 1), (size.height / 2f - p.y) * (ZOOM_TAP - 1))
                })
            }
            .transformable(state, canPan = { scale > 1f }, lockRotationOnZoomPan = true),
    ) {
        Box(Modifier.graphicsLayer { scaleX = scale; scaleY = scale; translationX = x; translationY = y }) { content() }
    }
}

// ---------- Лента: фильтр по виду ----------

enum class FeedFilter(val label: Int, private val kinds: Set<String>?) {
    All(R.string.filter_all, null),
    Alerts(R.string.filter_alerts, setOf("alert", "clear")),
    Power(R.string.filter_power, setOf("power", "schedule")),
    Other(R.string.filter_other, setOf("report", "action"));

    /** Без вида сообщение считается тревогой — как в уведомлениях. */
    fun accepts(kind: String?): Boolean = kinds == null || (kind ?: "alert") in kinds
}
