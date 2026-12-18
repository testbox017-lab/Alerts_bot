package ua.alertsvitlo.app

import android.app.Application
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import androidx.core.app.NotificationCompat
import com.google.firebase.FirebaseApp
import com.google.firebase.FirebaseOptions
import com.google.firebase.messaging.FirebaseMessaging
import com.google.firebase.messaging.FirebaseMessagingService
import com.google.firebase.messaging.RemoteMessage
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException

/** Приложение: Firebase и каналы уведомлений готовим до любого экрана и до прихода push. */
class App : Application() {
    override fun onCreate() {
        super.onCreate()
        Push.init(this)
    }
}

/**
 * Push от бота (FCM, только data). Каждое сообщение бота в чат приходит с видом kind —
 * у каждого вида свой канал (звук и важность настраиваются в Android по видам).
 * key — ключ тревоги: відбій с тем же key заменяет уведомление о тревоге.
 * silent=1 — тихие часы чата: без звука. Фильтр «Тільки тривоги» оставляет тревоги и відбої.
 * Нажатие открывает экран по виду. В фоне приложение ничего не опрашивает — только принимает push.
 */
object Push {
    const val CH_ALERTS = "alerts"        // id старого канала тревог оставлен: его настройки сохраняются
    private const val CH_OLD_OTHER = "other"
    /** вид → (канал, название, важность); неизвестный вид — как тревога */
    private val CHANNELS = listOf(
        Triple("alert", CH_ALERTS, R.string.ch_alerts) to NotificationManager.IMPORTANCE_HIGH,
        Triple("clear", "clear", R.string.ch_clear) to NotificationManager.IMPORTANCE_HIGH,
        Triple("power", "power", R.string.ch_power) to NotificationManager.IMPORTANCE_HIGH,
        Triple("schedule", "schedule", R.string.ch_schedule) to NotificationManager.IMPORTANCE_DEFAULT,
        Triple("report", "report", R.string.ch_report) to NotificationManager.IMPORTANCE_LOW,
        Triple("action", "action", R.string.ch_action) to NotificationManager.IMPORTANCE_DEFAULT,
    )
    private fun channelOf(kind: String): String =
        CHANNELS.firstOrNull { it.first.first == kind }?.first?.second ?: CH_ALERTS
    const val EXTRA_TEXT = "push_text"
    const val EXTRA_KIND = "push_kind"
    private val ALERT_KINDS = setOf("alert", "clear")
    val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    /** В сборке есть настройки Firebase (секрет GOOGLE_SERVICES_JSON в CI). */
    val built: Boolean get() = BuildConfig.FCM_APP_ID.isNotBlank()

    fun init(context: Context) {
        val nm = context.getSystemService(NotificationManager::class.java)
        CHANNELS.forEach { (c, importance) ->
            nm.createNotificationChannel(NotificationChannel(c.second, context.getString(c.third), importance))
        }
        nm.deleteNotificationChannel(CH_OLD_OTHER)   // до v1.0.5 всё, кроме тревог, шло в один канал
        if (!built || FirebaseApp.getApps(context).isNotEmpty()) return
        FirebaseApp.initializeApp(
            context,
            FirebaseOptions.Builder()
                .setApplicationId(BuildConfig.FCM_APP_ID)
                .setApiKey(BuildConfig.FCM_API_KEY)
                .setProjectId(BuildConfig.FCM_PROJECT_ID)
                .setGcmSenderId(BuildConfig.FCM_SENDER_ID)
                .build(),
        )
    }

    private suspend fun fcmToken(): String = suspendCancellableCoroutine { cont ->
        FirebaseMessaging.getInstance().token.addOnCompleteListener { t ->
            if (t.isSuccessful && t.result != null) cont.resume(t.result)
            else cont.resumeWithException(t.exception ?: IllegalStateException("no FCM token"))
        }
    }

    /** Сообщить боту токен этого телефона. -> включён ли push на сервере. */
    suspend fun register(api: Api): Boolean {
        if (!built) return false
        return api.setFcm(fcmToken()).optBoolean("push")
    }

    /** При отключении телефона: бот перестаёт слать push, токен Firebase удаляется. */
    suspend fun unregister(api: Api) {
        runCatching { api.setFcm(null) }
        if (built) runCatching { FirebaseMessaging.getInstance().deleteToken() }
    }

    fun show(context: Context, data: Map<String, String>) {
        val kind = data["kind"] ?: "alert"          // без вида — считаем тревогой
        val prefs = Prefs(context)
        if (!prefs.linked) return
        Widget.afterPush(context, kind)   // виджет — и для уведомлений, скрытых фильтром
        if (prefs.onlyAlerts && kind !in ALERT_KINDS) return
        if (context.checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS) !=
            PackageManager.PERMISSION_GRANTED
        ) return
        val title = data["title"].orEmpty().ifBlank { context.getString(R.string.app_name) }
        val body = data["body"].orEmpty()
        val id = data["id"]?.toIntOrNull() ?: (System.currentTimeMillis() / 1000).toInt()
        val open = PendingIntent.getActivity(
            context, id,
            Intent(context, MainActivity::class.java)
                .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP)
                .putExtra(EXTRA_TEXT, listOf(title, body).filter { it.isNotBlank() }.joinToString("\n"))
                .putExtra(EXTRA_KIND, kind),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val key = data["key"].orEmpty()
        val n = NotificationCompat.Builder(context, channelOf(kind))
            .setSmallIcon(R.drawable.ic_notify)
            .setContentTitle(title)
            .setContentText(body)
            .setStyle(NotificationCompat.BigTextStyle().bigText(body))
            .setContentIntent(open)
            .setAutoCancel(true)
            .setSilent(data["silent"] == "1")
            .setWhen(System.currentTimeMillis())
            .setShowWhen(true)
            .build()
        val nm = context.getSystemService(NotificationManager::class.java)
        // тревога и її відбій — одно место в шторке (тег = ключ тревоги): відбій заменяет тревогу
        if (key.isNotBlank()) nm.notify(key, 0, n) else nm.notify(id, n)
    }
}

class PushService : FirebaseMessagingService() {
    override fun onMessageReceived(message: RemoteMessage) {
        Push.show(this, message.data)
    }

    override fun onNewToken(token: String) {
        val prefs = Prefs(this)
        if (!prefs.linked) return
        Push.scope.launch { runCatching { Api(prefs.url, prefs.token).setFcm(token) } }
    }
}
