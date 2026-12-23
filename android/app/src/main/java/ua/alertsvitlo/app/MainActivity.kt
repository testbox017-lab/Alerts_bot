@file:OptIn(ExperimentalMaterial3Api::class)

package ua.alertsvitlo.app

import android.app.LocaleManager
import android.content.Intent
import android.content.res.Configuration
import android.provider.Settings
import android.os.Bundle
import android.os.LocaleList
import androidx.activity.ComponentActivity
import androidx.activity.compose.LocalActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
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
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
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
import androidx.compose.runtime.saveable.rememberSaveableStateHolder
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalResources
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
import kotlinx.coroutines.async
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

    override fun onStart() {
        super.onStart()
        AppLock.onStart(this)
    }

    override fun onStop() {
        super.onStop()
        AppLock.onStop()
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
        QuickAccess.publish(this)
        val prefs = Prefs(this)
        setContent {
            val ctx = LocalContext.current
            val scheme = if (isSystemInDarkTheme()) dynamicDarkColorScheme(ctx) else dynamicLightColorScheme(ctx)
            MaterialTheme(colorScheme = scheme) {
                Surface(Modifier.fillMaxSize()) {
                    val change by Session.changes.collectAsState()
                    val token = remember(change) { prefs.token }
                    val screens = rememberSaveableStateHolder()
                    val linked = remember(change) { prefs.linked }
                    // без подключения закрывать нечего, а отпечаток посреди сканирования QR только помешал бы
                    if (linked && AppLock.closed(ctx)) AppLockScreen()
                    else if (linked) {
                        // новое подключение — все экраны с нуля: в них не должно остаться чужого чата;
                        // после отпечатка — то же место, что и до него
                        key(token) {
                            screens.SaveableStateProvider(token.hashCode()) {
                                MainScreen(remember { Session.api(ctx) }, prefs, pushText) {
                                    pushText.value = null
                                    Session.logout(ctx)
                                }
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
                val clip = ctx.getSystemService(android.content.ClipboardManager::class.java).primaryClip
                val text = clip?.takeIf { it.itemCount > 0 }?.getItemAt(0)?.coerceToText(ctx)?.toString()
                if (text.isNullOrBlank()) status = clipEmpty else connect(text)
            },
        ) { Text(stringResource(R.string.link_paste)) }
        OutlinedButton(
            enabled = !busy,
            modifier = Modifier.fillMaxWidth(),
            onClick = {
                gallery.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly))
            },
        ) { Text(stringResource(R.string.link_gallery)) }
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
    val scope = rememberCoroutineScope()
    LifecycleResumeEffect(Unit) {
        val job = scope.launch { AppUpdate.daily(app)?.let { newVersion = it } }
        onPauseOrDispose { job.cancel() }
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
    if (askExit) ExitDialog(onClose = { askExit = false }, onLogout = { askExit = false; onUnlink() })
    LaunchedEffect(opened) {
        if (opened == null) return@LaunchedEffect
        tab = tabFor(opened.kind)
        reload++
        if (opened.text.isBlank()) pushText.value = null    // ярлык или плитка: только открыть экран
    }
    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text(stringResource(tab.label)) },
                actions = {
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
                UpdateBanner(v, onOpen = { newVersion = null; tab = Tab.More }, onClose = { newVersion = null })
            }
            opened?.takeIf { it.text.isNotBlank() }?.let { o ->
                // текст уведомления — карточкой над экраном, ✕ убирает
                Card(
                    Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 6.dp),
                    colors = CardDefaults.cardColors(
                        containerColor = if (o.kind == "alert") MaterialTheme.colorScheme.errorContainer
                        else MaterialTheme.colorScheme.secondaryContainer
                    ),
                ) {
                    Row(Modifier.padding(start = 12.dp, top = 8.dp, bottom = 8.dp), verticalAlignment = Alignment.Top) {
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
                Tab.More -> MoreTab(api, prefs, reload) { askExit = true }
            }
            }
        }
    }
}

/** Что открыть по нажатому push; без текста — по ярлыку или плитке (QuickAccess). */
data class Opened(val text: String, val kind: String)

fun opened(intent: Intent): Opened? =
    intent.getStringExtra(Push.EXTRA_TEXT)?.let { Opened(it, intent.getStringExtra(Push.EXTRA_KIND) ?: "alert") }
        ?: QuickAccess.screen(intent)?.let { Opened("", it) }

