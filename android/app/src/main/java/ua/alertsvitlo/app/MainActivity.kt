@file:OptIn(ExperimentalMaterial3Api::class)

package ua.alertsvitlo.app

import android.app.LocaleManager
import android.content.Intent
import android.content.pm.PackageManager
import android.content.res.Configuration
import android.graphics.BitmapFactory
import android.os.Bundle
import android.os.LocaleList
import androidx.activity.ComponentActivity
import androidx.activity.compose.LocalActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.Image
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.relocation.BringIntoViewRequester
import androidx.compose.foundation.relocation.bringIntoViewRequester
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.dynamicDarkColorScheme
import androidx.compose.material3.dynamicLightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.MutableState
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.LifecycleResumeEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.journeyapps.barcodescanner.ScanContract
import com.journeyapps.barcodescanner.ScanOptions
import androidx.activity.compose.BackHandler
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.compose.rememberLauncherForActivityResult
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch
import org.json.JSONObject
import java.time.LocalDate
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter

class MainActivity : ComponentActivity() {
    /** Нажатый push: его текст (карточкой сверху) и вид (какую вкладку открыть). */
    private val pushText = mutableStateOf<Opened?>(null)
    /** Ссылка alertsvitlo://link?…, по которой открыли приложение (нажатие в Telegram). */
    private val linkText = mutableStateOf<String?>(null)

    private fun linkFrom(intent: Intent?): String? =
        intent?.data?.takeIf { it.scheme == "alertsvitlo" && it.host == "link" }?.toString()

    /** Ссылку и нажатый push обрабатываем один раз: из списка недавних приложений Android
     *  приносит тот же intent снова — это уже не новое нажатие. */
    private fun take(intent: Intent) {
        if (intent.flags and Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY != 0) return
        opened(intent)?.let { pushText.value = it }
        linkFrom(intent)?.let { linkText.value = it }
    }

    override fun onResume() {
        super.onResume()
        Widget.onAppOpen(this)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        take(intent)
    }

    // поворот и смену темы экран переживает без перезапуска (configChanges в манифесте),
    // но цвет значков системных панелей нужно выставить заново
    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        enableEdgeToEdge()
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        if (savedInstanceState == null) take(intent)
        val prefs = Prefs(this)
        setContent {
            val ctx = LocalContext.current
            val scheme = if (isSystemInDarkTheme()) dynamicDarkColorScheme(ctx) else dynamicLightColorScheme(ctx)
            MaterialTheme(colorScheme = scheme) {
                Surface(Modifier.fillMaxSize()) {
                    val change by Session.changes.collectAsState()
                    val token = remember(change) { prefs.token }
                    if (remember(change) { prefs.linked }) {
                        // новое подключение — все экраны с нуля: в них не должно остаться чужого чата
                        key(token) {
                            MainScreen(remember { Session.api(ctx) }, prefs, pushText) {
                                pushText.value = null
                                Session.logout(ctx)
                            }
                        }
                        if (linkText.value != null) {
                            // открыли новую ссылку на уже подключённом телефоне
                            AlertDialog(
                                onDismissRequest = { linkText.value = null },
                                text = { Text(stringResource(R.string.link_again)) },
                                confirmButton = {
                                    TextButton(onClick = { pushText.value = null; Session.logout(ctx) }) {
                                        Text(stringResource(R.string.yes))
                                    }
                                },
                                dismissButton = {
                                    TextButton(onClick = { linkText.value = null }) { Text(stringResource(R.string.cancel)) }
                                },
                            )
                        }
                    } else {
                        LinkScreen(prefs, change, linkText)
                    }
                }
            }
        }
    }
}

// ---------- Подключение: QR-код из /app add ----------

