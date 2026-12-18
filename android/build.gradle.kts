// Версии плагинов. AGP 9 компилирует Kotlin сам (built-in Kotlin); kotlin.android
// здесь только задаёт версию Kotlin (apply false), в модуле его не применяем.
plugins {
    id("com.android.application") version "9.5.0" apply false
    id("org.jetbrains.kotlin.android") version "2.5.0" apply false
    id("org.jetbrains.kotlin.plugin.compose") version "2.5.0" apply false
}
