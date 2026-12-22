package ua.alertsvitlo.app

import android.content.Context
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import java.net.URLDecoder

/** Адрес бота и токен устройства. Хранятся только в приложении (MODE_PRIVATE, без бэкапа). */
class Prefs(context: Context) {
    private val sp = context.getSharedPreferences("link", Context.MODE_PRIVATE)

    var url: String
        get() = sp.getString("url", "") ?: ""
        set(v) = sp.edit().putString("url", v).apply()

    var token: String
        get() = sp.getString("token", "") ?: ""
        set(v) = sp.edit().putString("token", v).apply()

    /** Имя телефона в боте (/app list) — для подсказки «/app revoke <имя>». */
    var device: String
        get() = sp.getString("device", "") ?: ""
        set(v) = sp.edit().putString("device", v).apply()

    /** Подтверждать изменения настроек отпечатком / PIN (по умолчанию да). */
    var confirmBio: Boolean
        get() = sp.getBoolean("bio", true)
        set(v) = sp.edit().putBoolean("bio", v).apply()

    /** Получать push. Выключено — бот на этот телефон их не шлёт. */
    var pushOn: Boolean
        get() = sp.getBoolean("push_on", true)
        set(v) = sp.edit().putBoolean("push_on", v).apply()

    /** Виды сообщений, уведомления о которых не показывать. До v1.0.13 был один
     *  переключатель «только тревоги и отбои» — его выбор сохраняется. */
    var kindsOff: Set<String>
        get() = sp.getStringSet("kinds_off", null)?.toSet()
            ?: if (sp.getBoolean("only_alerts", false)) setOf("power", "schedule", "report", "action") else emptySet()
        set(v) = sp.edit().putStringSet("kinds_off", v).apply()

    /** Тревоги — отдельным громким звуком, как будильник: слышно и в «Не беспокоить». */
    var loud: Boolean
        get() = sp.getBoolean("loud", false)
        set(v) = sp.edit().putBoolean("loud", v).apply()

    /** Почему открыт экран подключения: Session.LOST_* или пусто. */
    var lost: String
        get() = sp.getString("lost", "") ?: ""
        set(v) = sp.edit().putString("lost", v).apply()

    val linked: Boolean get() = url.isNotBlank() && token.isNotBlank()

    fun link(url: String, token: String) =
        sp.edit().putString("url", url).putString("token", token).remove("device").remove("lost").apply()

    /** Отключить телефон: токен забываем; адрес (подставится при подключении) и настройки остаются. */
    fun unlink(why: String) = sp.edit().remove("token").putString("lost", why).apply()
}

/**
 * Ссылка из QR-кода бота: alertsvitlo://link?t=<токен>&u=<адрес в tailnet>&f=<адрес Funnel>.
 * Основное приложение берёт u, сборка Funnel — f (публичный HTTPS-адрес).
 */
data class LinkInfo(val token: String, val url: String?)

fun parseLink(raw: String, funnel: Boolean = BuildConfig.FUNNEL): LinkInfo? {
    // из буфера может прийти и весь текст сообщения бота — берём из него саму ссылку
    val query = Regex("""alertsvitlo://link/?\?(\S+)""").find(raw)?.groupValues?.get(1) ?: return null
    val q = query.split("&").associate { p ->
        p.substringBefore("=") to
            runCatching { URLDecoder.decode(p.substringAfter("=", ""), "UTF-8") }.getOrDefault("")
    }
    val token = q["t"]?.takeIf { it.isNotBlank() } ?: return null
    return LinkInfo(token, q[if (funnel) "f" else "u"]?.takeIf { it.isNotBlank() }?.let { normUrl(it, funnel) })
}

/**
 * «100.64.0.1:8081» → «http://100.64.0.1:8081», без «/» в конце.
 * В сборке Funnel по умолчанию https:// (http там запрещён).
 */
fun normUrl(s: String, funnel: Boolean = BuildConfig.FUNNEL): String {
    val t = s.trim().trimEnd('/')
    if (t.startsWith("http://") || t.startsWith("https://")) return t
    return (if (funnel) "https://" else "http://") + t
}

/** Адрес, вписанный руками: порт больше 65535 или пробел в имени иначе закрывали бы приложение. */
fun goodUrl(url: String): Boolean = url.toHttpUrlOrNull() != null
