package ua.alertsvitlo.app

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.OkHttpClient
import okhttp3.Request
import org.json.JSONObject
import java.io.IOException
import java.util.concurrent.TimeUnit

/** Ошибки API: нет связи (Tailscale выключен), токен отозван, прочее. */
sealed class ApiError(msg: String) : Exception(msg) {
    class Network(msg: String) : ApiError(msg)
    class BadToken : ApiError("bad_token")
    class Server(val code: Int) : ApiError("HTTP $code")
}

/** Клиент HTTP API бота (bot/api.py). Все запросы — только чтение. */
class Api(private val base: String, private val token: String) {

    private fun request(path: String): Request = Request.Builder()
        .url(base + path)
        .header("Authorization", "Bearer $token")
        .build()

    private suspend fun bytes(path: String): ByteArray = withContext(Dispatchers.IO) {
        try {
            client.newCall(request(path)).execute().use { r ->
                when {
                    r.code == 401 || r.code == 404 -> throw ApiError.BadToken()
                    !r.isSuccessful -> throw ApiError.Server(r.code)
                    else -> r.body.bytes()
                }
            }
        } catch (e: IOException) {
            throw ApiError.Network(e.message ?: e.javaClass.simpleName)
        }
    }

    private suspend fun json(path: String): JSONObject = JSONObject(String(bytes(path)))

    suspend fun me() = json("/api/v1/me")
    suspend fun summary() = json("/api/v1/summary")
    suspend fun alerts() = json("/api/v1/alerts")
    suspend fun power(day: String = "all") = json("/api/v1/power?day=$day")
    suspend fun stats(days: Int) = json("/api/v1/stats?days=$days")
    suspend fun settings() = json("/api/v1/settings")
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
