package ua.alertsvitlo.app

import android.content.Context
import org.json.JSONObject

/** Своё для QuickAccess.kt: ярлыки «Тревог» и что показывает плитка — тревоги в областях чата. */
object TileSource {
    val icon = R.drawable.ic_notify
    const val screen = "alerts"

    fun screens(ctx: Context) = listOf(
        QuickScreen("alerts", "🚨", ctx.getString(R.string.tab_alerts)),
        QuickScreen("power", "💡", ctx.getString(R.string.tab_power)),
        QuickScreen("map", "🗺", ctx.getString(R.string.tab_map)),
    )

    /** Метка подключения (не сам токен); null — телефон не подключён. */
    fun account(ctx: Context): String? = Prefs(ctx).run { if (linked) "$url ${token.hashCode()}" else null }

    suspend fun load(ctx: Context): TileInfo = tileOf(ctx, Session.api(ctx).alerts())
}

/** «Тривог немає» или области с тревогой: «🔴 Чернігівська, 🟡 Сумська». Источник не ответил — ошибка, а не «нет тревог». */
fun tileOf(ctx: Context, d: JSONObject): TileInfo {
    if (d.has("error") && !d.isNull("error")) throw ApiError.Server(503)
    val list = tileOblasts(d)
    return if (list.isEmpty()) TileInfo(ctx.getString(R.string.tile_no_alerts), false) else TileInfo(list.joinToString(", "), true)
}

fun tileOblasts(d: JSONObject): List<String> {
    val a = d.optJSONArray("items") ?: return emptyList()
    return (0 until a.length()).map { a.getJSONObject(it) }.groupBy { it.optString("oblast_name") }
        .map { (name, list) -> (if (list.any { it.optString("level") == "whole" }) "🔴 " else "🟡 ") + name }
}