@Composable
fun LinkScreen(prefs: Prefs, change: Int, incoming: MutableState<String?>) {
    val scope = rememberCoroutineScope()
    var url by rememberSaveable { mutableStateOf(prefs.url) }
    var status by remember { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf(false) }
    val needUrl = stringResource(R.string.link_need_url)
    val badQr = stringResource(R.string.link_bad_qr)
    val checking = stringResource(R.string.link_checking)
    val noQr = stringResource(R.string.link_no_qr)
    val clipEmpty = stringResource(R.string.link_clip_empty)
    val badUrl = stringResource(R.string.err_url)
    val expired = stringResource(R.string.link_expired)
    val ctx = LocalContext.current
    // почему телефон снова просит подключение: токен отозван или вышли без связи с ботом
    val lost = when (remember(change) { prefs.lost }) {
        Session.LOST_TOKEN -> stringResource(R.string.err_token)
        Session.LOST_OFFLINE -> stringResource(R.string.logout_offline, prefs.device.ifBlank { "…" })
        else -> null
    }

    // Одна дорога для всех способов: камера, фото из галереи, вставка из буфера, нажатие на ссылку.
    fun connect(raw: String) {
        val link = parseLink(raw)
        if (link == null) { status = badQr; return }
        val base = link.url ?: url.takeIf { it.isNotBlank() }?.let(::normUrl)
        if (base == null) { status = needUrl; return }
        url = base
        if (!goodUrl(base)) { status = badUrl; return }
        busy = true
        status = checking
        scope.launch {
            try {
                // токен из QR сразу меняем на постоянный: фото QR-кода потом ничего не открывает.
                // Удачный обмен уже проверил связь — сразу сохраняем, иначе новый токен потеряется.
                val token = try {
                    Api(base, link.token).link()
                } catch (e: ApiError.NotFound) {
                    // бот без /link (старая версия): остаётся токен из QR
                    if (BuildConfig.FUNNEL) throw e
                    Api(base, link.token).me()
                    link.token
                }
                Session.link(ctx, base, token)
            } catch (_: ApiError.BadToken) {
                status = expired
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                status = errText(ctx, e)
            } finally {
                busy = false
            }
        }
    }

    val scanner = rememberLauncherForActivityResult(ScanContract()) { result ->
        result.contents?.let(::connect)
    }
    // QR со снимка экрана: команда отправлена с этого же телефона, камерой его не отсканировать
    val gallery = rememberLauncherForActivityResult(ActivityResultContracts.PickVisualMedia()) { uri ->
        if (uri == null) return@rememberLauncherForActivityResult
        busy = true
        scope.launch {
            val text = QrImage.decode(ctx, uri)
            busy = false
            if (text == null) status = noQr else connect(text)
        }
    }
    // alertsvitlo://link?… открыли нажатием на ссылку (MainActivity передаёт её сюда)
    LaunchedEffect(incoming.value) {
        incoming.value?.let { incoming.value = null; connect(it) }
    }

    Column(
        Modifier.fillMaxSize().safeDrawingPadding().padding(24.dp).verticalScroll(rememberScrollState()),
        verticalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        Text(stringResource(R.string.link_title), style = MaterialTheme.typography.headlineSmall)
        lost?.let { Text(it, color = MaterialTheme.colorScheme.error) }
        Text(stringResource(R.string.link_text))
        val prompt = stringResource(R.string.link_scan_prompt)
        Button(
            enabled = !busy,
            modifier = Modifier.fillMaxWidth(),
            onClick = {
                scanner.launch(
                    ScanOptions()
                        .setDesiredBarcodeFormats(ScanOptions.QR_CODE)
                        .setPrompt(prompt)
                        .setBeepEnabled(false)
                        .setOrientationLocked(true)
                )
            },
        ) { Text(stringResource(R.string.link_scan)) }
        OutlinedButton(
            enabled = !busy,
            modifier = Modifier.fillMaxWidth(),
            onClick = {
                gallery.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly))
            },
        ) { Text(stringResource(R.string.link_gallery)) }
        OutlinedButton(
            enabled = !busy,
            modifier = Modifier.fillMaxWidth(),
            onClick = {
                val clip = ctx.getSystemService(android.content.ClipboardManager::class.java).primaryClip
                val text = clip?.takeIf { it.itemCount > 0 }?.getItemAt(0)?.coerceToText(ctx)?.toString()
                if (text.isNullOrBlank()) status = clipEmpty else connect(text)
            },
        ) { Text(stringResource(R.string.link_paste)) }
        OutlinedTextField(
            value = url, onValueChange = { url = it }, singleLine = true,
            label = { Text(stringResource(R.string.link_url_hint)) }, modifier = Modifier.fillMaxWidth(),
        )
        if (busy) CircularProgressIndicator()
        status?.let { Text(it, color = MaterialTheme.colorScheme.error) }
    }
}

// ---------- Основной экран: вкладки ----------

