package com.memoagente.app.ui

import androidx.compose.animation.animateContentSize
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.memoagente.app.R
import com.memoagente.app.data.Job
import com.memoagente.app.data.Pr
import com.memoagente.app.data.Run
import com.memoagente.app.data.Ticket
import com.memoagente.app.data.Vista
import java.util.Locale

@Composable
fun Tarjeta(alTocar: (() -> Unit)? = null, contenido: @Composable () -> Unit) {
    val forma = RoundedCornerShape(10.dp)
    Surface(
        Modifier.fillMaxWidth().clip(forma).then(if (alTocar != null) Modifier.clickable(onClick = alTocar) else Modifier),
        shape = forma, color = MaterialTheme.colorScheme.surfaceContainerLow,
    ) { Column(Modifier.padding(14.dp).animateContentSize(), Arrangement.spacedBy(6.dp)) { contenido() } }
}

@Composable
fun Menor(texto: String, color: Color = MaterialTheme.colorScheme.onSurfaceVariant, lineas: Int = Int.MAX_VALUE) =
    Text(texto, style = MaterialTheme.typography.bodySmall, color = color, maxLines = lineas, overflow = TextOverflow.Ellipsis)

private fun LazyListScope.titulo(id: Int, n: Int = 0) = item(key = "t$id") {
    Text(stringResource(id) + if (n > 0) "  $n" else "", Modifier.padding(top = 12.dp, bottom = 2.dp), style = MaterialTheme.typography.titleSmall, fontWeight = FontWeight.SemiBold)
}

private fun LazyListScope.vacio(id: Int) = item(key = "v$id") { Menor(stringResource(id)) }

/** Lista con la franja de conexion arriba; mientras no hay datos muestra por que. */
@Composable
private fun Lista(p: Pantalla, contenido: LazyListScope.() -> Unit) {
    LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(16.dp, 4.dp, 16.dp, 24.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        item(key = "conexion") { Conexion(p) }
        if (p.foto != null) contenido()
        else if (p.cargando) item(key = "carga") { Box(Modifier.fillMaxWidth().padding(48.dp), Alignment.Center) { CircularProgressIndicator() } }
    }
}

@Composable
private fun Conexion(p: Pantalla) {
    if (p.cargando) return
    val f = p.foto
    val (texto, color) = when {
        p.error != null -> textoDe(p.error) to MaterialTheme.colorScheme.error
        p.visto == null -> stringResource(R.string.never) to ambar()
        !p.conectado -> stringResource(R.string.offline, cuando(p.visto)) to ambar()
        f == null || !f.agent.alive -> stringResource(R.string.worker_down) to ambar()
        f.budget.planPaused -> stringResource(R.string.plan_paused) to ambar()
        !f.budget.allowed -> stringResource(R.string.budget_paused) to ambar()
        f.agent.running -> stringResource(R.string.online_running) to verde()
        else -> stringResource(R.string.online) to verde()
    }
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Box(Modifier.size(8.dp).background(color, CircleShape))
            Text(texto, style = MaterialTheme.typography.bodyMedium)
        }
        f?.errors?.forEach { Menor(it, MaterialTheme.colorScheme.error, 2) }
    }
}

@Composable
fun colorEstado(s: String) = when (s) {
    "failed" -> MaterialTheme.colorScheme.error
    "answer", "approve", "validate", "merge" -> ambar()
    "done" -> verde()
    "working" -> MaterialTheme.colorScheme.primary
    else -> MaterialTheme.colorScheme.onSurfaceVariant
}

@Composable
fun textoPr(pr: Pr): String {
    val estado = when (pr.state) { "open" -> R.string.pr_open; "draft" -> R.string.pr_draft; "merged" -> R.string.pr_merged; "closed" -> R.string.pr_closed; else -> null }
    val pruebas = when (pr.checks) { "success", "ok", "passed" -> R.string.ck_ok; "failure", "failed", "error" -> R.string.ck_bad; "pending" -> R.string.ck_wait; else -> null }
    return listOfNotNull(pr.repo.ifBlank { null }, pr.number?.let { "#$it" } ?: "PR", estado?.let { stringResource(it) }, pruebas?.let { stringResource(it) }).joinToString(" · ")
}

@Composable
private fun Ficha(t: Ticket, abrir: (String, String) -> Unit) = Tarjeta({ abrir(t.project, t.s.id) }) {
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(stringResource(nombreEstado(t.s.state)), style = MaterialTheme.typography.labelMedium, color = colorEstado(t.s.state), fontWeight = FontWeight.SemiBold)
        Menor(listOfNotNull(t.project, t.s.key?.ifBlank { null }, cuando(t.s.updated).ifBlank { null }).joinToString(" · "), lineas = 1)
    }
    Text(t.s.title, style = MaterialTheme.typography.titleSmall, maxLines = 3, overflow = TextOverflow.Ellipsis)
    val detalle = if (t.s.state in Vista.PIDE) t.s.question?.ifBlank { null } ?: t.s.summary else t.s.stopped.ifBlank { null } ?: t.s.summary
    if (!detalle.isNullOrBlank()) Menor(detalle, lineas = 3)
    t.s.prs.forEach { Menor(textoPr(it), MaterialTheme.colorScheme.primary, 1) }
}

