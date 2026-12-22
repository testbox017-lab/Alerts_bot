@file:OptIn(ExperimentalLayoutApi::class)

package ua.alertsvitlo.app

import android.content.Context
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.FilterChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateMapOf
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
import org.json.JSONArray
import org.json.JSONObject

/** Настройки чата, которые можно менять из приложения (как кнопками в боте). */
data class Draft(
    val oblasts: List<String>,
    val power: List<Pair<String, List<String>>>,   // порядок важен: первая область — главная
    val remind: Int,
    val remindUp: Int,
    val summary: String?,
    val quiet: String?,
    val mute: Set<String>,
    val raions: Map<String, List<Place>> = emptyMap(),     // область → районы и громады; нет — вся область
    val typed: List<String> = emptyList(),      // ручной фильтр /raion текст: здесь его можно только убрать
)

fun JSONArray?.strings(): List<String> = if (this == null) emptyList() else (0 until length()).map { getString(it) }

fun draftOf(st: JSONObject): Draft {
    val pw = st.optJSONObject("power") ?: JSONObject()
    val rn = st.optJSONObject("raions") ?: JSONObject()
    return Draft(
        oblasts = st.optJSONArray("oblasts").strings(),
        power = pw.keys().asSequence().map { it to pw.optJSONArray(it).strings() }.toList(),
        remind = st.optInt("remind"),
        remindUp = st.optInt("remind_up"),
        summary = st.str("summary"),
        quiet = st.str("quiet"),
        mute = st.optJSONArray("mute").strings().toSet(),
        raions = rn.keys().asSequence().associateWith { placesOf(rn.optJSONArray(it)) },
        typed = st.optJSONArray("raion_typed").strings(),
    )
}

/** Только изменённые поля — в формате POST /api/v1/settings. */
fun changes(old: Draft, new: Draft): JSONObject {
    val body = JSONObject()
    if (old.oblasts != new.oblasts) body.put("oblasts", JSONArray(new.oblasts))
    if (old.power != new.power) {
        body.put("power", JSONObject().apply { new.power.forEach { (src, qs) -> put(src, JSONArray(qs)) } })
    }
    if (old.remind != new.remind) body.put("remind", new.remind)
    if (old.remindUp != new.remindUp) body.put("remind_up", new.remindUp)
    if (old.summary != new.summary) body.put("summary", new.summary ?: JSONObject.NULL)
    if (old.quiet != new.quiet) body.put("quiet", new.quiet ?: JSONObject.NULL)
    if (old.mute != new.mute) body.put("mute", JSONArray(new.mute.sorted()))
    val raions = JSONObject()
    new.oblasts.forEach { o ->
        val was = old.raions[o].orEmpty()
        val now = new.raions[o].orEmpty()
        if (was.toSet() != now.toSet()) raions.put(o, JSONArray(now.map { JSONArray(listOf(it.raion, it.hromada)) }))
    }
    if (raions.length() > 0) body.put("raions", raions)
    if (old.typed != new.typed) body.put("raion_typed", JSONArray(new.typed))
    return body
}

/** Изменение разрешено: защита выключена (или её нет на телефоне) либо пройдена. */
suspend fun allowed(ctx: Context, prefs: Prefs, what: String): Boolean =
    !prefs.confirmBio || !Auth.available(ctx) || Auth.confirm(ctx, ctx.getString(R.string.bio_title), what)

@Composable
fun Section(title: String, content: @Composable () -> Unit) {
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Text(title, style = MaterialTheme.typography.titleSmall)
        content()
    }
}

@Composable
fun <T> Choices(options: List<T>, selected: T, label: (T) -> String, onPick: (T) -> Unit) {
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        options.forEach { o -> FilterChip(selected = o == selected, onClick = { onPick(o) }, label = { Text(label(o)) }) }
    }
}

@Composable
fun EditSettings(api: Api, prefs: Prefs, onDone: (String?) -> Unit) {
    // live = false: перечитать настройки посреди правки значило бы стереть черновик
    Loader(api, "edit", live = false, load = { it.options() to it.settings() }) { (opt, st) ->
        Editor(api, prefs, opt, st, onDone)
    }
}