private enum class Tab(val icon: String, val label: Int) {
    Summary("🏠", R.string.tab_summary),
    Alerts("🚨", R.string.tab_alerts),
    Power("💡", R.string.tab_power),
    Map("🗺", R.string.tab_map),
    Feed("📜", R.string.tab_feed),
    More("⚙️", R.string.tab_settings),
}

@Composable
fun MainScreen(api: Api, prefs: Prefs, pushText: MutableState<Opened?>, onUnlink: () -> Unit) {
    var tab by rememberSaveable { mutableStateOf(Tab.Summary) }
    var reload by remember { mutableIntStateOf(0) }
    val activity = LocalActivity.current
    val app = LocalContext.current.applicationContext

    // Новая версия: сами проверяем раз в сутки и только при открытом приложении, показываем карточкой.
    var newVersion by rememberSaveable { mutableStateOf<String?>(null) }
    val updateNow = remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    LifecycleResumeEffect(Unit) {
        val now = System.currentTimeMillis()
        val job = if (now - prefs.updateCheckAt in 0..DAY_MS) null else scope.launch {
            try {
                val found = Updater.check(BuildConfig.VERSION_NAME)
                if (found !is Updater.Check.Building) prefs.updateCheckAt = now
                newVersion = (found as? Updater.Check.Found)?.version
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                // нет связи с GitHub — проверим при следующем открытии
            }
        }
        onPauseOrDispose { job?.cancel() }
    }

    // Разрешение на уведомления и токен Firebase для бота — при каждом запуске (токен мог смениться).
    val notifPerm = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { }
    LaunchedEffect(Unit) {
        notifPerm.launch(android.Manifest.permission.POST_NOTIFICATIONS)
        Push.scope.launch { runCatching { Push.sync(app) } }
    }
    // Нажали на push — открываем его экран: тревоги/відбій → «Тривоги», свет/график → «Світло», остальное → лента.
    val opened = pushText.value
    var askExit by remember { mutableStateOf(false) }
    var askLogout by remember { mutableStateOf(false) }
    if (askExit) {
        // «Закрити» — только убрать приложение с экрана (push приходят дальше);
        // «Вийти з акаунта» — отвязать телефон от бота, нужен новый QR
        AlertDialog(
            onDismissRequest = { askExit = false },
            title = { Text(stringResource(R.string.exit_title)) },
            text = {
                Column {
                    TextButton(modifier = Modifier.fillMaxWidth(), onClick = { askExit = false; activity?.finishAndRemoveTask() }) {
                        Text(stringResource(R.string.exit_close))
                    }
                    TextButton(modifier = Modifier.fillMaxWidth(), onClick = { askExit = false; askLogout = true }) {
                        Text(stringResource(R.string.exit_logout))
                    }
                }
            },
            confirmButton = { TextButton(onClick = { askExit = false }) { Text(stringResource(R.string.cancel)) } },
        )
    }
    if (askLogout) {
        AlertDialog(
            onDismissRequest = { askLogout = false },
            text = { Text(stringResource(R.string.unlink_confirm)) },
            confirmButton = { TextButton(onClick = { askLogout = false; onUnlink() }) { Text(stringResource(R.string.yes)) } },
            dismissButton = { TextButton(onClick = { askLogout = false }) { Text(stringResource(R.string.cancel)) } },
        )
    }
    LaunchedEffect(opened) { if (opened != null) { tab = tabFor(opened.kind); reload++ } }
    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text(stringResource(tab.label)) },
                actions = {
                    TextButton(onClick = { reload++ }) { Text(stringResource(R.string.refresh)) }
                    TextButton(onClick = { askExit = true }) { Text(stringResource(R.string.exit)) }
                },
            )
        },
        bottomBar = {
            NavigationBar {
                Tab.entries.forEach { t ->
                    NavigationBarItem(
                        selected = t == tab, onClick = { tab = t },
                        alwaysShowLabel = false,     // вкладок шесть: все подписи сразу не влезают
                        icon = { Text(t.icon) },
                        label = { Text(stringResource(t.label), maxLines = 1) },
                    )
                }
            }
        },
    ) { pad ->
        Column(Modifier.padding(pad).fillMaxSize()) {
            newVersion?.let { v ->
                Card(Modifier.fillMaxWidth().padding(start = 16.dp, end = 16.dp, top = 8.dp)) {
                    Column(Modifier.padding(start = 16.dp, end = 8.dp, top = 8.dp)) {
                        Text(stringResource(R.string.update_card, v))
                        Row {
                            TextButton(onClick = { newVersion = null; tab = Tab.More; updateNow.value = true }) {
                                Text(stringResource(R.string.update_card_yes))
                            }
                            TextButton(onClick = { newVersion = null }) { Text(stringResource(R.string.update_card_later)) }
                        }
                    }
                }
            }
            opened?.let { o ->
                // текст уведомления — карточкой над экраном, ✕ убирает
                Card(Modifier.fillMaxWidth().padding(start = 16.dp, end = 16.dp, top = 8.dp)) {
                    Row(Modifier.padding(start = 16.dp, top = 8.dp, bottom = 8.dp), verticalAlignment = Alignment.Top) {
                        Column(Modifier.weight(1f).heightIn(max = 220.dp).verticalScroll(rememberScrollState())) {
                            Text(stringResource(R.string.push_title), style = MaterialTheme.typography.labelMedium)
                            SelectionContainer { Text(o.text) }
                        }
                        TextButton(onClick = { pushText.value = null }) { Text("✕") }
                    }
                }
            }
            Box(Modifier.weight(1f).fillMaxWidth()) {
            when (tab) {
                Tab.Summary -> SummaryTab(api, reload)
                Tab.Alerts -> AlertsTab(api, reload)
                Tab.Power -> PowerTab(api, reload)
                Tab.Map -> MapTab(api, reload)
                Tab.Feed -> FeedTab(api, reload)
                Tab.More -> MoreTab(api, prefs, reload, updateNow, onUnlink)
            }
            }
        }
    }
}

