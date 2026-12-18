package ua.alertsvitlo.app

import android.content.Context
import android.hardware.biometrics.BiometricManager
import android.hardware.biometrics.BiometricManager.Authenticators.BIOMETRIC_STRONG
import android.hardware.biometrics.BiometricManager.Authenticators.DEVICE_CREDENTIAL
import android.hardware.biometrics.BiometricPrompt
import android.os.CancellationSignal
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlin.coroutines.resume

/** Подтверждение отпечатком / лицом / PIN телефона перед изменением настроек бота. */
object Auth {
    private const val KINDS = BIOMETRIC_STRONG or DEVICE_CREDENTIAL

    /** Есть ли на телефоне чем подтверждать (отпечаток или блокировка экрана). */
    fun available(context: Context): Boolean =
        context.getSystemService(BiometricManager::class.java)?.canAuthenticate(KINDS) ==
            BiometricManager.BIOMETRIC_SUCCESS

    /** true — подтверждено; false — отменено или не вышло. */
    suspend fun confirm(context: Context, title: String, subtitle: String): Boolean =
        suspendCancellableCoroutine { cont ->
            val cancel = CancellationSignal()
            cont.invokeOnCancellation { cancel.cancel() }
            val prompt = BiometricPrompt.Builder(context)
                .setTitle(title)
                .setSubtitle(subtitle)
                .setAllowedAuthenticators(KINDS)
                .build()
            prompt.authenticate(cancel, context.mainExecutor, object : BiometricPrompt.AuthenticationCallback() {
                override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) {
                    if (cont.isActive) cont.resume(true)
                }

                override fun onAuthenticationError(errorCode: Int, errString: CharSequence) {
                    if (cont.isActive) cont.resume(false)
                }
            })
        }
}
