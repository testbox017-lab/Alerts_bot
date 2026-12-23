package ua.alertsvitlo.app

import android.app.Activity
import android.content.Context
import android.hardware.biometrics.BiometricManager
import android.hardware.biometrics.BiometricManager.Authenticators.BIOMETRIC_STRONG
import android.hardware.biometrics.BiometricManager.Authenticators.DEVICE_CREDENTIAL
import android.hardware.biometrics.BiometricPrompt
import android.os.Build
import android.os.CancellationSignal
import android.os.SystemClock
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.LifecycleResumeEffect
import kotlinx.coroutines.launch
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlin.coroutines.resume

/*
 * «🔒 Вход по отпечатку». Файл одинаков во всех приложениях ботов (отличается только строка package): меняете
 * здесь — перенесите в остальные. Своё у каждого приложения — слова lock_* в strings.xml.
 */

/**
 * Приложение закрыто после запуска и когда его не было на экране дольше минуты: выбрать фото QR или ответить на
 * звонок можно без повторного отпечатка. Сначала выключено, включают в «Ещё».
 */
object AppLock {
    private const val KINDS = BIOMETRIC_STRONG or DEVICE_CREDENTIAL
    const val GRACE_MS = 60_000L

    /** Отпечаток уже подтвердили. */
    var open by mutableStateOf(false)
        private set
    private var left = 0L

    private fun prefs(ctx: Context) = ctx.getSharedPreferences("app_lock", Context.MODE_PRIVATE)

    fun enabled(ctx: Context) = prefs(ctx).getBoolean("on", false)

    fun setEnabled(ctx: Context, on: Boolean) {
        prefs(ctx).edit().putBoolean("on", on).apply()
        open = true
        recents(ctx)
    }

    /** Вместо экранов приложения показать [AppLockScreen]. */
    fun closed(ctx: Context) = !open && enabled(ctx)

    /** Подтвердили отпечатком или только что подключили телефон к боту. */
    fun unlock() { open = true }

    fun onStart(activity: Activity, now: Long = SystemClock.elapsedRealtime()) {
        shown(now)
        recents(activity)
    }

    fun onStop(now: Long = SystemClock.elapsedRealtime()) { left = now }

    fun shown(now: Long) {
        if (left != 0L && now - left > GRACE_MS) open = false
        left = 0
    }

    /** В списке недавних приложений вместо снимка экрана пусто, если вход закрыт отпечатком. */
    private fun recents(ctx: Context) {
        if (Build.VERSION.SDK_INT >= 33) (ctx as? Activity)?.setRecentsScreenshotEnabled(!enabled(ctx))
    }

    /** Есть ли на телефоне чем подтверждать: отпечаток, лицо или блокировка экрана. */
    fun available(ctx: Context): Boolean =
        ctx.getSystemService(BiometricManager::class.java)?.canAuthenticate(KINDS) == BiometricManager.BIOMETRIC_SUCCESS

    /** true — подтверждено; false — отменено или не вышло. */
    suspend fun confirm(ctx: Context, title: String, text: String): Boolean = suspendCancellableCoroutine { cont ->
        val cancel = CancellationSignal()
        cont.invokeOnCancellation { cancel.cancel() }
        BiometricPrompt.Builder(ctx).setTitle(title).setSubtitle(text).setAllowedAuthenticators(KINDS).build()
            .authenticate(cancel, ctx.mainExecutor, object : BiometricPrompt.AuthenticationCallback() {
                override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) {
                    if (cont.isActive) cont.resume(true)
                }

                override fun onAuthenticationError(errorCode: Int, errString: CharSequence) {
                    if (cont.isActive) cont.resume(false)
                }
            })
    }
}

/** Экран вместо приложения: сразу спрашивает отпечаток, кнопка нужна, если его отменили. */
@Composable
fun AppLockScreen() {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    var asking by remember { mutableStateOf(false) }
    var first by remember { mutableStateOf(true) }
    val title = stringResource(R.string.app_name)
    val text = stringResource(R.string.lock_prompt)
    fun ask() {
        // блокировку экрана на телефоне убрали: подтвердить нечем, и защищать приложение отдельно незачем
        if (!AppLock.available(ctx)) return AppLock.unlock()
        if (asking) return
        asking = true
        scope.launch {
            try {
                if (AppLock.confirm(ctx, title, text)) AppLock.unlock()
            } finally {
                asking = false
            }
        }
    }
    LifecycleResumeEffect(Unit) {
        if (first) { first = false; ask() }
        onPauseOrDispose { }
    }
    Column(
        Modifier.fillMaxSize().safeDrawingPadding().padding(24.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp, Alignment.CenterVertically),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Text("🔒", style = MaterialTheme.typography.displayMedium)
        Text(text, textAlign = TextAlign.Center)
        Button(onClick = ::ask, enabled = !asking) { Text(stringResource(R.string.lock_open)) }
    }
}

/** Раздел в «Ещё»: и включить, и выключить можно только после подтверждения. */
@Composable
fun AppLockCard() {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    var on by remember { mutableStateOf(AppLock.enabled(ctx)) }
    var missing by remember { mutableStateOf(false) }
    val title = stringResource(R.string.lock_title)
    val prompt = stringResource(R.string.lock_confirm)
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        Column(Modifier.weight(1f)) {
            Text(title)
            Text(stringResource(R.string.lock_hint), style = MaterialTheme.typography.bodySmall)
            if (missing) Text(stringResource(R.string.lock_missing), color = MaterialTheme.colorScheme.error)
        }
        Switch(checked = on, modifier = Modifier.semantics { contentDescription = title }, onCheckedChange = { want ->
            // выключить можно и без подтверждения, если блокировки экрана на телефоне больше нет
            val can = AppLock.available(ctx)
            missing = want && !can
            if (!missing) scope.launch {
                if (!can || AppLock.confirm(ctx, title, prompt)) {
                    on = want
                    AppLock.setEnabled(ctx, want)
                }
            }
        })
    }
}
