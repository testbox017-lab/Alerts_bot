package ua.alertsvitlo.app

import kotlinx.coroutines.suspendCancellableCoroutine
import okhttp3.Call
import okhttp3.Callback
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import org.json.JSONException
import org.json.JSONObject
import java.io.IOException
import java.util.concurrent.TimeUnit
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException

/** Ошибки API: нет связи (Tailscale выключен), токен отозван, прочее. */
sealed class ApiError(msg: String) : Exception(msg) {
    class Network(msg: String) : ApiError(msg)
    class BadToken : ApiError("bad_token")
    class BadUrl : ApiError("bad_url")                     // адрес введён с ошибкой
    class NotFound : ApiError("HTTP 404")                  // бот старой версии не знает этот путь
    class Server(val code: Int) : ApiError("HTTP $code")
    class ReadOnly : ApiError("read_only")                 // телефону не дали /app full
    class Rejected(val error: String) : ApiError(error)    // бот не принял значение (400)
    class FunnelOff : ApiError("funnel_off")               // на боте не задан API_FUNNEL_URL
    class Busy : ApiError("too_many")                      // 429: ограничение частоты
}

/** Ответ целиком: тело читаем ещё в потоке OkHttp, отмена корутины обрывает и чтение. */
class Reply(val code: Int, val body: ByteArray)

/** Запрос без блокировки потока: отмена корутины (ушли с экрана, тайм-аут) сразу обрывает его. */
suspend fun Call.await(): Reply = suspendCancellableCoroutine { cont ->
    cont.invokeOnCancellation { cancel() }
    enqueue(object : Callback {
        override fun onFailure(call: Call, e: IOException) {
            if (cont.isActive) cont.resumeWithException(e)
        }

        override fun onResponse(call: Call, response: Response) {
            val r = runCatching { response.use { Reply(it.code, it.body.bytes()) } }
            if (!cont.isActive) return
            r.fold({ cont.resume(it) }, { cont.resumeWithException(it) })
        }
    })
}

/**
 * Клиент HTTP API бота (bot/api.py). Менять можно только настройки (POST /settings, уровень full).
 * onRejected — бот сам ответил, что токен больше не действует (/app revoke): см. Session.
 */
