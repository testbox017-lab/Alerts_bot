package ua.alertsvitlo.app

import android.Manifest
import android.app.ActivityManager
import android.app.NotificationManager
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.provider.Settings
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.LifecycleResumeEffect
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import java.util.Locale
import java.util.UUID

/*
 * Раздел «🔔 Push-уведомления» на вкладке «Ещё». Файл одинаков во всех приложениях ботов (отличается только
 * строка package): меняете здесь — перенесите в остальные. Своё у каждого приложения — виды сообщений, слова
 * push_* в strings.xml и связь с ботом (sync).
 */

/** Вид сообщений: [title] — со значком; [alarm] — остаётся при «Только тревоги». */
data class PushKind(val id: String, val title: String, val alarm: Boolean)

/** Что выключено при «Только тревоги»: все виды, кроме тревожных. */
fun quietKinds(kinds: List<PushKind>): Set<String> = kinds.filterNot { it.alarm }.map { it.id }.toSet()

private fun allowed(ctx: Context) = ctx.getSystemService(NotificationManager::class.java).areNotificationsEnabled()

private fun openAndroidSettings(ctx: Context) = ctx.startActivity(
    Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS).putExtra(Settings.EXTRA_APP_PACKAGE, ctx.packageName)
)

private fun openBatterySettings(ctx: Context) = ctx.startActivity(
    Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", ctx.packageName, null))
)

/** Проверка push: [due] — когда бот должен его отправить, [got] — когда он пришёл (0 — ещё нет). */
data class PushProbe(val id: String, val due: Long, val got: Long) {
    enum class State { LOCK, WAIT, OK, SLOW, LOST }

    /** Сколько push шёл, мс. */
    val took: Long get() = (got - due).coerceAtLeast(0)

    fun state(now: Long): State = when {
        got > 0 -> if (took > SLOW_MS) State.SLOW else State.OK
        now < due -> State.LOCK
        now < due + LOST_MS -> State.WAIT
        else -> State.LOST
    }

    /**
     * Проверка хранится в настройках приложения: push может прийти, когда экран закрыт или приложение уже
     * выгружено, а итог нужен при возврате. Метка probe в push говорит, какая это проверка.
     */
    companion object {
        const val SLOW_MS = 10_000L     // дольше — Android придержал push
        const val LOST_MS = 60_000L     // не пришёл за это время — считаем, что не дошёл
        const val LATER_SEC = 30        // отложенная проверка: успеть заблокировать телефон

        private fun prefs(ctx: Context) = ctx.getSharedPreferences("push_probe", Context.MODE_PRIVATE)

        fun load(ctx: Context): PushProbe? {
            val p = prefs(ctx)
            return PushProbe(p.getString("id", null) ?: return null, p.getLong("due", 0), p.getLong("got", 0))
        }

        fun start(ctx: Context, delaySec: Int): PushProbe {
            val probe = PushProbe(UUID.randomUUID().toString(), System.currentTimeMillis() + delaySec * 1000L, 0)
            prefs(ctx).edit().clear().putString("id", probe.id).putLong("due", probe.due).apply()
            return probe
        }

        fun forget(ctx: Context) = prefs(ctx).edit().clear().apply()

        /** Звать из службы FCM первым делом, до всех фильтров: [id] — поле probe пришедшего push. */
        fun arrived(ctx: Context, id: String?) {
            val now = load(ctx) ?: return
            if (id == now.id && now.got == 0L) prefs(ctx).edit().putLong("got", System.currentTimeMillis()).apply()
        }
    }
}

/**
 * Выбор действует на телефоне сразу и без связи; бот узнаёт о нём через [sync].
 *
 * [unavailable] — почему push здесь невозможны вовсе (тогда только этот текст); [trouble] — почему включённые
 * push могут не приходить; [wanted] и [off] — сохранённый выбор; [sync] сообщает боту о выборе и возвращает
 * новую причину сбоя или null; [probe] просит бота прислать пробный push с меткой через столько-то секунд и
 * возвращает код ответа HTTP (0 — нет связи).
 */
@Composable
fun PushCard(
    unavailable: String?,
    trouble: String?,
    wanted: Boolean,
    onWanted: (Boolean) -> Unit,
    kinds: List<PushKind>,
    off: Set<String>,
    onOff: (Set<String>) -> Unit,
    sync: suspend () -> String?,
    probe: suspend (id: String, delaySec: Int) -> Int,
) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    var want by remember { mutableStateOf(wanted) }
    var hidden by remember { mutableStateOf(off) }
    var permOk by remember { mutableStateOf(allowed(ctx)) }
    var problem by remember(trouble) { mutableStateOf(trouble) }
    var busy by remember { mutableStateOf(false) }
    LifecycleResumeEffect(Unit) {   // разрешение могли поменять в настройках Android
        permOk = allowed(ctx)
        onPauseOrDispose { }
    }
    fun tell() {
        busy = true
        scope.launch { try { problem = sync() } finally { busy = false } }
    }
    fun set(on: Boolean) {
        want = on
        onWanted(on)
        tell()
    }
    fun hide(new: Set<String>) {
        hidden = new
        onOff(new)
    }
    val ask = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        permOk = allowed(ctx)
        // запретили раньше — Android больше не спрашивает, разрешить можно только в настройках
        if (granted && permOk) set(true) else openAndroidSettings(ctx)
    }
    val state = when {
        unavailable != null -> unavailable
        !want -> stringResource(R.string.push_off_user)
        !permOk -> stringResource(R.string.push_no_perm)
        else -> problem ?: stringResource(R.string.push_on)
    }
    Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(stringResource(R.string.push_section))
        Text(state, style = MaterialTheme.typography.bodySmall)
        if (unavailable != null) return@Column
        if (!want || !permOk) {
            Button(enabled = !busy, onClick = {
                when {
                    permOk -> set(true)
                    Build.VERSION.SDK_INT >= 33 -> ask.launch(Manifest.permission.POST_NOTIFICATIONS)
                    else -> openAndroidSettings(ctx)
                }
            }) { Text(stringResource(R.string.push_enable)) }
            return@Column
        }
        if (problem != null) OutlinedButton(onClick = ::tell, enabled = !busy) { Text(stringResource(R.string.push_retry)) }
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedButton(onClick = { set(false) }, enabled = !busy) { Text(stringResource(R.string.push_disable)) }
            OutlinedButton(onClick = { openAndroidSettings(ctx) }) { Text(stringResource(R.string.push_sound)) }
        }
        PushCheck { id, delaySec ->
            problem = sync()    // заодно досылает боту токен телефона
            probe(id, delaySec)
        }
        val quiet = quietKinds(kinds)
        KindSwitch(stringResource(R.string.push_only), hidden == quiet, stringResource(R.string.push_only_hint)) {
            hide(if (it) quiet else emptySet())
        }
        Text(stringResource(R.string.push_kinds), style = MaterialTheme.typography.titleSmall)
        Text(stringResource(R.string.push_kinds_hint), style = MaterialTheme.typography.bodySmall)
        kinds.forEach { k ->
            KindSwitch(k.title, k.id !in hidden) { hide(if (it) hidden - k.id else hidden + k.id) }
        }
    }
}

