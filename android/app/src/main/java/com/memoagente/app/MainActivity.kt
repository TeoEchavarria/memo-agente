package com.memoagente.app

import android.content.Intent
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import com.memoagente.app.notif.Avisos
import com.memoagente.app.ui.App
import com.memoagente.app.ui.Tema
import kotlinx.coroutines.flow.MutableStateFlow

class MainActivity : ComponentActivity() {
    /** Ticket que pidio abrir una notificacion (proyecto, id). */
    private val destino = MutableStateFlow<Pair<String, String>?>(null)

    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge()
        super.onCreate(savedInstanceState)
        if (savedInstanceState == null) leer(intent)
        setContent { Tema { App(destino) } }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        leer(intent)
    }

    private fun leer(i: Intent?) {
        val p = i?.getStringExtra(Avisos.PROYECTO) ?: return
        destino.value = p to (i.getStringExtra(Avisos.TICKET) ?: return)
    }
}
