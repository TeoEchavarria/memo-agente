package com.memoagente.app.data

import android.content.Context
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull

/** Direccion y token del servidor, y lo que ya se aviso. Privado de la app y fuera de las copias de seguridad. */
class Prefs(context: Context) {
    private val p = context.applicationContext.getSharedPreferences("memo_agente", Context.MODE_PRIVATE)

    val url: String get() = p.getString("url", "").orEmpty()
    val token: String get() = p.getString("token", "").orEmpty()
    val listo: Boolean get() = url.isNotBlank() && token.isNotBlank()
    var avisar: Boolean
        get() = p.getBoolean("avisar", false)
        set(v) = p.edit().putBoolean("avisar", v).apply()
    var avisados: Set<String>
        get() = p.getStringSet("avisados", emptySet()).orEmpty().toSet()
        set(v) = p.edit().putStringSet("avisados", v).apply()

    fun guardar(url: String, token: String) =
        p.edit().putString("url", url.trim().trimEnd('/')).putString("token", token.trim()).apply()

    fun api(): Api? = if (listo && url.toHttpUrlOrNull() != null) Api(url, token) else null
}

/** https siempre; http solo hacia la propia maquina (pruebas con `adb reverse` o el emulador). */
fun direccionValida(url: String): Boolean {
    val u = url.trim().toHttpUrlOrNull() ?: return false
    return u.isHttps || u.host in setOf("localhost", "127.0.0.1", "10.0.2.2")
}
