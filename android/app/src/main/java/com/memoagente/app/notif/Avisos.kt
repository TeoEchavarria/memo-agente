package com.memoagente.app.notif

import android.Manifest
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.NetworkType
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import com.memoagente.app.MainActivity
import com.memoagente.app.R
import com.memoagente.app.data.ErrorApi
import com.memoagente.app.data.Prefs
import com.memoagente.app.data.Ticket
import com.memoagente.app.data.Vista
import com.memoagente.app.ui.nombreEstado
import java.util.concurrent.TimeUnit

/** Mira cada ~15 min si algo nuevo espera a la persona. Cada cosa se avisa una vez. */
class AvisosWorker(ctx: Context, params: WorkerParameters) : CoroutineWorker(ctx, params) {
    override suspend fun doWork(): Result {
        val prefs = Prefs(applicationContext)
        val api = prefs.api()
        if (!prefs.avisar || api == null) return Result.success()
        val foto = try {
            api.estado(fondo = true).snapshot
        } catch (e: ErrorApi) {
            return if (e.codigo == 0) Result.retry() else Result.success()
        } ?: return Result.success()
        val ahora = Vista(foto).avisos
        val ya = prefs.avisados
        ahora.filterKeys { it !in ya }.forEach { (clave, t) -> mostrar(applicationContext, clave, t) }
        prefs.avisados = ahora.keys
        return Result.success()
    }
}

object Avisos {
    const val PROYECTO = "project"
    const val TICKET = "ticket"

    fun programar(context: Context, activo: Boolean) {
        val wm = WorkManager.getInstance(context)
        if (!activo) {
            wm.cancelUniqueWork("avisos")
            return
        }
        val w = PeriodicWorkRequestBuilder<AvisosWorker>(15, TimeUnit.MINUTES)
            .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build()).build()
        wm.enqueueUniquePeriodicWork("avisos", ExistingPeriodicWorkPolicy.KEEP, w)
    }
}

private const val CANAL = "te_necesita"

private fun mostrar(c: Context, clave: String, t: Ticket) {
    if (Build.VERSION.SDK_INT >= 33 && ContextCompat.checkSelfPermission(c, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) return
    c.getSystemService(NotificationManager::class.java)
        .createNotificationChannel(NotificationChannel(CANAL, c.getString(R.string.channel), NotificationManager.IMPORTANCE_DEFAULT))
    val id = clave.hashCode()
    val abrir = PendingIntent.getActivity(
        c, id, Intent(c, MainActivity::class.java).putExtra(Avisos.PROYECTO, t.project).putExtra(Avisos.TICKET, t.s.id)
            .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP),
        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
    )
    val texto = t.s.question?.takeIf { it.isNotBlank() && t.s.state != "validate" } ?: t.s.title
    val n = NotificationCompat.Builder(c, CANAL).setSmallIcon(R.drawable.ic_notif)
        .setContentTitle("${c.getString(nombreEstado(t.s.state))} · ${t.project}").setContentText(texto)
        .setStyle(NotificationCompat.BigTextStyle().bigText(texto)).setContentIntent(abrir).setAutoCancel(true).build()
    NotificationManagerCompat.from(c).notify(id, n)
}
