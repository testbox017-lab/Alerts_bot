package ua.alertsvitlo.app

import android.app.Notification
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import androidx.core.app.NotificationCompat

/*
 * Группы уведомлений: сообщения одного вида собраны в шторке под одной строкой. Файл одинаков во всех
 * приложениях ботов (отличается только строка package): меняете здесь — перенесите в остальные.
 */
object NoteGroup {
    private const val TAG = "group:"
    private const val LINES = 5

    /** Строка уведомления в сводке, если одного заголовка мало (класть в extras). */
    const val LINE = "group_line"

    private fun nm(ctx: Context) = ctx.getSystemService(NotificationManager::class.java)

    /** Что сейчас в шторке, кроме сводок и самого уведомления [tag]/[id]: Android узнаёт о его замене не сразу. */
    private fun others(ctx: Context, tag: String?, id: Int): List<Notification> = nm(ctx).activeNotifications
        .filter { it.notification.flags and Notification.FLAG_GROUP_SUMMARY == 0 && !(it.tag == tag && it.id == id) }
        .map { it.notification }

    /**
     * Показать [note] (у него уже заданы setGroup и канал) и, если это не единственное сообщение группы, сводку
     * со значком [icon] и именем [title], без звука. Нажатие на сводку — [open].
     */
    fun show(ctx: Context, tag: String?, id: Int, note: Notification, icon: Int, title: String, open: PendingIntent) {
        val rest = others(ctx, tag, id)
        nm(ctx).notify(tag, id, note)
        val same = rest.filter { it.group == note.group }
        if (same.isNotEmpty()) nm(ctx).notify(TAG + note.group, 0, summary(ctx, note, same, icon, title, open))
        tidy(ctx, rest.map { it.group } + note.group)
    }

    /** Убрать уведомление, а если оно было последним в группе, то и её сводку. */
    fun cancel(ctx: Context, tag: String?, id: Int) {
        val rest = others(ctx, tag, id)
        nm(ctx).cancel(tag, id)
        tidy(ctx, rest.map { it.group })
    }

    /** Отбой заменил последнюю тревогу: пустую сводку её вида Android сам не убирает. */
    private fun tidy(ctx: Context, alive: List<String?>) = nm(ctx).activeNotifications
        .filter { it.tag?.startsWith(TAG) == true && it.tag.removePrefix(TAG) !in alive }
        .forEach { nm(ctx).cancel(it.tag, it.id) }

    private fun summary(
        ctx: Context, note: Notification, same: List<Notification>, icon: Int, title: String, open: PendingIntent,
    ): Notification {
        val style = NotificationCompat.InboxStyle()
        (listOf(note) + same.sortedByDescending { it.`when` }).take(LINES)
            .forEach { style.addLine(it.extras.getCharSequence(LINE) ?: it.extras.getCharSequence(Notification.EXTRA_TITLE)) }
        return NotificationCompat.Builder(ctx, note.channelId)
            .setSmallIcon(icon)
            .setContentTitle(title)
            .setStyle(style)
            .setContentIntent(open)
            .setGroup(note.group)
            .setGroupSummary(true)
            .setSilent(true)
            .setAutoCancel(true)
            .build()
    }
}
