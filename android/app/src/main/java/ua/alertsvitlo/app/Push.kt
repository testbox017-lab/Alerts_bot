package ua.alertsvitlo.app

import android.app.Application
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.media.AudioAttributes
import android.net.Uri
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
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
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
 * Уведомления одного вида собраны в шторке под одной строкой (NoteGroup).
 * silent=1 — тихие часы чата: без звука. Виды, выключенные в «Ще», не показываются (кроме test=1).
 * «Громкая тревога» (выключена, пока её не включат в «Ще») — свой канал со звуком будильника.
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

    /**
     * Канал громкой тревоги: своя сирена с видом «будильник» — звучит на громкости будильника, даже если
     * звук уведомлений выключен, и проходит «Не беспокоить», когда там разрешены будильники (так по
     * умолчанию). Создаётся, только когда её включили: до этого в настройках Android канала нет.
     */
    const val CH_LOUD = "alerts_loud"

    fun loudChannel(context: Context) {
        val ch = NotificationChannel(CH_LOUD, context.getString(R.string.ch_loud), NotificationManager.IMPORTANCE_HIGH)
        ch.description = context.getString(R.string.loud_hint)
        // по имени, а не по номеру ресурса: номер в следующей версии приложения может смениться
        ch.setSound(
            Uri.parse("android.resource://${context.packageName}/raw/alert_siren"),
            AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ALARM)
                .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION).build(),
        )
        ch.enableVibration(true)
        ch.vibrationPattern = longArrayOf(0, 700, 300, 700, 300, 700)
        context.getSystemService(NotificationManager::class.java).createNotificationChannel(ch)
    }

    /** Громко — только начало тревоги; отбой, свет и всё в тихие часы — как обычно. */
    fun isLoud(kind: String, silent: Boolean, on: Boolean): Boolean = on && !silent && channelOf(kind) == CH_ALERTS

    /** «Послушать»: пример громкой тревоги без сервера — проверить её в режиме «Не беспокоить». */
    fun loudSample(context: Context) {
        val n = NotificationCompat.Builder(context, CH_LOUD)
            .setSmallIcon(R.drawable.ic_notify)
            .setContentTitle(context.getString(R.string.loud_sample))
            .setCategory(NotificationCompat.CATEGORY_ALARM)
            .setAutoCancel(true)
            .setTimeoutAfter(30_000)
            .build()
        context.getSystemService(NotificationManager::class.java).notify("loud_sample", 0, n)
    }

    const val EXTRA_TEXT = "push_text"
    const val EXTRA_KIND = "push_kind"
    private const val SEEN_MAX = 300

    /** Виды сообщений и их названия — для переключателей в «Ще». */
    val kinds: List<Pair<String, Int>> = CHANNELS.map { it.first.first to it.first.third }

    /** Значок вида в списке переключателей (в названии канала Android его нет). */
    fun icon(kind: String): String = when (kind) {
        "clear" -> "✅"
        "power" -> "💡"
        "schedule" -> "📊"
        "report" -> "📋"
        "action" -> "🧰"
        else -> "🚨"
    }

    /** Растёт с каждым push: открытый экран по нему перечитывает данные. */
    val arrived = MutableStateFlow(0)
    val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    /** В сборке есть настройки Firebase (секрет GOOGLE_SERVICES_JSON в CI). */
    val built: Boolean get() = BuildConfig.FCM_APP_ID.isNotBlank()

    fun init(context: Context) {
        val nm = context.getSystemService(NotificationManager::class.java)
        CHANNELS.forEach { (c, importance) ->
            nm.createNotificationChannel(NotificationChannel(c.second, context.getString(c.third), importance))
        }
        if (Prefs(context).loud) loudChannel(context)     // название — на нынешнем языке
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

    private val tokenLock = Mutex()

    /** Сообщить боту токен этого телефона или, если push выключены в «Ще», что слать не нужно. */
    suspend fun sync(context: Context) = tokenLock.withLock {
        val prefs = Prefs(context)
        if (built && prefs.linked) Session.api(context).setFcm(if (prefs.pushOn) fcmToken() else null)
    }

    /** После выхода: токен Firebase удаляется — даже если бот о выходе не узнал, следующий push
     *  Google отклонит, и бот забудет токен. Уже подключились заново — токен нужен, не трогаем. */
    suspend fun dropToken(context: Context) = tokenLock.withLock {
        if (!built || Prefs(context).linked) return@withLock
        suspendCancellableCoroutine { cont ->
            FirebaseMessaging.getInstance().deleteToken().addOnCompleteListener { cont.resume(Unit) }
        }
    }

    // ----- порядок уведомлений об одной тревоге -----
    private fun seen(context: Context) = context.getSharedPreferences("push_seen", Context.MODE_PRIVATE)

    fun forgetSeen(context: Context) = seen(context).edit().clear().apply()

    /** Тревога, дошедшая позже своего відбою, не должна заменить его в шторке. Номера сообщений
     *  бота только растут: показываем, если номер не меньше последнего показанного с этим ключом. */
    @Synchronized
    private fun inOrder(context: Context, key: String, id: Long): Boolean {
        val sp = seen(context)
        if (id < sp.getLong(key, 0)) return false
        val e = sp.edit().putLong(key, id)
        if (sp.all.size > SEEN_MAX) {
            sp.all.entries.sortedBy { it.value as? Long ?: 0 }.take(SEEN_MAX / 2)
                .forEach { if (it.key != key) e.remove(it.key) }
        }
        e.apply()
        return true
    }

    /** Свой счётчик для уведомлений без номера: время до секунды у двух сразу совпадает. */
    private fun nextId(context: Context): Int = synchronized(this) {
        val sp = context.getSharedPreferences("push", Context.MODE_PRIVATE)
        val n = (sp.getInt("next", 0) + 1) % 1_000_000
        sp.edit().putInt("next", n).apply()
        -1 - n
    }

    fun show(context: Context, data: Map<String, String>) {
        val kind = data["kind"] ?: "alert"          // без вида — считаем тревогой
        val prefs = Prefs(context)
        if (!prefs.linked) return
        arrived.value++
        Widget.afterPush(context, kind)   // виджет — и для уведомлений, скрытых фильтром
        val key = data["key"].orEmpty()
        val num = data["id"]?.toLongOrNull()
        if (key.isNotBlank() && num != null && !inOrder(context, key, num)) return
        if (!prefs.pushOn || (kind in prefs.kindsOff && data["test"] != "1")) {
            // відбої выключены, а тревога в шторке уже закончилась — просто убираем её
            if (key.isNotBlank()) NoteGroup.cancel(context, key, 0)
            return
        }
        if (context.checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS) !=
            PackageManager.PERMISSION_GRANTED
        ) return
        val title = data["title"].orEmpty().ifBlank { context.getString(R.string.app_name) }
        val body = data["body"].orEmpty()
        val id = num?.toInt() ?: nextId(context)
        val open = PendingIntent.getActivity(
            context, id,
            Intent(context, MainActivity::class.java)
                .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP)
                .putExtra(EXTRA_TEXT, listOf(title, body).filter { it.isNotBlank() }.joinToString("\n"))
                .putExtra(EXTRA_KIND, kind),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val group = CHANNELS.firstOrNull { it.first.first == kind } ?: CHANNELS.first()
        val loud = isLoud(kind, data["silent"] == "1", prefs.loud)
        val n = NotificationCompat.Builder(context, if (loud) CH_LOUD else channelOf(kind))
            .setCategory(if (loud) NotificationCompat.CATEGORY_ALARM else null)
            .setSmallIcon(R.drawable.ic_notify)
            .setContentTitle(title)
            .setContentText(body)
            .setStyle(NotificationCompat.BigTextStyle().bigText(body))
            .setContentIntent(open)
            .setAutoCancel(true)
            .setGroup(group.first.first)
            .setGroupAlertBehavior(NotificationCompat.GROUP_ALERT_CHILDREN)
            .setSilent(data["silent"] == "1")
            .setWhen(data["ts"]?.toLongOrNull()?.times(1000) ?: System.currentTimeMillis())
            .setShowWhen(true)
            .build()
        val all = PendingIntent.getActivity(
            context, 0,
            Intent(context, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP),
            PendingIntent.FLAG_IMMUTABLE,
        )
        val groupTitle = "${icon(kind)} ${context.getString(group.first.third)}"
        // тревога и її відбій — одно место в шторке (тег = ключ тревоги): відбій заменяет тревогу
        if (key.isNotBlank()) NoteGroup.show(context, key, 0, n, R.drawable.ic_notify, groupTitle, all)
        else NoteGroup.show(context, null, id, n, R.drawable.ic_notify, groupTitle, all)
    }
}

class PushService : FirebaseMessagingService() {
    override fun onMessageReceived(message: RemoteMessage) {
        PushProbe.arrived(this, message.data["probe"])
        Push.show(this, message.data)
    }

    override fun onNewToken(token: String) {
        val app = applicationContext
        if (!Prefs(app).linked) return
        Push.scope.launch {
            // нет связи — повторим; не вышло и так — токен уйдёт боту при открытии приложения
            for (wait in listOf(0L, 5_000L, 20_000L)) {
                delay(wait)
                if (runCatching { Push.sync(app) }.isSuccess) break
            }
        }
    }
}
