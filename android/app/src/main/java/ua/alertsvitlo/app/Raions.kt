package ua.alertsvitlo.app

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.Checkbox
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import org.json.JSONArray
import org.json.JSONObject

// Районы и громады области (как ⚙️ → 📍 в боте): весь район или отдельные громады.

/** Выбранное место; hromada "" — весь район, raion "" — громада без района. */
data class Place(val raion: String, val hromada: String = "") {
    /** «Ніжинський район», «Бахмацька громада» — как показывает бот. */
    val title: String get() = hromada.ifEmpty { raion }.replace(" територіальна громада", " громада")
}

data class Raion(val name: String, val hromadas: List<Pair<String, String>>)    // название → короткое

fun raionsOf(d: JSONObject): List<Raion> {
    val a = d.optJSONArray("raions") ?: JSONArray()
    return (0 until a.length()).map { a.getJSONObject(it) }.map { r ->
        val hs = r.optJSONArray("hromadas") ?: JSONArray()
        Raion(r.optString("name"), (0 until hs.length()).map { hs.getJSONObject(it) }.map { it.optString("name") to it.optString("title") })
    }
}

fun placesOf(a: JSONArray?): List<Place> =
    if (a == null) emptyList() else (0 until a.length()).map { a.getJSONArray(it) }.map { Place(it.getString(0), it.getString(1)) }

/** Отметить или снять место. Весь район заменяет свои громады. */
fun toggle(sel: List<Place>, p: Place): List<Place> = when {
    p in sel -> sel - p
    p.hromada.isEmpty() -> sel.filter { it.raion != p.raion } + p
    else -> sel + p
}

/** Экран выбора: районы карточками, громады — внутри. Изменения сразу попадают в черновик настроек. */
@Composable
fun RaionPicker(api: Api, oblast: String, title: String, selected: List<Place>, onChange: (List<Place>) -> Unit, onClose: () -> Unit) {
    BackHandler(onBack = onClose)
    Loader(api, "raions/$oblast", live = false, line = false, load = { it.raions(oblast) }) { d ->
        val list = remember(d) { raionsOf(d) }
        val known = remember(list) { list.flatMap { r -> r.hromadas.map { Place(r.name, it.first) } + Place(r.name) }.toSet() }
        var open by rememberSaveable { mutableStateOf<String?>(null) }
        Column(
            Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            Text("📍 $title", style = MaterialTheme.typography.titleMedium)
            Text(stringResource(R.string.raion_text), style = MaterialTheme.typography.bodySmall)
            Text(stringResource(R.string.raion_now, selected.joinToString(", ") { it.title }.ifEmpty { stringResource(R.string.raion_all) }))
            if (selected.isNotEmpty()) OutlinedButton(onClick = { onChange(emptyList()) }) { Text(stringResource(R.string.raion_clear)) }
            // выбрано раньше, а в справочнике название уже другое: видно и можно снять
            selected.filter { it !in known }.forEach { p -> Check(p.title, true) { onChange(selected - p) } }
            list.forEach { r ->
                val whole = Place(r.name) in selected
                val some = selected.count { it.raion == r.name && it.hromada.isNotEmpty() }
                Card(Modifier.fillMaxWidth()) {
                    Column(Modifier.padding(horizontal = 12.dp, vertical = 4.dp)) {
                        if (r.name.isEmpty()) Text(stringResource(R.string.raion_loose), Modifier.padding(vertical = 8.dp))
                        else Check(r.name, whole) { onChange(toggle(selected, Place(r.name))) }
                        val shown = r.name.isEmpty() || open == r.name
                        if (r.hromadas.isNotEmpty() && r.name.isNotEmpty()) TextButton(onClick = { open = if (shown) null else r.name }) {
                            Text((if (shown) "▴ " else "▾ ") + stringResource(R.string.raion_hromadas, r.hromadas.size) + if (some > 0) " · ✅ $some" else "")
                        }
                        if (shown) r.hromadas.forEach { (name, short) ->
                            val p = Place(r.name, name)
                            Check(short, whole || p in selected, enabled = !whole) { onChange(toggle(selected, p)) }
                        }
                    }
                }
            }
            Button(modifier = Modifier.fillMaxWidth(), onClick = onClose) { Text(stringResource(R.string.done)) }
        }
    }
}

@Composable
private fun Check(text: String, on: Boolean, enabled: Boolean = true, onClick: () -> Unit) {
    Row(Modifier.fillMaxWidth().clickable(enabled = enabled, onClick = onClick), verticalAlignment = Alignment.CenterVertically) {
        Checkbox(checked = on, enabled = enabled, onCheckedChange = { onClick() })
        Text(text)
    }
}