/** Что открыть по нажатому push. */
data class Opened(val text: String, val kind: String)

fun opened(intent: Intent): Opened? =
    intent.getStringExtra(Push.EXTRA_TEXT)?.let { Opened(it, intent.getStringExtra(Push.EXTRA_KIND) ?: "alert") }

/** Вкладка для вида сообщения (виды — bot/applink.py KINDS). */
private fun tabFor(kind: String): Tab = when (kind) {
    "alert", "clear" -> Tab.Alerts
    "power", "schedule" -> Tab.Power
    else -> Tab.Feed
}

/** Данные экрана: последние удачные (data), ошибка последней загрузки и время данных. */
data class Load<T>(val data: T? = null, val error: Throwable? = null, val at: Long = 0, val tried: Long = 0, val busy: Boolean = true)

/**
 * Загружает данные при открытии экрана и по кнопке «Оновити»; live — ещё и по приходу push и при
 * возврате в приложение, если им больше минуты. Пока грузится новое или связи нет — остаётся старое.
 */
@Composable
fun <T> rememberLoad(key: Any, reload: Int, live: Boolean = true, load: suspend () -> T): Load<T> {
    var state by remember(key) { mutableStateOf(Load<T>()) }
    var again by remember(key) { mutableIntStateOf(0) }
    val pushes = if (live) Push.arrived.collectAsStateWithLifecycle().value else 0
    if (live) {
        LifecycleResumeEffect(key) {
            if (state.tried > 0 && System.currentTimeMillis() - state.tried > STALE_MS) again++
            onPauseOrDispose { }
        }
    }
    LaunchedEffect(key, reload, again, pushes) {
        state = state.copy(busy = true)
        state = try {
            val d = load()
            val now = System.currentTimeMillis()
            Load(d, null, now, now, false)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            state.copy(error = e, tried = System.currentTimeMillis(), busy = false)
        }
    }
    return state
}

private const val STALE_MS = 60_000L
private const val DAY_MS = 24 * 60 * 60 * 1000L

/** «оновлено 15:06» и, если обновить не вышло, почему. */
@Composable
fun LoadLine(s: Load<*>, modifier: Modifier = Modifier) {
    val ctx = LocalContext.current
    Column(modifier) {
        if (s.at > 0) {
            val t = java.time.Instant.ofEpochMilli(s.at).atZone(ZoneId.of("Europe/Kyiv")).toOffsetDateTime().toString()
            Text(
                stringResource(R.string.updated_at, hm(t)) + if (s.busy) " · " + stringResource(R.string.widget_loading) else "",
                style = MaterialTheme.typography.bodySmall,
            )
        }
        s.error?.let { Text(errText(ctx, it), color = MaterialTheme.colorScheme.error) }
    }
}

