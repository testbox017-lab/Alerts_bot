package ua.alertsvitlo.app

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.File
import java.io.IOException
import java.security.MessageDigest

/*
 * Последние удачные ответы бота на телефоне: экран сразу показывает их при открытии и остаётся с ними, когда
 * связи нет, — и после закрытия приложения. Файл одинаков во всех приложениях ботов (отличается только строка
 * package): меняете здесь — перенесите в остальные. Своё у каждого приложения — что сохранять (Api) и где
 * показывать время данных (Loader).
 */

/** Ответа на этот запрос на телефоне ещё нет. */
class NotSaved : IOException("not saved")

/** Сохранённый ответ: [at] — когда его прислал бот. */
class SavedReply(val body: ByteArray, val at: Long)

/**
 * [dir] — личная папка приложения (в бэкап Android не попадает). [account] — токен телефона: имена файлов зависят
 * от него, поэтому после нового подключения чужие данные не всплывут, даже если стереть их не удалось.
 */
class Offline(private val dir: File, private val account: String) {
    private val born = epoch

    private fun file(path: String): File {
        val h = MessageDigest.getInstance("SHA-256").digest("$account\n$path".toByteArray())
        return File(dir, h.joinToString("") { "%02x".format(it) })
    }

    suspend fun put(path: String, body: ByteArray) = withContext(Dispatchers.IO) {
        synchronized(LOCK) {
            // ответ пришёл уже после выхода из аккаунта — на телефоне он не остаётся
            if (born == epoch) runCatching {
                dir.mkdirs()
                val tmp = File(dir, "tmp")      // через переименование: оборвётся запись — старый ответ цел
                tmp.writeBytes(body)
                tmp.renameTo(file(path))
                trim()
            }
        }
        Unit
    }

    /** Последний ответ на этот запрос; нет или старше [MAX_AGE] — [NotSaved]. */
    suspend fun get(path: String): SavedReply = withContext(Dispatchers.IO) {
        synchronized(LOCK) {
            val f = file(path)
            val at = f.lastModified()
            if (at == 0L || System.currentTimeMillis() - at > MAX_AGE) throw NotSaved()
            SavedReply(f.readBytes(), at)
        }
    }

    /** Забыть всё: настройки поменяли, и прежние ответы уже неверны. */
    suspend fun clear() = withContext(Dispatchers.IO) {
        synchronized(LOCK) { dir.listFiles()?.forEach { it.delete() } }
        Unit
    }

    private fun trim() {
        val files = dir.listFiles()?.sortedByDescending { it.lastModified() } ?: return
        var bytes = 0L
        files.forEachIndexed { i, f ->
            bytes += f.length()
            if (i >= MAX_FILES || bytes > MAX_BYTES) f.delete()
        }
    }

    companion object {
        const val MAX_AGE = 7 * 24 * 3600_000L
        const val MAX_FILES = 60
        const val MAX_BYTES = 20_000_000L
        private val LOCK = Any()

        @Volatile
        private var epoch = 0

        fun dir(filesDir: File) = File(filesDir, "offline")

        /** Выход из аккаунта или новое подключение: стереть всё сохранённое. */
        fun wipe(filesDir: File) {
            synchronized(LOCK) {
                epoch++
                dir(filesDir).deleteRecursively()
            }
        }
    }
}
