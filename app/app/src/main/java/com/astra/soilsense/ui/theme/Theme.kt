package com.astra.soilsense.ui.theme

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

private val LightColors = lightColorScheme(
    primary = AstraGreen,
    secondary = AstraBlue,
    background = AstraSurface,
    surface = AstraSurface,
    onPrimary = Color.White,
    onBackground = AstraDark
)

private val DarkColors = darkColorScheme(
    primary = AstraGreen,
    secondary = AstraBlue,
    background = AstraDark,
    surface = AstraDarkVariant,
    onPrimary = Color.White,
    onBackground = Color.White
)

@Composable
fun AstraTheme(
    darkTheme: Boolean = isSystemInDarkTheme(),
    content: @Composable () -> Unit
) {
    val colors = if (darkTheme) DarkColors else LightColors
    MaterialTheme(colorScheme = colors, content = content)
}