/** «🧪 Проверить push»: за сколько push от бота доходит до этого телефона — сразу и с заблокированным экраном. */
@Composable
private fun PushCheck(send: suspend (String, Int) -> Int) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    var probe by remember { mutableStateOf(PushProbe.load(ctx)) }
    var now by remember { mutableLongStateOf(System.currentTimeMillis()) }
    var failed by remember { mutableStateOf<Int?>(null) }
    var asking by remember { mutableStateOf(false) }
    val state = probe?.state(now)
    val waiting = asking || state == PushProbe.State.LOCK || state == PushProbe.State.WAIT
    // не дошедший за минуту push может прийти позже — тогда итог поправится сам, пока раздел открыт
    LaunchedEffect(probe?.id, probe?.got) {
        while (probe != null && probe?.got == 0L) {
            delay(500)
            now = System.currentTimeMillis()
            probe = PushProbe.load(ctx)
        }
    }
    LifecycleResumeEffect(Unit) {
        now = System.currentTimeMillis()
        probe = PushProbe.load(ctx)
        onPauseOrDispose { }
    }
    fun check(delaySec: Int) {
        failed = null
        asking = true
        scope.launch {
            try {
                val p = PushProbe.start(ctx, delaySec)
                now = System.currentTimeMillis()
                probe = p
                val code = send(p.id, delaySec)
                if (code !in 200..299) {
                    PushProbe.forget(ctx)
                    probe = null
                    failed = code
                }
            } finally {
                asking = false
            }
        }
    }
    OutlinedButton(onClick = { check(0) }, enabled = !waiting) { Text(stringResource(R.string.push_check)) }
    OutlinedButton(onClick = { check(PushProbe.LATER_SEC) }, enabled = !waiting) {
        Text(stringResource(R.string.push_check_locked))
    }
    val p = probe
    val text = when {
        failed != null -> stringResource(
            when (failed) {
                0 -> R.string.push_check_no_link
                404, 405 -> R.string.push_check_old_bot
                409 -> R.string.push_check_no_token
                429 -> R.string.push_check_often
                else -> R.string.push_check_refused
            }
        )
        p == null || state == null -> null
        else -> when (state) {
            PushProbe.State.LOCK -> stringResource(R.string.push_check_lock, ((p.due - now + 999) / 1000).toInt())
            PushProbe.State.WAIT -> stringResource(R.string.push_check_wait)
            PushProbe.State.OK -> stringResource(R.string.push_check_ok, seconds(p.took))
            PushProbe.State.SLOW -> stringResource(R.string.push_check_slow, seconds(p.took))
            PushProbe.State.LOST -> stringResource(R.string.push_check_lost)
        }
    }
    if (text != null) Text(text)
    val restricted = ctx.getSystemService(ActivityManager::class.java).isBackgroundRestricted
    if (restricted || failed == null && (state == PushProbe.State.SLOW || state == PushProbe.State.LOST)) {
        val hint = listOfNotNull(
            stringResource(if (restricted) R.string.push_battery_restricted else R.string.push_battery_hint),
            if (xiaomi(Build.MANUFACTURER)) stringResource(R.string.push_battery_xiaomi) else null,
        )
        Text(hint.joinToString("\n"), style = MaterialTheme.typography.bodySmall)
        OutlinedButton(onClick = { openBatterySettings(ctx) }) { Text(stringResource(R.string.push_battery)) }
    }
}

private fun seconds(ms: Long) = String.format(Locale.getDefault(), "%.1f", ms / 1000.0)

/** Xiaomi, Redmi и POCO: у них свои запреты на работу в фоне, кроме обычных настроек Android. */
fun xiaomi(maker: String) = maker.lowercase(Locale.ROOT) in setOf("xiaomi", "redmi", "poco")

@Composable
private fun KindSwitch(text: String, on: Boolean, hint: String? = null, onChange: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        Column(Modifier.weight(1f)) {
            Text(text)
            if (hint != null) Text(hint, style = MaterialTheme.typography.bodySmall)
        }
        Switch(checked = on, onCheckedChange = onChange)
    }
}
