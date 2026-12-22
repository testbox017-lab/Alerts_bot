package ua.alertsvitlo.app

import android.app.PendingIntent
import android.app.StatusBarManager
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.ShortcutInfo
import android.content.pm.ShortcutManager
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.drawable.Icon
import android.os.Build
import android.service.quicksettings.Tile
import android.service.quicksettings.TileService
import android.widget.Toast
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeout
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import java.time.format.DateTimeFormatter

/*
 * Быстрый доступ: ярлыки на значке приложения (долгое нажатие) и плитка в шторке.
 * Файл одинаковый в приложениях всех ботов («Монитор», «Тревоги», «Погода»): меняете здесь — перенесите
 * в остальные. Своё у каждого — TileSource.kt (что показывает плитка, какие экраны в ярлыках) и строки quick_*.
 *
 * В фоне ничего не опрашивается: плитка спрашивает бота, только пока открыта шторка с плитками.
 */

/** Экран для ярлыка: id понимает MainActivity (QuickAccess.screen), icon — эмодзи. */
data class QuickScreen(val id: String, val icon: String, val title: String)

/** Что показать на плитке; alarm — плитка подсвечена. */
data class TileInfo(val text: String, val alarm: Boolean)

/** Время данных плитки: сегодня — «14:05», раньше — «21.12 14:05». */
fun tileTime(at: Long, now: Long, zone: ZoneId = ZoneId.systemDefault()): String {
    val t = Instant.ofEpochMilli(at).atZone(zone)
    val today: LocalDate = Instant.ofEpochMilli(now).atZone(zone).toLocalDate()
    return t.format(DateTimeFormatter.ofPattern(if (t.toLocalDate() == today) "HH:mm" else "dd.MM HH:mm"))
}

object QuickAccess {
    private const val EXTRA_SCREEN = "quick_screen"

    /** Какой экран просили ярлыком или плиткой; null — обычный запуск. */
    fun screen(intent: Intent?): String? = intent?.getStringExtra(EXTRA_SCREEN)

    fun intent(ctx: Context, screen: String): Intent = Intent(ctx, MainActivity::class.java)
        .setAction("quick.$screen")     // у ярлыка действие обязательно, а у PendingIntent оно различает экраны
        .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP)
        .putExtra(EXTRA_SCREEN, screen)

    /** Ярлыки на значке приложения. Ставим при открытии приложения: тогда они на его языке. */
    fun publish(ctx: Context) {
        val list = TileSource.screens(ctx).mapIndexed { i, s ->
            ShortcutInfo.Builder(ctx, s.id)
                .setShortLabel(s.title)
                .setIcon(Icon.createWithAdaptiveBitmap(emoji(s.icon)))
                .setIntent(intent(ctx, s.id))
                .setRank(i)
                .build()
        }
        // лаунчер без ярлыков или их предел — приложение работает и без них
        runCatching { ctx.getSystemService(ShortcutManager::class.java)?.dynamicShortcuts = list }
    }

    /** Адаптивный значок: эмодзи на светлом фоне (108 dp, видна середина 72 dp). */
    private fun emoji(text: String): Bitmap {
        val size = 324
        val b = Bitmap.createBitmap(size, size, Bitmap.Config.ARGB_8888)
        val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply { textSize = size * 0.36f; textAlign = Paint.Align.CENTER }
        Canvas(b).apply {
            drawColor(Color.rgb(232, 236, 244))
            drawText(text, size / 2f, size / 2f - (paint.ascent() + paint.descent()) / 2, paint)
        }
        return b
    }

    private fun saved(ctx: Context) = ctx.getSharedPreferences("tile", Context.MODE_PRIVATE)

    /** Телефон отключили от бота: последние данные плитки стереть. */
    fun wipe(ctx: Context) = saved(ctx).edit().clear().apply()

    /** Последние данные плитки этого подключения и их время. */
    fun last(ctx: Context, account: String): Pair<TileInfo, Long>? {
        val sp = saved(ctx)
        val text = sp.getString("text", null) ?: return null
        if (sp.getString("account", null) != account) return null
        return TileInfo(text, sp.getBoolean("alarm", false)) to sp.getLong("at", 0)
    }

    fun keep(ctx: Context, account: String, info: TileInfo, at: Long) = saved(ctx).edit()
        .putString("account", account).putString("text", info.text).putBoolean("alarm", info.alarm).putLong("at", at).apply()

    /** Предложить добавить плитку: Android сам спросит разрешение (Android 13 и новее). */
    fun offerTile(ctx: Context) {
        if (Build.VERSION.SDK_INT < 33) return
        val bar = ctx.getSystemService(StatusBarManager::class.java) ?: return
        val name = ctx.getString(R.string.quick_tile)
        runCatching {
            bar.requestAddTileService(
                ComponentName(ctx, InfoTile::class.java), name, Icon.createWithResource(ctx, TileSource.icon), ctx.mainExecutor,
            ) { res ->
                val text = when (res) {
                    StatusBarManager.TILE_ADD_REQUEST_RESULT_TILE_ADDED -> R.string.quick_added
                    StatusBarManager.TILE_ADD_REQUEST_RESULT_TILE_ALREADY_ADDED -> R.string.quick_already
                    StatusBarManager.TILE_ADD_REQUEST_RESULT_TILE_NOT_ADDED -> return@requestAddTileService
                    else -> R.string.quick_manual
                }
                Toast.makeText(ctx, text, Toast.LENGTH_LONG).show()
            }
        }.onFailure { Toast.makeText(ctx, R.string.quick_manual, Toast.LENGTH_LONG).show() }
    }
}

