package ua.alertsvitlo.app

import android.content.Context

/** Адрес бота и токен устройства. Хранятся только в приложении (MODE_PRIVATE, без бэкапа). */
class Prefs(context: Context) {
    private val sp = context.getSharedPreferences("link", Context.MODE_PRIVATE)

    var url: String
        get() = sp.getString("url", "") ?: ""
        set(v) = sp.edit().putString("url", v).apply()

    var token: String
        get() = sp.getString("token", "") ?: ""
        set(v) = sp.edit().putString("token", v).apply()

    /** Подтверждать изменения настроек отпечатком / PIN (по умолчанию да). */
    var confirmBio: Boolean
        get() = sp.getBoolean("bio", true)
        set(v) = sp.edit().putBoolean("bio", v).apply()

    /** Показывать push только о тревогах и отбоях. */
    var onlyAlerts: Boolean
        get() = sp.getBoolean("only_alerts", false)
        set(v) = sp.edit().putBoolean("only_alerts", v).apply()

    val linked: Boolean get() = url.isNotBlank() && token.isNotBlank()

    /** Отключить телефон: адрес и токен забываем, настройку подтверждения оставляем. */
    fun clear() = sp.edit().remove("url").remove("token").apply()
}

/**
 * Ссылка из QR-кода бота: alertsvitlo://link?t=<токен>&u=<адрес в tailnet>&f=<адрес Funnel>.
 * Основное приложение берёт u, сборка Funnel — f (публичный HTTPS-адрес).
 */
data class LinkInfo(val token: String, val url: String?)

fun parseLink(raw: String): LinkInfo? {
    // из буфера может прийти и весь текст сообщения бота — берём из него саму ссылку
    val found = Regex("""alertsvitlo://link\?\S+""").find(raw)?.value ?: raw.trim()
    val uri = android.net.Uri.parse(found)
    if (uri.scheme != "alertsvitlo" || uri.host != "link") return null
    val token = uri.getQueryParameter("t")?.takeIf { it.isNotBlank() } ?: return null
    val url = uri.getQueryParameter(if (BuildConfig.FUNNEL) "f" else "u")
    return LinkInfo(token, url?.takeIf { it.isNotBlank() }?.let(::normUrl))
}

/**
 * «100.64.0.1:8081» → «http://100.64.0.1:8081», без «/» в конце.
 * В сборке Funnel по умолчанию https:// (http там запрещён).
 */
fun normUrl(s: String): String {
    val t = s.trim().trimEnd('/')
    if (t.startsWith("http://") || t.startsWith("https://")) return t
    return (if (BuildConfig.FUNNEL) "https://" else "http://") + t
}