/** Вкладка для вида сообщения (виды — bot/applink.py KINDS) или экрана из ярлыка (TileSource.screens). */
private fun tabFor(kind: String): Tab = when (kind) {
    "alert", "clear", "alerts" -> Tab.Alerts
    "map" -> Tab.Map
    "power", "schedule" -> Tab.Power
    else -> Tab.Feed
}

/** Данные экрана: последние удачные (data), ошибка последней загрузки и время данных. */
data class Load<T>(val data: T? = null, val error: Throwable? = null, val at: Long = 0, val tried: Long = 0, val busy: Boolean = true,
    val refresh: () -> Unit = {})

/**
 * Загружает данные при открытии экрана и жестом вниз; live — ещё и по приходу push и при
 * возврате в приложение, если им больше минуты. Пока грузится новое или связи нет — остаётся старое,
 * а на только что открытом экране — последний ответ бота, сохранённый на телефоне (кроме черновика правок).
 */
@Composable
fun <T> rememberLoad(api: Api, key: Any, reload: Int, live: Boolean = true, load: suspend (Api) -> T): Load<T> {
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
        if (live && state.data == null) {
            val phone = api.saved()
            try {
                state = state.copy(data = load(phone), at = phone.savedAt)
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {        // ещё не сохраняли или формат уже другой — ждём бота
            }
        }
        state = try {
            val d = load(api)
            val now = System.currentTimeMillis()
            state.copy(data = d, error = null, at = now, tried = now, busy = false)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            state.copy(error = e, tried = System.currentTimeMillis(), busy = false)
        }
    }
    return state.copy(refresh = { again++ })
}

private const val STALE_MS = 60_000L

/** «оновлено 15:06» и, если обновить не вышло, почему. */
@Composable
fun LoadLine(s: Load<*>, modifier: Modifier = Modifier) {
    val ctx = LocalContext.current
    Column(modifier) {
        if (s.at > 0) {
            val t = java.time.Instant.ofEpochMilli(s.at).atZone(ZoneId.of("Europe/Kyiv")).toOffsetDateTime().toString()
            Text(
                (if (s.error != null) "⚠️ " else "") + stringResource(R.string.updated_at, hm(t)) + if (s.busy) " · " + stringResource(R.string.widget_loading) else "",
                style = MaterialTheme.typography.bodySmall,
                color = if (s.error != null) MaterialTheme.colorScheme.error else Color.Unspecified,
            )
        }
        s.error?.let { Text(errText(ctx, it), color = MaterialTheme.colorScheme.error) }
    }
}