/** Плитка в шторке. Нажатие открывает экран приложения. */
class InfoTile : TileService() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private var job: Job? = null

    /** Шторка с плитками открыта: сразу последние данные с их временем, потом — свежие. */
    override fun onStartListening() {
        job?.cancel()
        job = scope.launch {
            val ctx = applicationContext
            val account = withContext(Dispatchers.IO) { TileSource.account(ctx) }
            if (account == null) {
                QuickAccess.wipe(ctx)
                return@launch draw(TileInfo(getString(R.string.quick_tile), false), getString(R.string.quick_not_linked))
            }
            val old = QuickAccess.last(ctx, account)
            old?.let { (info, at) -> draw(info, getString(R.string.quick_loading, tileTime(at, System.currentTimeMillis()))) }
                ?: draw(TileInfo(getString(R.string.quick_tile), false), "…")
            val info = try {
                withContext(Dispatchers.IO) { withTimeout(LOAD_MS) { TileSource.load(ctx) } }
            } catch (e: kotlinx.coroutines.TimeoutCancellationException) {
                null
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                null
            }
            val now = System.currentTimeMillis()
            // пока грузилось, телефон могли отключить или подключить заново
            val same = withContext(Dispatchers.IO) { TileSource.account(ctx) } == account
            when {
                !same -> draw(TileInfo(getString(R.string.quick_tile), false), getString(R.string.quick_not_linked))
                info != null -> {
                    QuickAccess.keep(ctx, account, info, now)
                    draw(info, getString(R.string.quick_at, tileTime(now, now)))
                }
                old != null -> draw(old.first, getString(R.string.quick_stale, tileTime(old.second, now)))
                else -> draw(TileInfo(getString(R.string.quick_tile), false), getString(R.string.quick_offline))
            }
        }
    }

    override fun onStopListening() {
        job?.cancel()
    }

    override fun onDestroy() {
        scope.cancel()
        super.onDestroy()
    }

    @Suppress("DEPRECATION", "StartActivityAndCollapseDeprecated")
    override fun onClick() {
        val intent = QuickAccess.intent(this, TileSource.screen)
        if (Build.VERSION.SDK_INT >= 34) {
            startActivityAndCollapse(PendingIntent.getActivity(this, 0, intent, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT))
        } else startActivityAndCollapse(intent)
    }

    private fun draw(info: TileInfo, note: String) {
        val tile = qsTile ?: return
        tile.label = info.text
        tile.subtitle = note
        tile.contentDescription = "${getString(R.string.quick_tile)}. ${info.text}. $note"
        tile.state = if (info.alarm) Tile.STATE_ACTIVE else Tile.STATE_INACTIVE
        tile.updateTile()
    }

    private companion object {
        const val LOAD_MS = 20_000L
    }
}

/** «⚡ Быстрый доступ» в «Ещё»: добавить плитку и подсказка про ярлыки. */
@Composable
fun QuickAccessCard() {
    val ctx = LocalContext.current
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        if (Build.VERSION.SDK_INT >= 33) OutlinedButton(modifier = Modifier.fillMaxWidth(), onClick = { QuickAccess.offerTile(ctx) }) {
            Text(stringResource(R.string.quick_add))
        }
        Text(stringResource(R.string.quick_hint), style = MaterialTheme.typography.bodySmall)
    }
}
