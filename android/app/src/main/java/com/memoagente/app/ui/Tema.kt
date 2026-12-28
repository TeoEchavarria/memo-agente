package com.memoagente.app.ui

import androidx.annotation.StringRes
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import com.memoagente.app.R
import java.time.Duration
import java.time.Instant
import java.time.LocalDateTime
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.ZoneOffset
import java.time.format.DateTimeFormatter
import java.time.format.FormatStyle

// Los colores del workspace web (ui/styles.css).
private val Oscuro = darkColorScheme(
    primary = Color(0xFF5FA8F0), onPrimary = Color(0xFF0D1822), primaryContainer = Color(0xFF33485C), onPrimaryContainer = Color(0xFFE6ECF1),
    secondaryContainer = Color(0xFF33485C), onSecondaryContainer = Color(0xFFE6ECF1),
    background = Color(0xFF18212A), onBackground = Color(0xFFE6ECF1), surface = Color(0xFF18212A), onSurface = Color(0xFFE6ECF1),
    surfaceVariant = Color(0xFF283542), onSurfaceVariant = Color(0xFF9AA8B5), surfaceContainerLow = Color(0xFF222D38), surfaceContainer = Color(0xFF1B252F),
    surfaceContainerHigh = Color(0xFF283542), surfaceContainerHighest = Color(0xFF2B3946), outline = Color(0xFF6F8294), outlineVariant = Color(0xFF34424F),
    error = Color(0xFFEF6B6B), onError = Color(0xFF2A0F12),
)
private val Claro = lightColorScheme(
    primary = Color(0xFF1F6FB8), onPrimary = Color.White, primaryContainer = Color(0xFFD9EAFA), onPrimaryContainer = Color(0xFF12324F),
    secondaryContainer = Color(0xFFD9EAFA), onSecondaryContainer = Color(0xFF12324F),
    background = Color(0xFFF6F8FA), onBackground = Color(0xFF1B252F), surface = Color(0xFFF6F8FA), onSurface = Color(0xFF1B252F),
    surfaceVariant = Color(0xFFE6ECF1), onSurfaceVariant = Color(0xFF52626F), surfaceContainerLow = Color.White, surfaceContainer = Color(0xFFEDF1F5),
    surfaceContainerHigh = Color(0xFFE6ECF1), surfaceContainerHighest = Color(0xFFDDE5EC), outline = Color(0xFF7D8D9B), outlineVariant = Color(0xFFD3DCE4),
    error = Color(0xFFC03A3A), onError = Color.White,
)

@Composable
fun Tema(contenido: @Composable () -> Unit) =
    MaterialTheme(colorScheme = if (isSystemInDarkTheme()) Oscuro else Claro, content = contenido)

@Composable
fun verde() = if (isSystemInDarkTheme()) Color(0xFF4CBF86) else Color(0xFF1C7A4D)

@Composable
fun ambar() = if (isSystemInDarkTheme()) Color(0xFFE2B23D) else Color(0xFF8A6100)

@StringRes
fun nombreEstado(s: String): Int = when (s) {
    "answer" -> R.string.st_answer
    "approve" -> R.string.st_approve
    "failed" -> R.string.st_failed
    "validate" -> R.string.st_validate
    "merge" -> R.string.st_merge
    "working" -> R.string.st_working
    "done" -> R.string.st_done
    else -> R.string.st_idle
}

/** El agente escribe fechas con zona, con `Z` o sin zona (UTC). */
fun instante(iso: String?): Instant? = iso?.let { t ->
    runCatching { OffsetDateTime.parse(t).toInstant() }.getOrNull()
        ?: runCatching { LocalDateTime.parse(t).toInstant(ZoneOffset.UTC) }.getOrNull()
}

/** Hora si es de hoy; si no, fecha y hora cortas. */
fun cuando(iso: String?): String {
    val i = instante(iso) ?: return ""
    val z = i.atZone(ZoneId.systemDefault())
    val f = if (z.toLocalDate() == Instant.now().atZone(ZoneId.systemDefault()).toLocalDate() && Duration.between(i, Instant.now()).abs().toHours() < 24)
        DateTimeFormatter.ofLocalizedTime(FormatStyle.SHORT) else DateTimeFormatter.ofLocalizedDateTime(FormatStyle.SHORT)
    return z.format(f)
}