@Composable
fun <T : Any> Loader(api: Api, key: Any, reload: Int = 0, live: Boolean = true, line: Boolean = true, load: suspend (Api) -> T, content: @Composable (T) -> Unit) {
    val s = rememberLoad(api, key, reload, live, load)
    val body = @Composable {
        Column(Modifier.fillMaxSize()) {
            if (line || s.error != null) LoadLine(s, Modifier.padding(start = 12.dp, end = 12.dp, top = 4.dp))
            val d = s.data
            if (d != null) Box(Modifier.weight(1f).fillMaxWidth()) { content(d) }
            // прокрутка — чтобы жест «потянуть вниз» работал и на пустом экране
            else Box(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(12.dp)) {
                if (s.busy) Text(stringResource(R.string.widget_loading))
            }
        }
    }
    // без live на экране черновик правок — перечитывать его жестом нельзя
    if (live) PullToRefreshBox(isRefreshing = s.busy, onRefresh = s.refresh, modifier = Modifier.fillMaxSize()) { body() }
    else body()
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
        Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(12.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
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
    Loader(api, "summary", reload, load = { it.summary() }) { d ->
        val al = d.getJSONObject("alerts")
        val ctx = LocalContext.current
        Page {
            AlertsNow(al, stringResource(R.string.alerts_now))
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
    Loader(api, "alerts/$days", reload, load = { it.alerts() to it.stats(days) }) { (al, st) ->
        Page {
            AlertsNow(al, null)
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                FilterChip(selected = days == 1, onClick = { days = 1 }, label = { Text("📊 24 h") })
                FilterChip(selected = days == 7, onClick = { days = 7 }, label = { Text("📅 7 d") })
            }
            TextCard(null, st.optString("text"))
        }
    }
}

private val FEED_TIME = DateTimeFormatter.ofPattern("dd.MM HH:mm")

@Composable
fun FeedTab(api: Api, reload: Int) {
    Loader(api, "feed", reload, load = { it.messages() }) { d ->
        val items = d.optJSONArray("items")
        if (items == null || items.length() == 0) {
            Page { Text(stringResource(R.string.feed_empty)) }
        } else {
            var filter by rememberSaveable { mutableStateOf(FeedFilter.All) }
            val list = (0 until items.length()).map { items.getJSONObject(it) }.filter { filter.accepts(it.str("kind")) }
            Column(Modifier.fillMaxSize()) {
            Chips {
                FeedFilter.entries.forEach { f ->
                    FilterChip(selected = filter == f, onClick = { filter = f }, label = { Text(stringResource(f.label)) })
                }
            }
            if (list.isEmpty()) {
                Page { Text(stringResource(R.string.feed_empty_filter)) }
                return@Column
            }
            // как в Telegram: новые снизу, лента открывается на последнем (API отдаёт от новых к старым)
            // пришло новое, а лента стояла в самом низу — показать его (место в истории не сбивать)
            val state = key(filter) { rememberLazyListState() }
            LaunchedEffect(filter, list.first().optLong("id")) {
                if (state.firstVisibleItemIndex <= 1) state.scrollToItem(0)
            }
            LazyColumn(
                state = state,
                modifier = Modifier.fillMaxSize(),
                reverseLayout = true,
                contentPadding = PaddingValues(12.dp),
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
}

/** «🚪 Вихід»: закрыть приложение (push приходят дальше) или отключить телефон от бота. */
@Composable
fun ExitDialog(onClose: () -> Unit, onLogout: () -> Unit) {
    val activity = LocalActivity.current
    var sure by remember { mutableStateOf(false) }
    AlertDialog(
        onDismissRequest = onClose,
        title = { Text(stringResource(if (sure) R.string.logout_title else R.string.exit_title)) },
        text = { Text(stringResource(if (sure) R.string.logout_text else R.string.exit_text)) },
        confirmButton = {
            if (sure) TextButton(onClick = onLogout) { Text(stringResource(R.string.logout_yes)) }
            else TextButton(onClick = { onClose(); activity?.finishAndRemoveTask() }) { Text(stringResource(R.string.exit_close)) }
        },
        dismissButton = {
            if (sure) TextButton(onClick = onClose) { Text(stringResource(R.string.cancel)) }
            else TextButton(onClick = { sure = true }) { Text(stringResource(R.string.exit_logout)) }
        },
    )
}

/**
 * «⚙️ Ще». Порядок разделов единый для приложений всех ботов (образец — «Монитор»): разделы бота,
 * подключение, push, отпечаток, виджеты, язык, обновление приложения, выход.
 */
@Composable
fun MoreTab(api: Api, prefs: Prefs, reload: Int, onExit: () -> Unit) {
    var editing by rememberSaveable { mutableStateOf(false) }
    var editResult by remember { mutableStateOf<String?>(null) }
    var saved by remember { mutableIntStateOf(0) }
    var askLang by remember { mutableStateOf(false) }

    BackHandler(enabled = editing) { editing = false }
    if (editing) {
        EditSettings(api, prefs) { msg ->
            editing = false
            editResult = msg
            saved++
        }
        return
    }

    // Из бота — только верхняя часть; уведомления, язык и обновление работают и без связи.
    val s = rememberLoad(api, "more/$saved", reload) { it.me() to it.settings() }
    val me = s.data?.first
    val full = me?.optString("level") == "full"
    LaunchedEffect(me) { me?.let { prefs.device = it.optString("device") } }
    PullToRefreshBox(isRefreshing = s.busy, onRefresh = s.refresh, modifier = Modifier.fillMaxSize()) {
        Page {
            LoadLine(s)
            s.data?.let { (_, settings) ->
                TextCard(stringResource(R.string.settings_title), settings.optString("text"))
                if (full) OutlinedButton(modifier = Modifier.fillMaxWidth(), onClick = { editResult = null; editing = true }) {
                    Text(stringResource(R.string.edit_settings))
                }
                editResult?.let { Text(it) }
            }
            Text(stringResource(R.string.conn_url, prefs.url))
            if (me != null) {
                val chat = me.optJSONObject("chat")
                Text(stringResource(R.string.conn_device, me.optString("device")))
                Text(stringResource(R.string.conn_chat, chat?.str("title") ?: chat?.optString("id") ?: ""))
                Text(stringResource(if (full) R.string.conn_full else R.string.conn_read))
                if (!full) Text(
                    stringResource(R.string.edit_readonly, me.optString("device")), style = MaterialTheme.typography.bodySmall,
                )
                Text(stringResource(R.string.conn_bot, me.optString("version")))
            }
            if (s.error != null) OutlinedButton(onClick = s.refresh) { Text(stringResource(R.string.conn_retry)) }
            PushSection(api, prefs, me)
            if (Push.built) LoudSection(prefs)
            QuickAccessCard()
            AppLockCard()
            if (full) LockSection(prefs)
            WidgetsCard()
            OutlinedButton(modifier = Modifier.fillMaxWidth(), onClick = { askLang = true }) {
                Text(stringResource(R.string.lang_button))
            }
            UpdateCard(ready = !s.busy)
            Button(modifier = Modifier.fillMaxWidth(), onClick = onExit) { Text(stringResource(R.string.exit)) }
        }
    }
    if (askLang) LanguageDialog { askLang = false }
}

/** «🔔 Push-сповіщення»: состояние, включить/выключить, звук, «лише тривоги» и виды. */
@Composable
private fun PushSection(api: Api, prefs: Prefs, me: JSONObject?) {
    val ctx = LocalContext.current
    val res = LocalResources.current
    fun trouble(m: JSONObject?) =
        if (m != null && !m.optBoolean("push")) res.getString(R.string.push_off_server) else null
    PushCard(
        unavailable = if (Push.built) null else stringResource(R.string.push_off_build),
        trouble = trouble(me),
        wanted = prefs.pushOn,
        onWanted = { prefs.pushOn = it },
        kinds = Push.kinds.map { (id, name) ->
            PushKind(id, "${Push.icon(id)} ${stringResource(name)}", alarm = id == "alert" || id == "clear")
        },
        off = prefs.kindsOff,
        onOff = { prefs.kindsOff = it },
        sync = {
            try {
                // не на экране: ушли с вкладки — бот всё равно должен узнать
                Push.scope.async { Push.sync(ctx.applicationContext) }.await()
                if (prefs.pushOn) trouble(api.me()) else null
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                res.getString(R.string.push_no_link)
            }
        },
        probe = api::pushTest,
    )
}

/** «📢 Гучна тривога»: отдельный звук, который слышно и в «Не беспокоить». */
@Composable
fun LoudSection(prefs: Prefs) {
    val ctx = LocalContext.current
    var on by remember { mutableStateOf(prefs.loud) }
    fun open(vararg actions: Intent) {      // не у всех оболочек есть все экраны настроек
        actions.any { a -> runCatching { ctx.startActivity(a) }.isSuccess }
    }
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        SwitchRow(stringResource(R.string.loud_toggle), on, stringResource(R.string.loud_hint)) {
            if (it) Push.loudChannel(ctx)
            on = it
            prefs.loud = it
        }
        if (on) {
            OutlinedButton(modifier = Modifier.fillMaxWidth(), onClick = { Push.loudSample(ctx) }) { Text(stringResource(R.string.loud_try)) }
            Text(stringResource(R.string.loud_dnd), style = MaterialTheme.typography.bodySmall)
            OutlinedButton(modifier = Modifier.fillMaxWidth(), onClick = {
                open(Intent(Settings.ACTION_ZEN_MODE_PRIORITY_SETTINGS), Intent(Settings.ACTION_SOUND_SETTINGS))
            }) { Text(stringResource(R.string.loud_dnd_open)) }
            OutlinedButton(modifier = Modifier.fillMaxWidth(), onClick = {
                open(
                    Intent(Settings.ACTION_CHANNEL_NOTIFICATION_SETTINGS)
                        .putExtra(Settings.EXTRA_APP_PACKAGE, ctx.packageName).putExtra(Settings.EXTRA_CHANNEL_ID, Push.CH_LOUD),
                    Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS).putExtra(Settings.EXTRA_APP_PACKAGE, ctx.packageName),
                )
            }) { Text(stringResource(R.string.loud_channel)) }
        }
    }
}

/** «🔒 Відбиток перед змінами». Выключить защиту может только тот, кто её пройдёт. */
@Composable
private fun LockSection(prefs: Prefs) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    var bio by remember { mutableStateOf(prefs.confirmBio) }
    SwitchRow(stringResource(R.string.bio_toggle), bio, stringResource(R.string.bio_hint)) { on ->
        scope.launch {
            if (on || !Auth.available(ctx) ||
                Auth.confirm(ctx, ctx.getString(R.string.bio_off), ctx.getString(R.string.bio_toggle))
            ) {
                bio = on
                prefs.confirmBio = on
            }
        }
    }
}

@Composable
fun SwitchRow(text: String, on: Boolean, hint: String? = null, onChange: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(text)
            hint?.let { Text(it, style = MaterialTheme.typography.bodySmall) }
        }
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
