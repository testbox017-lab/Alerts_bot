package ua.alertsvitlo.app

import android.app.NotificationManager
import android.content.Context
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.launch

/**
 * Подключение телефона к боту — одно на экраны, виджет и push. Если бот ответил, что токен
 * больше не действует (где бы это ни случилось), сразу показываем экран подключения с причиной
 * и больше запросов не шлём.
 */
object Session {
    const val LOST_TOKEN = "token"             // токен отозван (/app revoke или новый QR с тем же именем)
    const val LOST_OFFLINE = "logout_offline"  // вышли без связи: на боте телефон ещё числится

    /** Растёт при каждом подключении, отключении и смене причины: экран перечитывает Prefs. */
    val changes = MutableStateFlow(0)

    private fun changed() { changes.value++ }

    fun api(context: Context): Api {
        val app = context.applicationContext
        val prefs = Prefs(app)
        val token = prefs.token
        return Api(prefs.url, token, Offline(Offline.dir(app.filesDir), token)) { rejected(app, token) }
    }

    @Synchronized
    fun link(context: Context, url: String, token: String) {
        Offline.wipe(context.filesDir)
        Prefs(context).link(url, token)
        Push.forgetSeen(context)
        AppLock.unlock()        // подключили только что: владелец у экрана, отпечаток спросим в следующий раз
        changed()
        Widget.changed(context.applicationContext)
    }

    /** Бот не принял токен. Ответ на старый токен после нового подключения не считается. */
    @Synchronized
    private fun rejected(context: Context, token: String) {
        val prefs = Prefs(context)
        if (prefs.token != token || token.isBlank()) return
        prefs.unlink(LOST_TOKEN)
        Offline.wipe(context.filesDir)
        Widget.wipe(context)
        QuickAccess.wipe(context)
        changed()
    }

    /**
     * «Вийти з акаунта»: сначала стираем подключение на телефоне, потом бот отзывает токен, потом
     * удаляется токен Firebase (иначе onNewToken успел бы отправить боту новый). Push, пришедший
     * после выхода, не показывается (Push.show проверяет prefs.linked).
     */
    @Synchronized
    fun logout(context: Context) {
        val app = context.applicationContext
        val prefs = Prefs(app)
        val old = Api(prefs.url, prefs.token)
        prefs.unlink("")
        Offline.wipe(app.filesDir)
        Push.forgetSeen(app)
        app.getSystemService(NotificationManager::class.java).cancelAll()
        Widget.wipe(app)
        Widgets.wipe(app)
        QuickAccess.wipe(app)
        changed()
        Push.scope.launch {
            val told = try {
                old.logout()
                true
            } catch (_: ApiError.BadToken) {
                true
            } catch (_: ApiError.NotFound) {       // бот старой версии: хотя бы push не слать
                runCatching { old.setFcm(null) }
                false
            } catch (_: Exception) {
                false
            }
            Push.dropToken(app)
            if (!told && !prefs.linked) {
                prefs.lost = LOST_OFFLINE
                changed()
            }
        }
    }
}
