package dev.personalagent.ui

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.ModalBottomSheetProperties
import androidx.compose.material3.Text
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.listSaver
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch

/** What is done in a sheet. What is asked of it answers why it did not work, or null. Then
 * everything that was typed is still there, and why stands beside it. */
class Act(private val scope: CoroutineScope, private val close: () -> Unit) {
    var busy by mutableStateOf(false)
        private set
    var problem by mutableStateOf<String?>(null)
        private set

    /** Closes the sheet when it was done. One at a time. */
    operator fun invoke(work: suspend () -> String?) {
        if (busy) return
        busy = true
        problem = null
        scope.launch {
            problem = work()
            busy = false
            if (problem == null) close()
        }
    }

    /** Leaves it open: there may be more of the same to do. */
    fun stay(work: suspend () -> String?) {
        problem = null
        scope.launch { work()?.let { problem = it } }
    }
}

/** Something that can be changed in a sheet. Meanwhile it may be changed elsewhere, by the
 * assistant too: only what was changed here is to be sent, so [first] is what stood there when
 * the sheet was opened, and not what is there by now. */
class Typed(val first: String, now: String = first) {
    var now by mutableStateOf(now)
    val changed get() = now.trim() != first
}

@Composable
fun typed(first: String): Typed = rememberSaveable(saver = listSaver({ listOf(it.first, it.now) }, { Typed(it[0], it[1]) })) { Typed(first) }

/** One thing opened up from the foot of the page. [level] says which, and [back] leads to the
 * one it was opened from. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun Sheet(level: Any, title: String, close: () -> Unit, back: (() -> Unit)? = null, content: @Composable ColumnScope.(Act) -> Unit) {
    ModalBottomSheet(
        onDismissRequest = close,
        sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true),
        containerColor = palette.field,
        properties = ModalBottomSheetProperties(shouldDismissOnBackPress = back == null),
    ) {
        if (back != null) BackHandler(onBack = back)
        key(level) { SheetBody(title, close, back, content) }
    }
}

@Composable
fun SheetBody(title: String, close: () -> Unit = {}, back: (() -> Unit)? = null, content: @Composable ColumnScope.(Act) -> Unit) {
    val scope = rememberCoroutineScope()
    val act = remember { Act(scope, close) }
    Column(
        // With large letters, or above the keyboard, not all of it is in sight.
        Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).navigationBarsPadding().padding(start = 20.dp, end = 20.dp, bottom = 16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            if (back != null) IconButton(back, Modifier.offset(x = (-12).dp)) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "返回") }
            Text(title, Modifier.weight(1f).semantics { heading() }, fontWeight = FontWeight.SemiBold)
        }
        act.problem?.let { Text(it, Modifier.semantics { liveRegion = LiveRegionMode.Polite }, style = Small, color = palette.problem) }
        content(act)
    }
}
