package dev.personalagent

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.junit4.ComposeContentTestRule
import androidx.compose.ui.test.junit4.ComposeTestRule
import androidx.compose.ui.test.onRoot
import com.github.takahirom.roborazzi.captureRoboImage
import dev.personalagent.ui.Theme
import dev.personalagent.ui.palette

/** Draws a page as a picture, for a person to look at: build/outputs/roborazzi. */
fun ComposeContentTestRule.shoot(name: String, dark: Boolean = false, tab: Place? = null, page: @Composable () -> Unit) {
    setContent {
        Theme(dark) {
            Column(Modifier.background(palette.paper)) {
                Box(Modifier.weight(1f)) { page() }
                if (tab != null) Tabs(tab) {}
            }
        }
    }
    save(name)
}

fun ComposeTestRule.save(name: String) = onRoot().captureRoboImage("build/outputs/roborazzi/$name.png")
