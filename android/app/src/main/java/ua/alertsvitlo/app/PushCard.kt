package ua.alertsvitlo.app

import android.Manifest
import android.app.NotificationManager
import android.content.Context
import android.content.Intent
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
import androidx.lifecycle.compose.LifecycleResumeEffect
import kotlinx.coroutines.launch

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

/**
 * Выбор действует на телефоне сразу и без связи; бот узнаёт о нём через [sync].
 *
 * [unavailable] — почему push здесь невозможны вовсе (тогда только этот текст); [trouble] — почему включённые
 * push могут не приходить; [wanted] и [off] — сохранённый выбор; [sync] сообщает боту о выборе и возвращает
 * новую причину сбоя или null.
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
