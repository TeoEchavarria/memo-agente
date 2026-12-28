package com.memoagente.app.ui

import android.Manifest
import android.os.Build
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import com.memoagente.app.R
import com.memoagente.app.data.Ticket
import com.memoagente.app.data.direccionValida

private const val MAX_TEXTO = 1500

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun Detalle(m: AppModel, p: Pantalla, t: Ticket?, project: String, id: String) {
    val enlaces = LocalUriHandler.current
    val clave = "$project/$id"
    val ocupado = "ticket/$clave" in p.enVuelo
    var texto by rememberSaveable(clave) { mutableStateOf("") }
    var confirmar by rememberSaveable(clave) { mutableStateOf<String?>(null) }
    // al entrar, al reconectar y cuando el ticket cambia
    LaunchedEffect(clave, p.conectado, t?.s?.updated, t?.s?.state) { m.hilo(project, id) }

    Column(Modifier.fillMaxSize().imePadding().verticalScroll(rememberScrollState()).padding(16.dp, 4.dp, 16.dp, 24.dp), Arrangement.spacedBy(12.dp)) {
        if (t == null) {
            if (p.foto != null) Menor(stringResource(R.string.gone))
        } else {
            val s = t.s
            Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Text(stringResource(nombreEstado(s.state)), style = MaterialTheme.typography.labelLarge, color = colorEstado(s.state), fontWeight = FontWeight.SemiBold)
                Text(s.title, style = MaterialTheme.typography.titleLarge)
                Menor(listOfNotNull(project, s.repo, s.key?.ifBlank { null }, cuando(s.updated).ifBlank { null }).joinToString(" · "))
            }
            (s.question?.takeIf { it.isNotBlank() && s.state in setOf("answer", "approve") } ?: s.summary)?.ifBlank { null }?.let {
                SelectionContainer { Text(it, style = MaterialTheme.typography.bodyLarge) }
            }
            if (s.stopped.isNotBlank()) Menor(s.stopped, ambar())
            s.prs.forEach { Menor(textoPr(it)) }
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                s.prs.forEach { pr -> OutlinedButton({ enlaces.openUri(pr.url) }) { Text(stringResource(R.string.open_pr, pr.number?.let { "#$it" }.orEmpty())) } }
                s.url?.takeIf { it.startsWith("https://") }?.let { u -> OutlinedButton({ enlaces.openUri(u) }) { Text(stringResource(R.string.open_ticket)) } }
            }

            val puede = p.conectado && !ocupado
            val enviar = { accion: String -> m.responder(project, id, accion, texto) { texto = "" } }
            if (s.state in setOf("answer", "approve", "validate", "merge")) OutlinedTextField(
                texto, { texto = it.take(MAX_TEXTO) }, Modifier.fillMaxWidth(), minLines = 3, enabled = !ocupado,
                label = { Text(stringResource(if (s.state in setOf("validate", "merge")) R.string.note else R.string.answer)) },
            )
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                when (s.state) {
                    "answer" -> Button({ enviar("answer") }, enabled = puede && texto.isNotBlank()) { Text(stringResource(R.string.send)) }
                    "approve" -> {
                        Button({ confirmar = "approve" }, enabled = puede) { Text(stringResource(R.string.approve)) }
                        OutlinedButton({ enviar("reject") }, enabled = puede) { Text(stringResource(R.string.reject)) }
                    }
                    "validate" -> {
                        Button({ confirmar = "validate" }, enabled = puede) { Text(stringResource(R.string.validate)) }
                        OutlinedButton({ enviar("changes") }, enabled = puede && texto.isNotBlank()) { Text(stringResource(R.string.changes)) }
                    }
                    "merge" -> OutlinedButton({ enviar("changes") }, enabled = puede && texto.isNotBlank()) { Text(stringResource(R.string.changes)) }
                    "idle" -> Button({ enviar("start") }, enabled = puede) { Text(stringResource(R.string.start)) }
                    "failed" -> Button({ enviar("start") }, enabled = puede) { Text(stringResource(R.string.retry)) }
                }
            }
            if (ocupado) {
                LinearProgressIndicator(Modifier.fillMaxWidth())
                Menor(stringResource(R.string.ord_wait))
            } else if (!p.conectado && !p.cargando) Menor(stringResource(R.string.ord_offline), ambar())
            when (confirmar) {
                "approve" -> Confirmar(stringResource(R.string.approve_title), stringResource(R.string.approve_text), stringResource(R.string.approve), { confirmar = null }) { enviar("approve") }
                "validate" -> Confirmar(stringResource(R.string.validate_title), stringResource(R.string.validate_text), stringResource(R.string.validate), { confirmar = null }) { enviar("validate") }
            }
        }

        val hilo = p.hilos[clave]
        Text(stringResource(R.string.thread), Modifier.padding(top = 8.dp), style = MaterialTheme.typography.titleSmall, fontWeight = FontWeight.SemiBold)
        if (hilo == null && "hilo/$clave" in p.enVuelo) LinearProgressIndicator(Modifier.fillMaxWidth())
        if (hilo != null && hilo.isEmpty()) Menor(stringResource(R.string.no_messages))
        hilo?.forEach { x ->
            Tarjeta {
                Menor(stringResource(if (x.from == "usuario") R.string.you else R.string.agent) + " · " + cuando(x.t))
                SelectionContainer { Text(x.text, style = MaterialTheme.typography.bodyMedium) }
            }
        }
    }
}

