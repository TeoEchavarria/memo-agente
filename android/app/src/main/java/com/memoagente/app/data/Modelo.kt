package com.memoagente.app.data

import com.squareup.moshi.Json

/** La foto que arma `src/agente/puente.py`. Todo lleva valor por defecto: un puente mas viejo no rompe la app. */
data class Foto(
    val agent: Agente = Agente(),
    val budget: Tope = Tope(),
    val projects: List<Proyecto> = emptyList(),
    val jobs: List<Job> = emptyList(),
    val runs: List<Run> = emptyList(),
    val errors: List<String> = emptyList(),
)

data class Agente(val alive: Boolean = false, val running: Boolean = false)

data class Tope(
    val allowed: Boolean = true,
    @Json(name = "plan_paused") val planPaused: Boolean = false,
)

data class Proyecto(val id: String, val requests: List<Solicitud> = emptyList())

data class Solicitud(
    val id: String,
    val key: String? = null,
    val title: String = "",
    val state: String = "",
    val summary: String? = null,
    val question: String? = null,
    val updated: String? = null,
    val repo: String? = null,
    val url: String? = null,
    val epic: Boolean = false,
    val stopped: String = "",
    val prs: List<Pr> = emptyList(),
)

data class Pr(val url: String, val number: Int? = null, val repo: String = "", val state: String = "", val checks: String = "")

data class Job(
    val key: String,
    val name: String = "",
    val description: String? = null,
    val paused: Boolean = false,
    val broken: Boolean = false,
    val next: String? = null,
    @Json(name = "last_state") val lastState: String? = null,
    @Json(name = "last_start") val lastStart: String? = null,
)

data class Run(
    val id: String? = null,
    val job: String = "",
    val name: String = "",
    val start: String? = null,
    val state: String? = null,
    val usd: Double = 0.0,
    val error: String = "",
    val events: List<Evento> = emptyList(),
)

data class Evento(val t: String? = null, val text: String = "")

data class Estado(
    val connected: Boolean = false,
    val seen: String? = null,
    val version: String = "",
    val snapshot: Foto? = null,
)

/** Orden para el agente. El `id` lo pone la app: reintentar el envio no la duplica. */
data class Orden(
    val id: String,
    val kind: String,
    val job: String? = null,
    val project: String? = null,
    val ticket: String? = null,
    val action: String? = null,
    val text: String = "",
)

data class OrdenEstado(val id: String, val status: String, val error: String = "", val data: Hilo? = null)

/** Solo las ordenes `thread` traen mensajes; en las demas, `data` trae otras claves y se ignoran. */
data class Hilo(val messages: List<Mensaje> = emptyList())

data class Mensaje(val t: String? = null, val from: String? = null, val type: String? = null, val text: String = "")

/** Un ticket con su proyecto. */
data class Ticket(val project: String, val s: Solicitud)

/** Como se reparten los tickets en las pantallas. */
class Vista(foto: Foto) {
    private val todos = foto.projects.flatMap { p -> p.requests.filterNot { it.epic }.map { Ticket(p.id, it) } }
    val teNecesita = todos.filter { it.s.state in PIDE }
    val enMarcha = todos.filter { it.s.state == "working" }
    val porRevisar = todos.filter { it.s.state == "validate" }
    val porFusionar = todos.filter { it.s.state == "merge" }
    val proximos = enMarcha.filter { it.s.prs.isNotEmpty() }
    val fusionados = todos.filter { it.s.state == "done" && it.s.prs.any { p -> p.state == "merged" } }

    /** Lo que merece un aviso: el estado va en la clave para avisar otra vez si el ticket vuelve a pedir algo. */
    val avisos: Map<String, Ticket> = (teNecesita + porRevisar).associateBy { "${it.project}/${it.s.id}/${it.s.state}/${it.s.question.orEmpty().hashCode()}" }

    fun ticket(project: String, id: String) = todos.firstOrNull { it.project == project && it.s.id == id }

    companion object { val PIDE = setOf("answer", "approve", "failed") }
}
