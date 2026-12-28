package com.memoagente.app.ui

import android.app.Application
import androidx.annotation.StringRes
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import com.memoagente.app.R
import com.memoagente.app.data.Api
import com.memoagente.app.data.ErrorApi
import com.memoagente.app.data.Foto
import com.memoagente.app.data.Mensaje
import com.memoagente.app.data.Orden
import com.memoagente.app.data.Prefs
import com.memoagente.app.notif.Avisos
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/** Texto traducible con su argumento. */
data class Texto(@StringRes val id: Int, val arg: Any? = null)

data class Pantalla(
    val configurada: Boolean,
    val cargando: Boolean = true,
    val conectado: Boolean = false,
    val visto: String? = null,
    val foto: Foto? = null,
    val error: Texto? = null,
    /** Ordenes en vuelo, por clave (`job/x`, `ticket/p/id`, `refresh`): su boton queda apagado hasta que contesten. */
    val enVuelo: Set<String> = emptySet(),
    val aviso: Texto? = null,
    val hilos: Map<String, List<Mensaje>> = emptyMap(),
    val avisar: Boolean = false,
)

fun textoError(codigo: Int) = when (codigo) {
    0 -> Texto(R.string.err_net)
    401, 403 -> Texto(R.string.err_auth)
    404 -> Texto(R.string.err_404)
    else -> Texto(R.string.err_srv, codigo)
}

class AppModel(app: Application) : AndroidViewModel(app) {
    val prefs = Prefs(app)
    private var api: Api? = prefs.api()
    private var version = ""
    private val _p = MutableStateFlow(Pantalla(configurada = api != null, avisar = prefs.avisar))
    val pantalla = _p.asStateFlow()

    /** Sondeo mientras la app esta a la vista (lo cancela el ciclo de vida). */
    suspend fun sondear() {
        while (true) {
            leer()
            delay(4000)
        }
    }

    private suspend fun leer() {
        val a = api ?: return
        try {
            val e = a.estado(version)
            if (a !== api) return                          // cambiaron los ajustes mientras respondia
            version = e.version
            _p.update { it.copy(cargando = false, conectado = e.connected, visto = e.seen, foto = e.snapshot ?: it.foto, error = null) }
        } catch (e: ErrorApi) {
            if (a === api) _p.update { it.copy(cargando = false, conectado = false, error = textoError(e.codigo)) }
        }
    }

    fun guardar(url: String, token: String) {
        prefs.guardar(url, token)
        api = prefs.api()
        version = ""
        _p.update { Pantalla(configurada = api != null, avisar = it.avisar) }
        viewModelScope.launch { leer() }
    }

    fun avisar(si: Boolean) {
        prefs.avisar = si
        Avisos.programar(getApplication(), si)
        _p.update { it.copy(avisar = si) }
    }

    fun avisoVisto() = _p.update { it.copy(aviso = null) }

    fun correr(job: String) = ordenar("job/$job", Orden(Api.nuevoId(), "run_job", job = job))

    fun refrescar() = ordenar("refresh", Orden(Api.nuevoId(), "refresh"), callado = true)

    fun responder(project: String, ticket: String, accion: String, texto: String = "", alTerminar: () -> Unit = {}) =
        ordenar("ticket/$project/$ticket", Orden(Api.nuevoId(), "reply", project = project, ticket = ticket, action = accion, text = texto.trim())) {
            alTerminar()
            hilo(project, ticket)
        }

    fun hilo(project: String, ticket: String) {
        val clave = "$project/$ticket"
        ordenar("hilo/$clave", Orden(Api.nuevoId(), "thread", project = project, ticket = ticket), callado = true) { ms ->
            _p.update { it.copy(hilos = it.hilos + (clave to ms)) }
        }
    }

    private fun ordenar(clave: String, orden: Orden, callado: Boolean = false, alListo: (List<Mensaje>) -> Unit = {}) {
        val a = api ?: return
        val p = _p.value
        if (clave in p.enVuelo) return
        if (!p.conectado) {
            // sin equipo la orden solo venceria: mejor decirlo ya
            if (orden.kind != "thread") _p.update { it.copy(aviso = it.error ?: Texto(R.string.ord_offline)) }
            return
        }
        _p.update { it.copy(enVuelo = it.enVuelo + clave) }
        viewModelScope.launch {
            var aviso: Texto? = null
            try {
                val r = a.ordenar(orden)
                aviso = when (r.status) {
                    "done" -> if (callado) null else Texto(R.string.ord_done)
                    "failed" -> Texto(R.string.ord_failed, r.error)
                    "expired" -> Texto(R.string.ord_expired)
                    else -> Texto(R.string.ord_silent)
                }
                if (r.status == "done") alListo(r.data?.messages.orEmpty())
            } catch (e: ErrorApi) {
                aviso = textoError(e.codigo)
            } finally {
                _p.update { it.copy(enVuelo = it.enVuelo - clave, aviso = aviso ?: it.aviso) }
            }
            leer()
        }
    }
}