class Api(
    private val base: String,
    private val token: String,
    private val offline: Offline? = null,       // куда складывать последние ответы для показа без связи
    private val fromPhone: Boolean = false,     // отвечать только из них, без сети
    private val onRejected: () -> Unit = {},
) {
    /** Для saved(): время самого старого из прочитанных ответов. */
    var savedAt = Long.MAX_VALUE
        private set

    /** Тот же бот, но ответы — последние сохранённые на телефоне (нет такого — NotSaved). */
    fun saved() = Api(base, token, offline, fromPhone = true)

    private suspend fun bytes(path: String, body: JSONObject? = null, timeout: Long = 20): ByteArray {
        if (fromPhone) {
            val r = if (body == null && offline != null) offline.get(path) else throw NotSaved()
            savedAt = minOf(savedAt, r.at)
            return r.body
        }
        val url = (base + path).toHttpUrlOrNull() ?: throw ApiError.BadUrl()
        val req = Request.Builder().url(url).header("Authorization", "Bearer $token")
        // POST сам не повторяется: OkHttp иначе шлёт его ещё раз по другому адресу сервера
        val http = if (body == null) client else postClient
        if (body != null) req.post(body.toString().toRequestBody("application/json".toMediaType()))
        val call = http.newCall(req.build())
        call.timeout().timeout(timeout, TimeUnit.SECONDS)
        val r = try {
            call.await()
        } catch (e: IOException) {
            throw ApiError.Network(e.message ?: e.javaClass.simpleName)
        }
        if (r.code in 200..299) return r.body
        val error = runCatching { JSONObject(String(r.body)).optString("error") }.getOrDefault("")
        throw when {
            // только ответ самого бота: чужая страница (Wi-Fi с входом, прокси) телефон не отключает
            r.code == 401 && error in TOKEN_ERRORS || error == "chat_not_set_up" -> {
                onRejected()
                ApiError.BadToken()
            }
            r.code == 404 -> ApiError.NotFound()
            r.code == 403 -> if (error == "funnel_off") ApiError.FunnelOff() else ApiError.ReadOnly()
            r.code == 429 -> ApiError.Busy()
            r.code == 400 -> ApiError.Rejected(error.ifBlank { "bad_request" })
            else -> ApiError.Server(r.code)
        }
    }

    private suspend fun json(path: String, body: JSONObject? = null, timeout: Long = 20): JSONObject {
        val data = bytes(path, body, timeout)
        val o = try {
            JSONObject(String(data))
        } catch (_: JSONException) {
            throw ApiError.Network("JSON")      // ответил не бот
        }
        if (body == null) keep(path, data)
        return o
    }

    /** Картинка; чужую страницу вместо неё на телефоне не храним. */
    private suspend fun image(path: String): ByteArray {
        val data = bytes(path, timeout = 60)
        if (data.size > 8 && (data[0] == 0x89.toByte() || data[0] == 'G'.code.toByte())) keep(path, data)
        return data
    }

    private suspend fun keep(path: String, data: ByteArray) {
        if (!fromPhone) offline?.put(path, data)
    }

    suspend fun me() = json("/api/v1/me")

    /** Обмен токена из QR на постоянный (QR после этого не действует). Ответ мог потеряться
     *  по дороге — повторяем один раз: бот на повтор отдаёт тот же токен. */
    suspend fun link(): String {
        val r = try {
            json("/api/v1/link", JSONObject())
        } catch (_: ApiError.Network) {
            json("/api/v1/link", JSONObject())
        }
        return r.optString("token").ifBlank { throw ApiError.Network("JSON") }
    }

    /** Выход из аккаунта: бот отзывает токен этого телефона. */
    suspend fun logout() = json("/api/v1/logout", JSONObject())
    suspend fun summary() = json("/api/v1/summary")
    suspend fun alerts() = json("/api/v1/alerts")
    suspend fun power(day: String = "all") = json("/api/v1/power?day=$day")
    suspend fun stats(days: Int) = json("/api/v1/stats?days=$days")
    suspend fun settings() = json("/api/v1/settings")
    suspend fun options() = json("/api/v1/options")
    suspend fun queues(src: String) =
        json("/api/v1/queues?src=" + java.net.URLEncoder.encode(src, "UTF-8"), timeout = 60)
    /** Районы и громады области — для выбора в настройках. */
    suspend fun raions(oblast: String) =
        json("/api/v1/raions?oblast=" + java.net.URLEncoder.encode(oblast, "UTF-8"), timeout = 60)

    /** Ручная правка графика на день: список отрезков (пустой — отключений не будет), null — убрать правку. */
    suspend fun saveSvet(day: java.time.LocalDate, cuts: List<Cut>?): JSONObject {
        val iv = cuts?.let { list -> org.json.JSONArray(list.map { org.json.JSONArray(listOf(hhmm(it.from), hhmm(it.to))) }) }
        val r = json("/api/v1/svet", JSONObject().put("day", day.toString()).put("intervals", iv ?: JSONObject.NULL))
        offline?.clear()        // прежний график на телефоне уже неверен
        return r
    }

    suspend fun setFcm(token: String?) = json("/api/v1/fcm", JSONObject().put("token", token ?: JSONObject.NULL))
    suspend fun saveSettings(changes: JSONObject): JSONObject {
        val r = json("/api/v1/settings", changes)
        offline?.clear()        // области и очереди теперь другие: прежние ответы не показываем
        return r
    }

    /** Пробный push с меткой id только на этот телефон. -> код ответа, 0 — нет связи. */
    suspend fun pushTest(id: String, delaySec: Int): Int = try {
        json("/api/v1/push/test", JSONObject().put("id", id).put("delay", delaySec))
        200
    } catch (e: ApiError) {
        when (e) {
            is ApiError.NotFound -> 404
            is ApiError.Busy -> 429
            is ApiError.Server -> e.code
            is ApiError.Network -> 0
            else -> 500
        }
    }
    suspend fun messages(after: Long = 0, limit: Int = 300) = json("/api/v1/messages?after=$after&limit=$limit")
    suspend fun map(): ByteArray = image("/api/v1/map.png")
    suspend fun map24(type: String? = null): ByteArray =
        image("/api/v1/map24.png" + if (type != null) "?type=$type" else "")
    suspend fun mapGif(): ByteArray = image("/api/v1/map.gif")

    /** Типы тревог за последние сутки: (id, название). */
    suspend fun map24Types(): List<Pair<String, String>> {
        val a = json("/api/v1/map24/types").optJSONArray("types") ?: return emptyList()
        return (0 until a.length()).map { a.getJSONObject(it) }.map { it.optString("id") to it.optString("name") }
    }

    companion object {
        private val TOKEN_ERRORS = setOf("bad_token", "link_required", "unauthorized")

        val client: OkHttpClient = OkHttpClient.Builder()
            .connectTimeout(10, TimeUnit.SECONDS)
            .readTimeout(60, TimeUnit.SECONDS)      // общий предел у каждого запроса свой (timeout)
            .build()
        private val postClient = client.newBuilder().retryOnConnectionFailure(false).build()
    }
}