@Composable
private fun Editor(api: Api, prefs: Prefs, opt: JSONObject, st: JSONObject, onDone: (String?) -> Unit) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val start = remember(st) { draftOf(st) }
    var d by remember(st) { mutableStateOf(start) }
    var error by remember { mutableStateOf<String?>(null) }
    var confirm by remember { mutableStateOf<JSONObject?>(null) }
    var busy by remember { mutableStateOf(false) }
    val queues = remember { mutableStateMapOf<String, List<String>>() }
    var raionsFor by remember { mutableStateOf<String?>(null) }     // открыт выбор районов этой области
    val scroll = rememberScrollState()

    val max = opt.optJSONObject("max") ?: JSONObject()
    val maxO = max.optInt("oblasts", 5)
    val maxP = max.optInt("power", 5)
    val maxQ = max.optInt("queues", 5)
    val oblasts = opt.optJSONArray("oblasts").let { a -> (0 until (a?.length() ?: 0)).map { a!!.getJSONObject(it) } }
    val sources = opt.optJSONArray("power").let { a -> (0 until (a?.length() ?: 0)).map { a!!.getJSONObject(it) } }
    val types = opt.optJSONArray("types").let { a -> (0 until (a?.length() ?: 0)).map { a!!.getJSONObject(it) } }
    val remindOpts = opt.optJSONArray("remind").let { a -> (0 until (a?.length() ?: 0)).map { a!!.getInt(it) } }
    val srcName = { src: String ->
        sources.firstOrNull { it.optString("src") == src }?.let { "${it.optString("oblast")} — ${it.optString("name")}" } ?: src
    }
    val off = stringResource(R.string.off)
    val minutes = { n: Int -> if (n == 0) off else ctx.getString(R.string.minutes, n) }
    fun withCurrent(list: List<String?>, cur: String?) = if (cur in list) list else list + cur

    raionsFor?.let { ob ->
        val name = oblasts.firstOrNull { it.optString("id") == ob }?.optString("name") ?: ob
        RaionPicker(api, ob, name, d.raions[ob].orEmpty(), onChange = { d = d.copy(raions = d.raions + (ob to it)) }) { raionsFor = null }
        return
    }
    Column(
        Modifier.fillMaxSize().verticalScroll(scroll).padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        Section(stringResource(R.string.sec_oblasts, maxO)) {
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                oblasts.forEach { o ->
                    val id = o.optString("id")
                    FilterChip(
                        selected = id in d.oblasts,
                        onClick = {
                            d = when {
                                id in d.oblasts -> d.copy(oblasts = d.oblasts - id)
                                d.oblasts.size < maxO -> d.copy(oblasts = d.oblasts + id)
                                else -> d
                            }
                        },
                        label = { Text(o.optString("name")) },
                    )
                }
            }
            // бот старой версии районы из приложения не принимает
            if (!opt.optBoolean("raions")) Text(stringResource(R.string.raion_hint), style = MaterialTheme.typography.bodySmall)
            else {
                d.oblasts.forEach { ob ->
                    val name = oblasts.firstOrNull { it.optString("id") == ob }?.optString("name") ?: ob
                    val sel = d.raions[ob].orEmpty().joinToString(", ") { it.title }.ifEmpty { stringResource(R.string.raion_all) }
                    OutlinedButton(modifier = Modifier.fillMaxWidth(), onClick = { raionsFor = ob }) { Text("📍 $name: $sel") }
                }
                if (d.typed.isNotEmpty()) Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(stringResource(R.string.raion_typed, d.typed.joinToString(", ")), Modifier.weight(1f), style = MaterialTheme.typography.bodySmall)
                    TextButton(onClick = { d = d.copy(typed = emptyList()) }) { Text(stringResource(R.string.remove)) }
                }
            }
        }

        Section(stringResource(R.string.sec_power, maxP, maxQ)) {
            d.power.forEach { (src, qs) ->
                LaunchedEffect(src) {
                    if (src !in queues) {
                        queues[src] = try {
                            api.queues(src).optJSONArray("queues").strings()
                        } catch (e: CancellationException) {
                            throw e
                        } catch (_: Exception) {
                            emptyList()
                        }
                    }
                }
                Card(Modifier.fillMaxWidth()) {
                    Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(srcName(src), Modifier.weight(1f))
                            TextButton(onClick = { d = d.copy(power = d.power.filter { it.first != src }) }) {
                                Text(stringResource(R.string.remove))
                            }
                        }
                        val list = queues[src]
                        if (list == null) {
                            CircularProgressIndicator()
                        } else {
                            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                (list.ifEmpty { qs }).forEach { q ->
                                    FilterChip(
                                        selected = q in qs,
                                        onClick = {
                                            val nq = when {
                                                q in qs -> qs - q
                                                qs.size < maxQ -> qs + q
                                                else -> qs
                                            }
                                            d = d.copy(power = d.power.map { if (it.first == src) src to nq else it })
                                        },
                                        label = { Text(q) },
                                    )
                                }
                            }
                        }
                    }
                }
            }
            if (d.power.size < maxP) {
                var open by remember { mutableStateOf(false) }
                Box {
                    OutlinedButton(onClick = { open = true }) { Text(stringResource(R.string.add_power)) }
                    DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
                        sources.map { it.optString("src") }.filter { s -> d.power.none { it.first == s } }.forEach { s ->
                            DropdownMenuItem(text = { Text(srcName(s)) }, onClick = {
                                d = d.copy(power = d.power + (s to emptyList()))
                                open = false
                            })
                        }
                    }
                }
            }
        }

        Section(stringResource(R.string.sec_remind)) {
            Choices((remindOpts + d.remind).distinct(), d.remind, minutes) { d = d.copy(remind = it) }
        }
        Section(stringResource(R.string.sec_remind_up)) {
            Choices((remindOpts + d.remindUp).distinct(), d.remindUp, minutes) { d = d.copy(remindUp = it) }
        }
        Section(stringResource(R.string.sec_summary)) {
            val opts = withCurrent(listOf<String?>(null) + opt.optJSONArray("summary").strings(), d.summary)
            Choices(opts, d.summary, { it ?: off }) { d = d.copy(summary = it) }
        }
        Section(stringResource(R.string.sec_quiet)) {
            val opts = withCurrent(listOf<String?>(null) + opt.optJSONArray("quiet").strings(), d.quiet)
            Choices(opts, d.quiet, { it?.replace("-", "–") ?: off }) { d = d.copy(quiet = it) }
        }
        Section(stringResource(R.string.sec_types)) {
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                types.forEach { t ->
                    val id = t.optString("id")
                    FilterChip(
                        selected = id !in d.mute,
                        onClick = { d = d.copy(mute = if (id in d.mute) d.mute - id else d.mute + id) },
                        label = { Text(t.optString("name")) },
                    )
                }
            }
        }

        error?.let { Text(it, color = MaterialTheme.colorScheme.error) }
        if (busy) CircularProgressIndicator()
        Button(enabled = !busy, modifier = Modifier.fillMaxWidth(), onClick = {
            val empty = d.power.firstOrNull { it.second.isEmpty() }
            val body = changes(start, d)
            error = when {
                empty != null -> ctx.getString(R.string.pick_queue_for, srcName(empty.first))
                body.length() == 0 -> ctx.getString(R.string.no_changes)
                else -> null
            }
            if (error == null) confirm = body
        }) { Text(stringResource(R.string.save)) }
        TextButton(onClick = { onDone(null) }) { Text(stringResource(R.string.cancel)) }
    }

    confirm?.let { body ->
        val names = mapOf(
            "oblasts" to R.string.sec_oblasts, "power" to R.string.sec_power, "remind" to R.string.sec_remind,
            "remind_up" to R.string.sec_remind_up, "summary" to R.string.sec_summary,
            "quiet" to R.string.sec_quiet, "mute" to R.string.sec_types,
            "raions" to R.string.sec_raions, "raion_typed" to R.string.sec_raions,
        )
        val what = body.keys().asSequence().mapNotNull { names[it] }.distinct()
            .joinToString(", ") { ctx.getString(it, maxO, maxQ).substringBefore(" (").drop(2).trim() }
        AlertDialog(
            onDismissRequest = { confirm = null },
            title = { Text(stringResource(R.string.confirm_title)) },
            text = { Text(stringResource(R.string.confirm_text, what)) },
            confirmButton = {
                TextButton(onClick = {
                    confirm = null
                    busy = true
                    scope.launch {
                        try {
                            if (!allowed(ctx, prefs, what)) {
                                error = ctx.getString(R.string.bio_failed)
                                return@launch
                            }
                            api.saveSettings(body)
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
            dismissButton = { TextButton(onClick = { confirm = null }) { Text(stringResource(R.string.cancel)) } },
        )
    }
}
