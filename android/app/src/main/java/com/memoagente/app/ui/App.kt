package com.memoagente.app.ui

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.ArrowBack
import androidx.compose.material.icons.outlined.Bolt
import androidx.compose.material.icons.outlined.PlayCircle
import androidx.compose.material.icons.outlined.Refresh
import androidx.compose.material.icons.outlined.Settings
import androidx.compose.material.icons.outlined.TaskAlt
import androidx.compose.material3.Badge
import androidx.compose.material3.BadgedBox
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.repeatOnLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.navigation.NavGraph.Companion.findStartDestination
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.composable
import androidx.navigation.compose.currentBackStackEntryAsState
import androidx.navigation.compose.rememberNavController
import com.memoagente.app.R
import com.memoagente.app.data.Foto
import com.memoagente.app.data.Vista
import kotlinx.coroutines.flow.MutableStateFlow

private val PESTANAS = listOf(
    Triple("ahora", R.string.tab_now, Icons.Outlined.Bolt),
    Triple("prs", R.string.tab_prs, Icons.Outlined.TaskAlt),
    Triple("jobs", R.string.tab_jobs, Icons.Outlined.PlayCircle),
)

@Composable
fun textoDe(t: Texto): String = if (t.arg == null) stringResource(t.id) else stringResource(t.id, t.arg)

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun App(destino: MutableStateFlow<Pair<String, String>?>, m: AppModel = viewModel()) {
    val p by m.pantalla.collectAsStateWithLifecycle()
    val nav = rememberNavController()
    val ruta = nav.currentBackStackEntryAsState().value?.destination?.route
    val snack = remember { SnackbarHostState() }
    val ciclo = LocalLifecycleOwner.current
    val ctx = LocalContext.current
    val vista = remember(p.foto) { Vista(p.foto ?: Foto()) }

    LaunchedEffect(ciclo) { ciclo.repeatOnLifecycle(Lifecycle.State.STARTED) { m.sondear() } }
    LaunchedEffect(p.aviso) {
        val a = p.aviso ?: return@LaunchedEffect
        // se limpia al cerrarse: limpiarlo antes cancelaria este mismo efecto y el mensaje no se veria
        snack.showSnackbar(if (a.arg == null) ctx.getString(a.id) else ctx.getString(a.id, a.arg))
        m.avisoVisto()
    }
    if (!p.configurada) {
        Scaffold(topBar = { TopAppBar(title = { Text(stringResource(R.string.app_name)) }) }) { Ajustes(m, p, Modifier.padding(it)) }
        return
    }
    val pedido by destino.collectAsStateWithLifecycle()
    val enPestana = PESTANAS.any { it.first == ruta }
    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text(stringResource(PESTANAS.firstOrNull { it.first == ruta }?.second ?: if (ruta == "ajustes") R.string.settings else R.string.thread)) },
                navigationIcon = {
                    if (!enPestana && ruta != null) IconButton({ nav.popBackStack() }) { Icon(Icons.AutoMirrored.Outlined.ArrowBack, stringResource(R.string.back)) }
                },
                actions = {
                    if (enPestana) {
                        if ("refresh" in p.enVuelo) Box(Modifier.padding(12.dp)) { CircularProgressIndicator(Modifier.size(24.dp), strokeWidth = 2.dp) }
                        else IconButton(m::refrescar) { Icon(Icons.Outlined.Refresh, stringResource(R.string.refresh)) }
                        IconButton({ nav.navigate("ajustes") { launchSingleTop = true } }) { Icon(Icons.Outlined.Settings, stringResource(R.string.settings)) }
                    }
                },
            )
        },
        bottomBar = {
            if (enPestana) NavigationBar {
                PESTANAS.forEach { (r, texto, icono) ->
                    val n = when (r) { "ahora" -> vista.teNecesita.size; "prs" -> vista.porRevisar.size; else -> 0 }
                    NavigationBarItem(
                        selected = ruta == r,
                        onClick = {
                            nav.navigate(r) {
                                popUpTo(nav.graph.findStartDestination().id) { saveState = true }
                                launchSingleTop = true
                                restoreState = true
                            }
                        },
                        icon = { BadgedBox({ if (n > 0) Badge { Text("$n") } }) { Icon(icono, null) } },
                        label = { Text(stringResource(texto)) },
                    )
                }
            }
        },
        snackbarHost = { SnackbarHost(snack) },
    ) { margen ->
        val abrir = { pr: String, id: String -> nav.navigate("ticket/$pr/$id") { launchSingleTop = true } }
        NavHost(nav, "ahora", Modifier.fillMaxSize().padding(margen)) {
            composable("ahora") { Ahora(p, vista, abrir) }
            composable("prs") { Prs(p, vista, abrir) }
            composable("jobs") { Jobs(p, m::correr) }
            composable("ajustes") { Ajustes(m, p, Modifier) }
            composable("ticket/{p}/{id}") { e ->
                val pr = e.arguments?.getString("p").orEmpty()
                val id = e.arguments?.getString("id").orEmpty()
                Detalle(m, p, vista.ticket(pr, id), pr, id)
            }
        }
        LaunchedEffect(pedido) {
            pedido?.let { (pr, id) ->
                abrir(pr, id)
                destino.value = null
            }
        }
    }
}