@Composable
fun Ajustes(m: AppModel, p: Pantalla, modifier: Modifier) {
    var url by rememberSaveable { mutableStateOf(m.prefs.url.ifBlank { "https://" }) }
    // no se guarda en el estado de la pantalla: Android lo escribiria fuera de las preferencias privadas
    var token by androidx.compose.runtime.remember { mutableStateOf(m.prefs.token) }
    val valida = direccionValida(url)
    val permiso = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ok -> if (ok) m.avisar(true) }
    Column(modifier.fillMaxSize().imePadding().verticalScroll(rememberScrollState()).padding(16.dp), Arrangement.spacedBy(16.dp)) {
        Text(stringResource(R.string.setup_text), style = MaterialTheme.typography.bodyMedium)
        OutlinedTextField(
            url, { url = it }, Modifier.fillMaxWidth(), singleLine = true, label = { Text(stringResource(R.string.url)) },
            isError = !valida && url.length > 8, supportingText = { if (!valida) Text(stringResource(R.string.bad_url)) },
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri),
        )
        OutlinedTextField(
            token, { token = it }, Modifier.fillMaxWidth(), singleLine = true, label = { Text(stringResource(R.string.token)) },
            visualTransformation = PasswordVisualTransformation(), keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
        )
        Button({ m.guardar(url, token) }, enabled = valida && token.isNotBlank()) { Text(stringResource(R.string.save)) }
        if (p.configurada) {
            val (t, c) = when {
                p.cargando -> null to MaterialTheme.colorScheme.onSurface
                p.error != null -> textoDe(p.error) to MaterialTheme.colorScheme.error
                p.conectado -> stringResource(R.string.online) to verde()
                p.visto == null -> stringResource(R.string.never) to ambar()
                else -> stringResource(R.string.offline, cuando(p.visto)) to ambar()
            }
            if (t != null) Text(t, color = c)
            Row(Modifier.fillMaxWidth(), Arrangement.spacedBy(12.dp), Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(stringResource(R.string.notify))
                    Menor(stringResource(R.string.notify_text))
                }
                Switch(p.avisar, { si -> if (si && Build.VERSION.SDK_INT >= 33) permiso.launch(Manifest.permission.POST_NOTIFICATIONS) else m.avisar(si) })
            }
        }
    }
}