@Composable
fun <T : Any> Loader(key: Any, reload: Int = 0, live: Boolean = true, load: suspend () -> T, content: @Composable (T) -> Unit) {
    val s = rememberLoad(key, reload, live, load)
    Column(Modifier.fillMaxSize()) {
        LoadLine(s, Modifier.padding(start = 16.dp, end = 16.dp, top = 4.dp))
        val d = s.data
        if (d != null) Box(Modifier.weight(1f).fillMaxWidth()) { content(d) }
        else if (s.busy) Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { CircularProgressIndicator() }
    }
}

fun errText(ctx: android.content.Context, e: Throwable): String = when (e) {
    is ApiError.Network -> ctx.getString(R.string.err_network, e.message)
    is ApiError.BadToken -> ctx.getString(R.string.err_token)
    is ApiError.BadUrl -> ctx.getString(R.string.err_url)
    is ApiError.NotFound -> ctx.getString(R.string.err_server, 404)
    is ApiError.Server -> ctx.getString(R.string.err_server, e.code)
    is ApiError.ReadOnly -> ctx.getString(R.string.edit_readonly, "…")
    is ApiError.Rejected -> ctx.getString(R.string.err_rejected, e.error)
    is ApiError.FunnelOff -> ctx.getString(R.string.err_funnel_off)
    is ApiError.Busy -> ctx.getString(R.string.err_busy)
    else -> e.message ?: e.javaClass.simpleName
}

@Composable
fun Page(content: @Composable () -> Unit) {
    Column(
        Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) { content() }
}

@Composable
fun TextCard(title: String?, text: String, foot: String? = null) {
    Card(Modifier.fillMaxWidth()) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            title?.let { Text(it, style = MaterialTheme.typography.titleMedium) }
            SelectionContainer { Text(text) }
            foot?.let { Text(it, style = MaterialTheme.typography.bodySmall) }
        }
    }
}

private val HM = DateTimeFormatter.ofPattern("HH:mm")
private val DHM = DateTimeFormatter.ofPattern("dd.MM HH:mm")

/** Время из API (ISO с часовым поясом) → «14:30», не сегодня — «19.12 14:30». */
fun hm(iso: String?): String {
    if (iso.isNullOrBlank()) return ""
    return try {
        val t = OffsetDateTime.parse(iso).atZoneSameInstant(ZoneId.of("Europe/Kyiv"))
        if (t.toLocalDate() == LocalDate.now(ZoneId.of("Europe/Kyiv"))) t.format(HM) else t.format(DHM)
    } catch (_: Exception) {
        iso
    }
}

fun JSONObject.str(name: String): String? = if (isNull(name)) null else optString(name)

// ---------- Вкладки ----------

@Composable
fun SummaryTab(api: Api, reload: Int) {
    Loader("summary", reload, load = { api.summary() }) { d ->
        val al = d.getJSONObject("alerts")
        val ctx = LocalContext.current
        Page {
            TextCard(stringResource(R.string.alerts_now), al.optString("text"),
                al.str("source")?.let { stringResource(R.string.source, it) })
            val pw = d.optJSONArray("power")
            if (pw != null && pw.length() > 0) {
                val lines = (0 until pw.length()).joinToString("\n\n") { i ->
                    val q = pw.getJSONObject(i)
                    val head = when {
                        q.str("queue") == null -> q.str("oblast") ?: ""
                        pw.length() > 1 && q.str("oblast") != null ->
                            ctx.getString(R.string.queue_ob, q.str("oblast"), q.str("queue"))
                        else -> ctx.getString(R.string.queue, q.str("queue"))
                    }
                    val now = if (q.optBoolean("off_now")) ctx.getString(R.string.off_now, hm(q.str("on_at")))
                    else ctx.getString(R.string.on_now)
                    val next = q.str("next_off")?.let { ctx.getString(R.string.next_off, hm(it), hm(q.str("next_on"))) }
                        ?: ctx.getString(R.string.no_next)
                    listOf(head, now, next).filter { it.isNotBlank() }.joinToString("\n")
                }
                TextCard(stringResource(R.string.power_now), lines)
            }
        }
    }
}

