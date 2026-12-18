package ua.alertsvitlo.app

import android.app.Application
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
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
 * Push от бота (FCM, только data). Каждое сообщение бота в чат приходит с видом kind:
 * alert / clear — канал «Тривоги» (громко), остальное — канал «Інше». Фильтр «Тільки тривоги»
 * оставляет только тревоги и отбои. Нажатие открывает текст сообщения в приложении.
 * В фоне приложение ничего не опрашивает — только принимает push.
 */
object Push {
    const val CH_ALERTS = "alerts"
    const val CH_OTHER = "other"
    const val EXTRA_TEXT = "push_text"
    const val EXTRA_KIND = "push_kind"
    private val ALERT_KINDS = setOf("alert", "clear")
    val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    /** В сборке есть настройки Firebase (секрет GOOGLE_SERVICES_JSON в CI). */
    val built: Boolean get() = BuildConfig.FCM_APP_ID.isNotBlank()

    fun init(context: Context) {
        val nm = context.getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(
            NotificationChannel(CH_ALERTS, context.getString(R.string.ch_alerts), NotificationManager.IMPORTANCE_HIGH)
        )
        nm.createNotificationChannel(
            NotificationChannel(CH_OTHER, context.getString(R.string.ch_other), NotificationManager.IMPORTANCE_DEFAULT)
        )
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
        val n = android.app.Notification.Builder(context, if (kind in ALERT_KINDS) CH_ALERTS else CH_OTHER)
            .setSmallIcon(R.drawable.ic_notify)
            .setContentTitle(title)
            .setContentText(body)
            .setStyle(android.app.Notification.BigTextStyle().bigText(body))
            .setContentIntent(open)
            .setAutoCancel(true)
            .build()
        context.getSystemService(NotificationManager::class.java).notify(id, n)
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
