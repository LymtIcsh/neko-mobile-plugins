package com.nekopet.app.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.RowScope
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Typography
import androidx.compose.material3.Shapes
import androidx.compose.material3.lightColorScheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp

object PrismColors {
    val Background = Color(0xFFF5F8FB)
    val Navy = Color(0xFF243447)
    val Muted = Color(0xFF738397)
    val Aqua = Color(0xFF44B7FE)
    val Mint = Color(0xFF82D1F0)
    val Lilac = Color(0xFFB4DBF3)
    val Coral = Color(0xFFD46B80)
    val Border = Color(0xFFE0EAF6)
    val Shape = RoundedCornerShape(16.dp)
    val Action = Brush.linearGradient(listOf(Color(0xFF348FB9), Color(0xFF348FB9)))
    val Brand = Brush.horizontalGradient(
        0f to Color(0xFF348FB9), 1f to Color(0xFF348FB9),
    )
    val Selection: Brush
        @Composable get() {
            val color = MaterialTheme.colorScheme.secondaryContainer
            return Brush.horizontalGradient(listOf(color, color))
        }
    val Header: Brush
        @Composable get() {
            val color = MaterialTheme.colorScheme.background
            return Brush.linearGradient(listOf(color, color))
        }
}

@Composable
fun NekoTheme(content: @Composable () -> Unit) {
    // 原版插件管理的表面与文字色；原角色/设置网页仍使用自身主题。
    val colors = if (isSystemInDarkTheme()) darkColorScheme(
        primary = Color(0xFF82D1F0), onPrimary = Color(0xFF14394A),
        background = Color(0xFF18232D), surface = Color(0xFF202E3A),
        onSurface = Color(0xFFE7F2FA), onSurfaceVariant = Color(0xFFB1C5D5),
        surfaceContainerLow = Color(0xFF202E3A),
    ) else lightColorScheme(
        primary = Color(0xFF248AB5), onPrimary = Color.White,
        background = Color(0xFFEDF5FB), surface = Color.White,
        onSurface = Color(0xFF243F55), onSurfaceVariant = Color(0xFF506C80),
        secondaryContainer = Color(0xFFE1F1FA), onSecondaryContainer = Color(0xFF245B78),
        surfaceContainerLow = Color.White,
    )
    MaterialTheme(colorScheme = colors, typography = Typography(), shapes = Shapes(
        small = RoundedCornerShape(8.dp), medium = RoundedCornerShape(12.dp), large = RoundedCornerShape(16.dp),
    ), content = content)
}

/** 旧调用入口保留兼容，实际呈现统一使用 N.E.K.O. 主题。 */
@Composable
fun PrismTheme(content: @Composable () -> Unit) = NekoTheme(content)

@Composable
fun PrismPanel(
    modifier: Modifier = Modifier,
    contentPadding: PaddingValues = PaddingValues(16.dp),
    content: @Composable ColumnScope.() -> Unit,
) {
    Surface(
        modifier = modifier.fillMaxWidth(),
        shape = PrismColors.Shape,
        color = MaterialTheme.colorScheme.surfaceContainerLow,
        border = BorderStroke(1.dp, MaterialTheme.colorScheme.outlineVariant),
        shadowElevation = 0.dp,
    ) {
        Column(Modifier.padding(contentPadding), content = content)
    }
}

@Composable
fun PrismButton(
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    enabled: Boolean = true,
    content: @Composable RowScope.() -> Unit,
) {
    Button(
        onClick = onClick,
        enabled = enabled,
        modifier = modifier
            .heightIn(min = 48.dp)
            .alpha(if (enabled) 1f else 0.48f),
        shape = MaterialTheme.shapes.medium,
        colors = ButtonDefaults.buttonColors(
            containerColor = MaterialTheme.colorScheme.primary,
            contentColor = MaterialTheme.colorScheme.onPrimary,
            disabledContainerColor = MaterialTheme.colorScheme.surfaceVariant,
            disabledContentColor = MaterialTheme.colorScheme.onSurfaceVariant,
        ),
        elevation = ButtonDefaults.buttonElevation(defaultElevation = 0.dp),
        content = content,
    )
}
