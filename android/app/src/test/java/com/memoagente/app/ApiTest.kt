package com.memoagente.app

import com.memoagente.app.data.Api
import com.memoagente.app.data.ErrorApi
import com.memoagente.app.data.Orden
import com.memoagente.app.data.Vista
import com.memoagente.app.data.direccionValida
import com.memoagente.app.ui.instante
import kotlinx.coroutines.runBlocking
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class ApiTest {
    private val s = MockWebServer().apply { start() }
    private val api = Api(s.url("/").toString().trimEnd('/'), "tk")

    @After fun cerrar() = s.shutdown()
    private fun responde(json: String, codigo: Int = 200) = s.enqueue(MockResponse().setResponseCode(codigo).setBody(json))

    @Test fun leeLaFotoYReparteLosTickets() = runBlocking {
        responde("""{"connected":true,"seen":"2026-12-27T10:00:00Z","updated":null,"version":"v1","snapshot":{"agent":{"alive":true},"nuevo":1,"budget":{"plan_paused":true},
          "projects":[{"id":"p","requests":[{"id":"a","state":"answer","question":"?"},{"id":"b","state":"validate","prs":[{"url":"https://x/pull/1","number":1,"state":"draft"}]},
          {"id":"c","state":"working","prs":[{"url":"https://x/pull/2"}]},{"id":"d","state":"done","prs":[{"url":"https://x/pull/3","state":"merged"}]},{"id":"e","state":"answer","epic":true}]}]}}""")
        val e = api.estado("v0")
        val v = Vista(e.snapshot!!)
        assertTrue(e.connected && e.snapshot!!.budget.planPaused)
        assertEquals(listOf("a"), v.teNecesita.map { it.s.id })
        assertEquals(listOf("b"), v.porRevisar.map { it.s.id })
        assertEquals(listOf("c"), v.proximos.map { it.s.id })
        assertEquals(listOf("d"), v.fusionados.map { it.s.id })
        assertEquals(2, v.avisos.size)
        val r = s.takeRequest()
        assertEquals("/api/movil/estado?desde=v0&fondo=false", r.path)
        assertEquals("Bearer tk", r.getHeader("Authorization"))
    }

    @Test fun laOrdenEsperaSuResultado() = runBlocking {
        responde("""{"id":"x","kind":"run_job","status":"pending","error":"","data":null}""", 201)
        responde("""{"id":"x","kind":"run_job","status":"sent","error":"","data":null}""")
        responde("", 502)                                            // un tropiezo no la da por perdida
        responde("""{"id":"x","kind":"run_job","status":"done","error":"","data":{"requested":{"job":"a"}}}""")
        assertEquals("done", api.ordenar(Orden("x", "run_job", job = "a"), cada = 1).status)
    }

    @Test fun elHiloTraeMensajes() = runBlocking {
        responde("""{"id":"x","status":"done","data":{"messages":[{"t":"t","from":"usuario","type":null,"text":"hola"}]}}""")
        assertEquals("hola", api.ordenar(Orden("x", "thread"), cada = 1).data!!.messages[0].text)
    }

    @Test fun erroresClaros() {
        responde("{}", 401)
        assertEquals(401, assertThrows(ErrorApi::class.java) { runBlocking { api.estado() } }.codigo)
        responde("<html>")
        assertEquals(0, assertThrows(ErrorApi::class.java) { runBlocking { api.estado() } }.codigo)
    }

    @Test fun soloHttps() {
        assertTrue(direccionValida("https://memo.example.com"))
        assertTrue(direccionValida("http://127.0.0.1:8000"))
        assertFalse(direccionValida("http://memo.example.com"))
        assertFalse(direccionValida("https://"))
    }

    @Test fun fechasConYSinZona() {
        assertEquals(instante("2026-12-27T10:00:00Z"), instante("2026-12-27T10:00:00"))
        assertEquals(instante("2026-12-27T10:00:00Z"), instante("2026-12-27T05:00:00-05:00"))
        assertEquals(null, instante("no"))
    }
}
