package com.memoagente.app.data

import com.squareup.moshi.Moshi
import com.squareup.moshi.kotlin.reflect.KotlinJsonAdapterFactory
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import java.io.IOException
import java.util.UUID
import java.util.concurrent.TimeUnit

/** `codigo` 0 = no hubo respuesta del servidor. */
class ErrorApi(val codigo: Int) : IOException("HTTP $codigo")

val moshi: Moshi = Moshi.Builder().addLast(KotlinJsonAdapterFactory()).build()

private val http = OkHttpClient.Builder()
    .connectTimeout(15, TimeUnit.SECONDS)
    .readTimeout(30, TimeUnit.SECONDS)
    .followRedirects(false)          // el token solo va a la direccion que puso la persona
    .build()

/** El relevo `/api/movil` del servidor de Memo. */
class Api(base: String, private val token: String) {
    private val raiz: HttpUrl = base.toHttpUrl()

    private suspend fun pedir(ruta: String, cuerpo: String? = null, vararg q: Pair<String, String>): String = withContext(Dispatchers.IO) {
        val url = raiz.newBuilder().addPathSegments("api/movil/$ruta").apply { q.forEach { addQueryParameter(it.first, it.second) } }.build()
        val req = Request.Builder().url(url).header("Authorization", "Bearer $token")
            .apply { if (cuerpo != null) post(cuerpo.toRequestBody("application/json".toMediaType())) }.build()
        try {
            http.newCall(req).execute().use { r ->
                if (!r.isSuccessful) throw ErrorApi(r.code)
                r.body?.string().orEmpty()
            }
        } catch (e: ErrorApi) {
            throw e
        } catch (e: IOException) {
            throw ErrorApi(0)
        }
    }

    private inline fun <reified T> leer(json: String): T = try {
        moshi.adapter(T::class.java).fromJson(json) ?: throw ErrorApi(0)
    } catch (e: ErrorApi) {
        throw e
    } catch (e: Exception) {
        throw ErrorApi(0)                 // no era JSON del relevo (p. ej. la pagina de otra cosa)
    }

    suspend fun estado(desde: String = "", fondo: Boolean = false): Estado =
        leer(pedir("estado", null, "desde" to desde, "fondo" to fondo.toString()))

    /** Deja la orden y espera a que el agente la conteste. El servidor la vence si nadie la recoge. */
    suspend fun ordenar(orden: Orden, cada: Long = 1500): OrdenEstado {
        val cuerpo = moshi.adapter(Orden::class.java).toJson(orden)
        var est: OrdenEstado = try {
            leer(pedir("ordenes", cuerpo))
        } catch (e: ErrorApi) {
            if (e.codigo != 0) throw e
            delay(cada)                   // pudo llegar: mismo id, asi que repetir es seguro
            leer(pedir("ordenes", cuerpo))
        }
        var fallos = 0
        while (est.status == "pending" || est.status == "sent") {
            delay(cada)
            try {
                est = leer(pedir("ordenes/${orden.id}"))
                fallos = 0
            } catch (e: ErrorApi) {
                if (++fallos >= 10) throw e
            }
        }
        return est
    }

    companion object {
        fun nuevoId(): String = UUID.randomUUID().toString()
    }
}
