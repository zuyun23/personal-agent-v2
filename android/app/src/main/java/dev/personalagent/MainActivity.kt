package dev.personalagent

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import dev.personalagent.chat.MOST_LETTERS
import dev.personalagent.chat.MOST_PICTURES
import dev.personalagent.chat.Pictures
import dev.personalagent.pages.At
import dev.personalagent.tray.Tray
import dev.personalagent.ui.Said
import dev.personalagent.ui.Theme
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/** The one window of the app. It draws [Pages] and hands on what comes from outside: which page
 * a notification opens, and what another app shares. */
class MainActivity : ComponentActivity() {
    /** The page asked for from outside, until it is shown. */
    val asked = MutableStateFlow<String?>(null)

    override fun onCreate(saved: Bundle?) {
        super.onCreate(saved)
        enableEdgeToEdge()
        // Turned round or brought back from the list of apps, it has the same intent once more.
        if (saved == null && intent.flags and Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY == 0) take(intent)
        setContent { Theme { Pages(this) } }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        take(intent)
    }

    override fun onStart() {
        super.onStart()
        home.link.hold(HOLDER)
        home.scope.launch {
            if (home.awaitReady() != null) PushService.start(this@MainActivity)
            home.link.probe()
        }
    }

    override fun onStop() {
        home.account?.chat?.keepDraft()
        home.link.release(HOLDER)
        super.onStop()
    }

    private fun take(intent: Intent) {
        if (intent.action == Tray.OPEN) {
            asked.value = Places.of(intent.getStringExtra(Tray.PAGE))
            return
        }
        val text = Pictures.sharedText(intent)
        val pictures = Pictures.shared(intent, packageName)
        if (text == null && pictures.isEmpty()) return
        asked.value = At.CHAT
        val home = home
        home.scope.launch {
            // What was written before is read by then.
            val taken = home.awaitReady()?.take {
                if (text != null) chat.draft.update { it.with(listOf(it.text, text).filter(String::isNotBlank).joinToString("\n").take(MOST_LETTERS)) }
                // Copied at once: the right to read them ends with this window.
                pick(this, pictures)
            }
            if (taken != true) withContext(Dispatchers.Main) { Toast.makeText(this@MainActivity, "没有收下：先配对，再分享一次", Toast.LENGTH_LONG).show() }
        }
    }

    fun pick(account: Account, uris: List<Uri>) {
        account.scope.launch {
            val chat = account.chat
            var unread = 0
            var tooMany = 0
            for (uri in uris) {
                if (chat.draft.value.pictures.size >= MOST_PICTURES) {
                    tooMany++
                    continue
                }
                val chosen = account.pictures.load(uri, chat.outbox)
                if (chosen == null) unread++ else chat.draft.update { it.copy(pictures = it.pictures + chosen) }
            }
            chat.keepDraft()
            val left = listOfNotNull("$unread 张打不开".takeIf { unread > 0 }, "一条消息最多 $MOST_PICTURES 张，多出 $tooMany 张".takeIf { tooMany > 0 })
            if (left.isNotEmpty()) chat.said.value = Said("有图片没加上：" + left.joinToString("；"), problem = true)
        }
    }

    fun copy(text: String) =
        getSystemService(ClipboardManager::class.java).setPrimaryClip(ClipData.newPlainText("command", text))

    private companion object {
        const val HOLDER = "screen"
    }
}
