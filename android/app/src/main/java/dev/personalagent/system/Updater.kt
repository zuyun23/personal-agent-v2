package dev.personalagent.system

import android.content.Context
import android.content.Intent
import androidx.core.content.FileProvider
import dev.personalagent.core.text
import dev.personalagent.link.Server
import dev.personalagent.link.Trouble
import dev.personalagent.link.reading
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import java.io.File
import java.io.IOException
import java.security.MessageDigest

/** New versions of the app: looks for them on the user's own server, downloads them over the
 * same connection and asks the user to install them. Never installs by itself: that ends the
 * connection, and if the system then kept the app from starting again, reminders would stop
 * without a word. Android refuses a file that is not signed with this app's key. */
class Updater(private val server: Server, private val running: Int, filesDir: File) {
    sealed interface State {
        data object Unknown : State
        data object Looking : State
        data object Newest : State
        data class Found(val name: String) : State
        data class Downloading(val name: String) : State
        data class Ready(val name: String, val code: Int, val file: File, val news: String?) : State
        data class Failed(val why: String) : State
    }

    private val folder = File(filesDir, "update")
    private val now = MutableStateFlow<State>(State.Unknown)
    val state: StateFlow<State> = now
    private val one = Mutex()

    /** Looks once, and downloads a newer version when [fetch]. One after the other: what is
     * there already is not fetched again. */
    suspend fun look(fetch: Boolean): State.Ready? = one.withLock {
        try {
            if (now.value !is State.Ready) now.value = State.Looking
            val release = server.get("/phone/release")
            val code = reading { release.optInt("code") }
            if (code <= running) {
                folder.deleteRecursively()
                now.value = State.Newest
                return null
            }
            val name = reading { release.getString("name") }
            val right = reading { release.getString("sha256") }
            val file = File(folder, "$code.apk")
            if (!file.exists()) {
                if (!fetch) {
                    now.value = State.Found(name)
                    return null
                }
                now.value = State.Downloading(name)
                folder.deleteRecursively()
                folder.mkdirs()
                val part = File(folder, "$code.part")
                server.download("/phone/release/$code", part)
                if (sha256(part) != right || !part.renameTo(file)) {
                    now.value = State.Failed("下载的文件不对")
                    return null
                }
            }
            return State.Ready(name, code, file, release.text("news")).also { now.value = it }
        } catch (trouble: Trouble) {
            // Looked for again with the next connection, or when the user asks.
            if (now.value !is State.Ready) now.value = State.Failed(trouble.words)
            return null
        } catch (_: IOException) {
            now.value = State.Failed("手机存不下新版本")
            return null
        }
    }

    private fun sha256(file: File): String {
        val digest = MessageDigest.getInstance("SHA-256")
        file.inputStream().use { input ->
            val buffer = ByteArray(64 * 1024)
            while (true) {
                val n = input.read(buffer)
                if (n < 0) break
                digest.update(buffer, 0, n)
            }
        }
        return digest.digest().joinToString("") { "%02x".format(it) }
    }

    companion object {
        fun installer(context: Context, file: File): Intent = Intent(Intent.ACTION_VIEW)
            .setDataAndType(FileProvider.getUriForFile(context, "${context.packageName}.files", file), "application/vnd.android.package-archive")
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
    }
}

fun updateText(state: Updater.State, running: String): String = when (state) {
    Updater.State.Unknown -> "当前版本 $running"
    Updater.State.Looking -> "正在检查…"
    Updater.State.Newest -> "已经是最新版本（$running）"
    is Updater.State.Found -> "有新版本 ${state.name}，点这里下载"
    is Updater.State.Downloading -> "正在下载 ${state.name}…"
    is Updater.State.Ready -> "新版本 ${state.name} 已经下载好，点这里安装"
    is Updater.State.Failed -> "${state.why}，点这里再试（当前 $running）"
}
