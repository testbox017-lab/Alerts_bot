package ua.alertsvitlo.app

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject
import java.io.IOException
import java.util.concurrent.TimeUnit

/** Ошибки API: нет связи (Tailscale выключен), токен отозван, прочее. */
sealed class ApiError(msg: String) : Exception(msg) {
    class Network(msg: String) : ApiError(msg)
    class BadToken : ApiError("bad_token")
    class Server(val code: Int) : ApiError("HTTP $code")
    class ReadOnly : ApiError("read_only")                 // телефону не дали /app full
    class Rejected(val error: String) : ApiError(error)    // бот не принял значение (400)
    class FunnelOff : ApiError("funnel_off")               // на боте не задан API_FUNNEL_URL
    class Busy : ApiError("too_many")                      // 429: ограничение частоты
}

/** Клиент HTTP API бота (bot/api.py). Менять можно только настройки (POST /settings, уровень full). */
class Api(private val base: String, private val token: String) {

    private fun request(path: String): Request = Request.Builder()
        .url(base + path)
        .header("Authorization", "Bearer $token")
        .build()

    private suspend fun bytes(path: String, body: JSONObject? = null): ByteArray = withContext(Dispatchers.IO) {
        val req = if (body == null) request(path) else request(path).newBuilder()
            .post(body.toString().toRequestBody("application/json".toMediaType())).build()
        try {
            client.newCall(req).execute().use { r ->
                when {
                    r.code == 401 || r.code == 404 -> throw ApiError.BadToken()
                    r.code == 403 -> throw if (runCatching { JSONObject(r.body.string()).optString("error") }
                            .getOrNull() == "funnel_off") ApiError.FunnelOff() else ApiError.ReadOnly()
                    r.code == 429 -> throw ApiError.Busy()
                    r.code == 400 -> throw ApiError.Rejected(
                        runCatching { JSONObject(r.body.string()).optString("error") }.getOrDefault("bad_request"))
                    !r.isSuccessful -> throw ApiError.Server(r.code)
                    else -> r.body.bytes()
                }
            }
        } catch (e: IOException) {
            throw ApiError.Network(e.message ?: e.javaClass.simpleName)
        }
    }

    private suspend fun json(path: String, body: JSONObject? = null): JSONObject =
        JSONObject(String(bytes(path, body)))

    suspend fun me() = json("/api/v1/me")
    /** Обмен токена из QR на постоянный (QR после этого не действует). */
    suspend fun link(): String = json("/api/v1/link", JSONObject()).getString("token")
    suspend fun summary() = json("/api/v1/summary")
    suspend fun alerts() = json("/api/v1/alerts")
    suspend fun power(day: String = "all") = json("/api/v1/power?day=$day")
    suspend fun stats(days: Int) = json("/api/v1/stats?days=$days")
    suspend fun settings() = json("/api/v1/settings")
    suspend fun options() = json("/api/v1/options")
    suspend fun queues(src: String) = json("/api/v1/queues?src=" + java.net.URLEncoder.encode(src, "UTF-8"))
    suspend fun setFcm(token: String?) = json("/api/v1/fcm", JSONObject().put("token", token ?: JSONObject.NULL))
    suspend fun saveSettings(changes: JSONObject) = json("/api/v1/settings", changes)
    suspend fun messages(after: Long = 0, limit: Int = 300) = json("/api/v1/messages?after=$after&limit=$limit")
    suspend fun map(): ByteArray = bytes("/api/v1/map.png")
    suspend fun map24(): ByteArray = bytes("/api/v1/map24.png")

    companion object {
        val client: OkHttpClient = OkHttpClient.Builder()
            .connectTimeout(10, TimeUnit.SECONDS)
            .readTimeout(30, TimeUnit.SECONDS)
            .build()
    }
}