@Composable
fun AlertsTab(api: Api, reload: Int) {
    var days by rememberSaveable { mutableIntStateOf(1) }
    Loader("alerts/$days", reload, load = { api.alerts() to api.stats(days) }) { (al, st) ->
        Page {
            TextCard(null, al.optString("text"), al.str("source")?.let { stringResource(R.string.source, it) })
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                FilterChip(selected = days == 1, onClick = { days = 1 }, label = { Text("📊 24 h") })
                FilterChip(selected = days == 7, onClick = { days = 7 }, label = { Text("📅 7 d") })
            }
            TextCard(null, st.optString("text"))
        }
    }
}

@Composable
fun PowerTab(api: Api, reload: Int) {
    Loader("power", reload, load = { api.power() }) { d ->
        Page { TextCard(null, d.optString("text")) }
    }
}

@Composable
fun MapTab(api: Api, reload: Int) {
    var day by rememberSaveable { mutableStateOf(false) }
    Column(Modifier.fillMaxSize()) {
        Row(Modifier.padding(horizontal = 16.dp, vertical = 8.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            FilterChip(selected = !day, onClick = { day = false }, label = { Text(stringResource(R.string.map_now)) })
            FilterChip(selected = day, onClick = { day = true }, label = { Text(stringResource(R.string.map_24)) })
        }
        Loader("map/$day", reload, load = {
            val png = if (day) api.map24() else api.map()
            BitmapFactory.decodeByteArray(png, 0, png.size) ?: throw ApiError.Server(503)
        }) { bmp ->
            Image(
                bmp.asImageBitmap(), contentDescription = stringResource(R.string.tab_map),
                modifier = Modifier.fillMaxWidth().padding(8.dp), contentScale = ContentScale.FillWidth,
            )
        }
    }
}

private val FEED_TIME = DateTimeFormatter.ofPattern("dd.MM HH:mm")

@Composable
fun FeedTab(api: Api, reload: Int) {
    Loader("feed", reload, load = { api.messages() }) { d ->
        val items = d.optJSONArray("items")
        if (items == null || items.length() == 0) {
            Page { Text(stringResource(R.string.feed_empty)) }
        } else {
            val list = (0 until items.length()).map { items.getJSONObject(it) }
            // как в Telegram: новые снизу, лента открывается на последнем (API отдаёт от новых к старым)
            // пришло новое, а лента стояла в самом низу — показать его (место в истории не сбивать)
            val state = rememberLazyListState()
            LaunchedEffect(list.first().optLong("id")) {
                if (state.firstVisibleItemIndex <= 1) state.scrollToItem(0)
            }
            LazyColumn(
                state = state,
                modifier = Modifier.fillMaxSize(),
                reverseLayout = true,
                contentPadding = PaddingValues(16.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp, Alignment.Bottom),
            ) {
                items(list, key = { it.optLong("id") }) { m ->
                    val ts = java.time.Instant.ofEpochMilli((m.optDouble("ts") * 1000).toLong())
                        .atZone(ZoneId.of("Europe/Kyiv")).format(FEED_TIME)
                    TextCard(null, m.optString("text"), ts)
                }
            }
        }
    }
}

@Composable
fun MoreTab(api: Api, prefs: Prefs, reload: Int, updateNow: MutableState<Boolean>, onUnlink: () -> Unit) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    var updStatus by remember { mutableStateOf<String?>(null) }
    var found by remember { mutableStateOf<Updater.Check.Found?>(null) }
    var progress by remember { mutableStateOf<Pair<Long, Long>?>(null) }   // скачано / всего байт
    var updating by remember { mutableStateOf(false) }
    var askUnlink by remember { mutableStateOf(false) }
    var editing by rememberSaveable { mutableStateOf(false) }
    var saved by remember { mutableIntStateOf(0) }
    var bio by remember { mutableStateOf(prefs.confirmBio) }
    var pushOn by remember { mutableStateOf(prefs.pushOn) }
    var kindsOff by remember { mutableStateOf(prefs.kindsOff) }
    val updatesAt = remember { BringIntoViewRequester() }
    var askLang by remember { mutableStateOf(false) }

    BackHandler(enabled = editing) { editing = false }
    if (editing) {
        EditSettings(api, prefs) { msg ->
            editing = false
            updStatus = msg
            saved++
        }
        return
    }

    fun checkUpdates() {
        updStatus = ctx.getString(R.string.update_checking)
        progress = null
        scope.launch {
            updStatus = try {
                when (val c = Updater.check(BuildConfig.VERSION_NAME)) {
                    Updater.Check.UpToDate -> ctx.getString(R.string.update_none)
                    Updater.Check.Building -> ctx.getString(R.string.update_building)
                    is Updater.Check.Found -> { found = c; null }
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                ctx.getString(R.string.update_failed, e.message ?: e.javaClass.simpleName)
            }
        }
    }

    // Из бота — только верхняя часть; уведомления, язык и обновление работают и без связи.
    val s = rememberLoad("more/$saved", reload) { api.me() to api.settings() }
    val me = s.data?.first
    // кнопка «Оновити» на карточке о новой версии: сразу проверяем и показываем этот раздел
    // (прокрутка — когда верх экрана загрузился, иначе он сдвинет раздел вниз)
    LaunchedEffect(updateNow.value) { if (updateNow.value) checkUpdates() }
    LaunchedEffect(updateNow.value, s.busy) {
        if (!updateNow.value || s.busy) return@LaunchedEffect
        withFrameNanos { }          // до первого кадра прокручивать ещё нечего
        updatesAt.bringIntoView()
        updateNow.value = false
    }
    LaunchedEffect(me) { me?.let { prefs.device = it.optString("device") } }
    Page {
        LoadLine(s)
        if (me == null) {
            if (s.busy) CircularProgressIndicator()
        } else {
            val chat = me.optJSONObject("chat")
            Text(stringResource(R.string.device, me.optString("device"), chat?.str("title") ?: chat?.optString("id") ?: ""))
            TextCard(stringResource(R.string.settings_title), s.data.second.optString("text"))
            if (me.optString("level") == "full") {
                Button(modifier = Modifier.fillMaxWidth(), onClick = { updStatus = null; editing = true }) {
                    Text(stringResource(R.string.edit_settings))
                }
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(stringResource(R.string.bio_toggle), Modifier.weight(1f))
                    Switch(checked = bio, onCheckedChange = { on ->
                        scope.launch {
                            // выключить защиту может только тот, кто её пройдёт
                            if (on || !Auth.available(ctx) ||
                                Auth.confirm(ctx, ctx.getString(R.string.bio_off), ctx.getString(R.string.bio_toggle))
                            ) {
                                bio = on
                                prefs.confirmBio = on
                            }
                        }
                    })
                }
            } else {
                Text(stringResource(R.string.edit_readonly, me.optString("device")), style = MaterialTheme.typography.bodySmall)
            }
        }
        HorizontalDivider()
        Text(stringResource(R.string.notif_title), style = MaterialTheme.typography.titleMedium)
        val permOk = ctx.checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS) ==
            PackageManager.PERMISSION_GRANTED
        val pushState = when {
            !Push.built -> R.string.push_off_build
            !pushOn -> R.string.push_off_user
            !permOk -> R.string.push_no_perm
            me == null -> null
            !me.optBoolean("push") -> R.string.push_off_server
            else -> R.string.push_on
        }
        pushState?.let { Text(stringResource(it), style = MaterialTheme.typography.bodySmall) }
        SwitchRow(stringResource(R.string.push_master), pushOn) {
            pushOn = it
            prefs.pushOn = it
            // нет связи — бот узнает при следующем открытии, а на телефоне выбор действует сразу
            Push.scope.launch { runCatching { Push.sync(ctx.applicationContext) } }
        }
        if (pushOn) {
            Push.kinds.forEach { (kind, name) ->
                SwitchRow(stringResource(name), kind !in kindsOff) { on ->
                    kindsOff = if (on) kindsOff - kind else kindsOff + kind
                    prefs.kindsOff = kindsOff
                }
            }
        }
        // системные настройки уведомлений приложения: звук и важность каждого вида
        OutlinedButton(modifier = Modifier.fillMaxWidth(), onClick = {
            ctx.startActivity(
                Intent(android.provider.Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                    .putExtra(android.provider.Settings.EXTRA_APP_PACKAGE, ctx.packageName)
            )
        }) {
            Text(stringResource(R.string.notif_settings))
        }
        HorizontalDivider()
        OutlinedButton(modifier = Modifier.fillMaxWidth(), onClick = { askLang = true }) {
            Text(stringResource(R.string.lang_button))
        }
        Column(Modifier.bringIntoViewRequester(updatesAt), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedButton(modifier = Modifier.fillMaxWidth(), enabled = !updating, onClick = ::checkUpdates) {
                Text(stringResource(R.string.check_updates))
            }
            progress?.let { (done, total) ->
                if (total > 0) LinearProgressIndicator(progress = { done.toFloat() / total }, modifier = Modifier.fillMaxWidth())
                else LinearProgressIndicator(modifier = Modifier.fillMaxWidth())
                Text(
                    if (total > 0) stringResource(R.string.update_progress, mb(done), mb(total), (done * 100 / total).toInt())
                    else stringResource(R.string.update_progress_nototal, mb(done)),
                    style = MaterialTheme.typography.bodySmall,
                )
            }
            updStatus?.let { Text(it) }
        }
        OutlinedButton(modifier = Modifier.fillMaxWidth(), onClick = { askUnlink = true }) {
            Text(stringResource(R.string.unlink))
        }
        Spacer(Modifier.height(8.dp))
        Text(stringResource(R.string.versions, BuildConfig.VERSION_NAME, me?.optString("version") ?: "…"),
            style = MaterialTheme.typography.bodySmall)
    }

    found?.let { f ->
        AlertDialog(
            onDismissRequest = { found = null },
            text = { Text(stringResource(R.string.update_found, BuildConfig.VERSION_NAME, f.version)) },
            confirmButton = {
                TextButton(onClick = {
                    found = null
                    updating = true
                    updStatus = ctx.getString(R.string.update_downloading, f.version)
                    progress = 0L to -1L
                    scope.launch {
                        updStatus = try {
                            val file = Updater.download(ctx, f.apkUrl) { done, total -> progress = done to total }
                            updStatus = ctx.getString(R.string.update_installing)
                            if (Updater.install(ctx, file)) ctx.getString(R.string.update_installer_open)
                            else ctx.getString(R.string.update_allow)
                        } catch (e: CancellationException) {
                            throw e
                        } catch (e: Exception) {
                            progress = null
                            if (e.message == "SHA-256") ctx.getString(R.string.update_bad_file)
                            else ctx.getString(R.string.update_dl_failed, e.message ?: e.javaClass.simpleName)
                        } finally {
                            updating = false
                        }
                    }
                }) { Text(stringResource(R.string.install)) }
            },
            dismissButton = { TextButton(onClick = { found = null }) { Text(stringResource(R.string.cancel)) } },
        )
    }
    if (askLang) {
        LanguageDialog { askLang = false }
    }
    if (askUnlink) {
        AlertDialog(
            onDismissRequest = { askUnlink = false },
            text = { Text(stringResource(R.string.unlink_confirm)) },
            confirmButton = { TextButton(onClick = { askUnlink = false; onUnlink() }) { Text(stringResource(R.string.yes)) } },
            dismissButton = { TextButton(onClick = { askUnlink = false }) { Text(stringResource(R.string.cancel)) } },
        )
    }
}