private fun LazyListScope.fichas(seccion: String, ts: List<Ticket>, abrir: (String, String) -> Unit) =
    items(ts, key = { "$seccion/${it.project}/${it.s.id}" }) { Ficha(it, abrir) }

@Composable
fun Ahora(p: Pantalla, v: Vista, abrir: (String, String) -> Unit) = Lista(p) {
    titulo(R.string.needs_you, v.teNecesita.size)
    if (v.teNecesita.isEmpty()) vacio(R.string.nothing_needs) else fichas("n", v.teNecesita, abrir)
    titulo(R.string.working, v.enMarcha.size)
    if (v.enMarcha.isEmpty()) vacio(R.string.nothing_working) else fichas("m", v.enMarcha, abrir)
}

@Composable
fun Prs(p: Pantalla, v: Vista, abrir: (String, String) -> Unit) = Lista(p) {
    val grupos = listOf(R.string.to_approve to v.porRevisar, R.string.to_merge to v.porFusionar, R.string.coming to v.proximos, R.string.merged to v.fusionados.take(20))
    if (grupos.all { it.second.isEmpty() }) vacio(R.string.no_prs)
    grupos.filter { it.second.isNotEmpty() }.forEach { (t, ts) ->
        titulo(t, ts.size)
        fichas("$t", ts, abrir)
    }
}

@Composable
fun Jobs(p: Pantalla, correr: (String) -> Unit) {
    var confirmar by rememberSaveable { mutableStateOf<String?>(null) }
    var abierto by rememberSaveable { mutableStateOf<String?>(null) }
    val f = p.foto
    Lista(p) {
        titulo(R.string.jobs)
        if (f!!.jobs.isEmpty()) vacio(R.string.no_jobs)
        items(f.jobs, key = { "j/${it.key}" }) { j -> FilaJob(j, "job/${j.key}" in p.enVuelo, p.conectado) { confirmar = j.key } }
        titulo(R.string.recent_runs)
        if (f.runs.isEmpty()) vacio(R.string.no_runs)
        items(f.runs, key = { "r/${it.job}/${it.id}" }) { r ->
            val id = "${r.job}/${r.id}"
            FilaRun(r, abierto == id) { abierto = if (abierto == id) null else id }
        }
    }
    f?.jobs?.firstOrNull { it.key == confirmar }?.let { j ->
        Confirmar(stringResource(R.string.run_title, j.name), stringResource(R.string.run_text), stringResource(R.string.run), { confirmar = null }) { correr(j.key) }
    }
}

@Composable
private fun FilaJob(j: Job, enVuelo: Boolean, conectado: Boolean, alCorrer: () -> Unit) = Tarjeta {
    Row(Modifier.fillMaxWidth(), Arrangement.spacedBy(12.dp), Alignment.CenterVertically) {
        Column(Modifier.weight(1f), Arrangement.spacedBy(4.dp)) {
            Text(j.name, style = MaterialTheme.typography.titleSmall)
            if (!j.description.isNullOrBlank()) Menor(j.description, lineas = 2)
            when {
                j.broken -> Menor(stringResource(R.string.broken), MaterialTheme.colorScheme.error)
                j.paused -> Menor(stringResource(R.string.paused), ambar())
                j.next != null -> Menor(stringResource(R.string.next_run, cuando(j.next).ifBlank { j.next }))
            }
            if (j.lastState != null) Menor(stringResource(R.string.last_run, "${j.lastState} · ${cuando(j.lastStart)}"))
        }
        FilledTonalButton(alCorrer, enabled = conectado && !enVuelo && !j.broken) {
            if (enVuelo) CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp) else Text(stringResource(R.string.run))
        }
    }
}

@Composable
private fun FilaRun(r: Run, abierto: Boolean, alTocar: () -> Unit) = Tarjeta(alTocar) {
    Row(Modifier.fillMaxWidth(), Arrangement.spacedBy(8.dp)) {
        Text(r.name, Modifier.weight(1f), style = MaterialTheme.typography.titleSmall, maxLines = 1, overflow = TextOverflow.Ellipsis)
        Text(
            r.state.orEmpty(), style = MaterialTheme.typography.labelMedium, fontWeight = FontWeight.SemiBold,
            color = when (r.state) { "Succeeded" -> verde(); "Failed", "Timed out" -> MaterialTheme.colorScheme.error; else -> MaterialTheme.colorScheme.primary },
        )
    }
    Menor(stringResource(R.string.run_detail, cuando(r.start), String.format(Locale.getDefault(), "%.2f", r.usd)))
    if (r.error.isNotBlank()) Menor(r.error, MaterialTheme.colorScheme.error, if (abierto) Int.MAX_VALUE else 2)
    if (abierto) r.events.forEach { Menor("${cuando(it.t)}  ${it.text}") }
}

@Composable
fun Confirmar(titulo: String, texto: String, boton: String, cerrar: () -> Unit, hacer: () -> Unit) = AlertDialog(
    onDismissRequest = cerrar, title = { Text(titulo) }, text = { Text(texto) },
    confirmButton = { TextButton({ cerrar(); hacer() }) { Text(boton) } },
    dismissButton = { TextButton(cerrar) { Text(stringResource(R.string.cancel)) } },
)
