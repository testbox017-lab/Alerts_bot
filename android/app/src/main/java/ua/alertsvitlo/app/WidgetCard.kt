package ua.alertsvitlo.app

import android.app.Activity
import android.appwidget.AppWidgetManager
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.res.Configuration
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.dynamicDarkColorScheme
import androidx.compose.material3.dynamicLightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.LifecycleResumeEffect

/*
 * «🧩 Виджеты»: раздел в «Ещё» и настройка каждого виджета. Файл одинаков во всех приложениях ботов (отличается
 * только строка package): меняете здесь — перенесите в остальные. Своё у каждого приложения — WidgetSource.kt
 * (какой виджет и что в нём выбирают) и слова widgets_* в strings.xml.
 */

/** Виджеты на главном экране и настройка каждого: строка, которую понимает только WidgetSource; пусто — обычный вид. */
object Widgets {
    private fun component(ctx: Context) = ComponentName(ctx, WidgetSource.provider)
    private fun prefs(ctx: Context) = ctx.getSharedPreferences("widget_setup", Context.MODE_PRIVATE)

    fun ids(ctx: Context): IntArray = AppWidgetManager.getInstance(ctx).getAppWidgetIds(component(ctx))

    fun setup(ctx: Context, id: Int): String = prefs(ctx).getString("$id", null).orEmpty()

    fun save(ctx: Context, id: Int, setup: String) = prefs(ctx).edit().putString("$id", setup).apply()

    /** Виджет убрали с экрана. */
    fun forget(ctx: Context, id: Int) = prefs(ctx).edit().remove("$id").apply()

    /** Вышли из аккаунта: в настройках остались бы данные бота. */
    fun wipe(ctx: Context) = prefs(ctx).edit().clear().apply()

    /** Окно Android «добавить виджет на главный экран»; у некоторых оболочек его нет. */
    fun pin(ctx: Context) {
        val manager = AppWidgetManager.getInstance(ctx)
        if (manager.isRequestPinAppWidgetSupported) manager.requestPinAppWidget(component(ctx), null, null)
    }

    fun settings(ctx: Context, id: Int): Intent =
        Intent(ctx, WidgetActivity::class.java).putExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, id)
}

/** Раздел в «Ещё»: виджеты, которые уже стоят (нажатие открывает настройку), и кнопка «добавить». */
@Composable
fun WidgetsCard() {
    val ctx = LocalContext.current
    var list by remember { mutableStateOf(emptyList<Pair<Int, String>>()) }
    LifecycleResumeEffect(Unit) {
        list = Widgets.ids(ctx).map { it to WidgetSource.title(ctx, Widgets.setup(ctx, it)) }
        onPauseOrDispose { }
    }
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Text(stringResource(R.string.widgets_title))
        list.forEach { (id, title) ->
            OutlinedButton(modifier = Modifier.fillMaxWidth(), onClick = { ctx.startActivity(Widgets.settings(ctx, id)) }) {
                Text("⚙️ $title")
            }
        }
        OutlinedButton(modifier = Modifier.fillMaxWidth(), onClick = { Widgets.pin(ctx) }) {
            Text(stringResource(R.string.widgets_add))
        }
        Text(stringResource(R.string.widgets_hint), style = MaterialTheme.typography.bodySmall)
    }
}

/** Настройка одного виджета: долгое нажатие на нём или раздел «Виджеты» в «Ещё». */
class WidgetActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        val id = intent.getIntExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, AppWidgetManager.INVALID_APPWIDGET_ID)
        val result = Intent().putExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, id)
        setResult(Activity.RESULT_CANCELED, result)
        // чужой или уже удалённый виджет настраивать нечего
        if (AppWidgetManager.getInstance(this).getAppWidgetInfo(id)?.provider?.packageName != packageName) return finish()
        val linked = WidgetSource.linked(this)
        setContent {
            val scheme = if (isSystemInDarkTheme()) dynamicDarkColorScheme(this) else dynamicLightColorScheme(this)
            MaterialTheme(colorScheme = scheme) {
                Surface(Modifier.fillMaxSize()) {
                    Column(Modifier.safeDrawingPadding().padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                        Text(stringResource(R.string.widgets_setup), style = MaterialTheme.typography.headlineSmall)
                        if (!linked) Text(stringResource(R.string.widgets_connect))
                        else Box(Modifier.weight(1f).fillMaxWidth()) {
                            WidgetSource.Settings(Widgets.setup(this@WidgetActivity, id)) { setup ->
                                Widgets.save(this@WidgetActivity, id, setup)
                                WidgetSource.changed(applicationContext)
                                setResult(Activity.RESULT_OK, result)
                                finish()
                            }
                        }
                    }
                }
            }
        }
    }

    // поворот и смену темы экран переживает без перезапуска, цвет системных панелей выставляем заново
    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        enableEdgeToEdge()
    }
}