@Composable
fun SwitchRow(text: String, on: Boolean, onChange: (Boolean) -> Unit) {
    Row(verticalAlignment = Alignment.CenterVertically) {
        Text(text, Modifier.weight(1f))
        Switch(checked = on, onCheckedChange = onChange)
    }
}

/** Язык приложения (Android 13+, LocaleManager): «как в системе», українська или русский.
 *  Android сам перезапускает экран с новым языком и показывает выбор в настройках приложения. */
@Composable
fun LanguageDialog(onDone: () -> Unit) {
    val ctx = LocalContext.current
    val lm = ctx.getSystemService(LocaleManager::class.java)
    val now = lm.applicationLocales.toLanguageTags()
    fun pick(tag: String) {
        lm.applicationLocales = if (tag.isEmpty()) LocaleList.getEmptyLocaleList() else LocaleList.forLanguageTags(tag)
        onDone()
    }
    AlertDialog(
        onDismissRequest = onDone,
        title = { Text(stringResource(R.string.lang_title)) },
        text = {
            Column {
                listOf("" to R.string.lang_system, "uk" to R.string.lang_uk, "ru" to R.string.lang_ru).forEach { (tag, name) ->
                    TextButton(modifier = Modifier.fillMaxWidth(), onClick = { pick(tag) }) {
                        Text((if (now == tag) "✓ " else "") + stringResource(name))
                    }
                }
            }
        },
        confirmButton = { TextButton(onClick = onDone) { Text(stringResource(R.string.cancel)) } },
    )
}

/** Байты → «3,4» (МБ, один знак). */
fun mb(bytes: Long): String = String.format(java.util.Locale.getDefault(), "%.1f", bytes / 1048576.0)
