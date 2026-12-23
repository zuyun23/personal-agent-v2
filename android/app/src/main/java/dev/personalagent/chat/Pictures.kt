package dev.personalagent.chat

import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Matrix
import android.media.ExifInterface
import android.net.Uri
import android.util.LruCache
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.core.content.FileProvider
import androidx.core.content.IntentCompat
import dev.personalagent.link.Server
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.ByteArrayOutputStream
import java.io.File
import java.util.UUID
import kotlin.math.max
import kotlin.math.min

/** Pictures between the phone and the chat: made small enough to send, and drawn from a folder
 * the system may empty, since the server has them all. */
class Pictures(private val context: Context, private val server: Server) {
    private val folder = folder(context)
    private val drawn = object : LruCache<String, ImageBitmap>(24 * 1024 * 1024) {
        override fun sizeOf(key: String, value: ImageBitmap) = value.width * value.height * 4
    }

    suspend fun draw(picture: Picture): ImageBitmap? = draw(picture.id) {
        val file = File(folder, picture.id)
        if (!file.exists()) {
            val part = File(folder.apply { mkdirs() }, "${picture.id}.part")
            part.writeBytes(server.bytes("/pictures/${picture.id}"))
            part.renameTo(file)
        }
        file.readBytes()
    }

    suspend fun draw(chosen: Chosen): ImageBitmap? = draw(chosen.id) { chosen.file.readBytes() }

    private suspend fun draw(key: String, bytes: suspend () -> ByteArray): ImageBitmap? = drawn[key] ?: withContext(Dispatchers.IO) {
        runCatching { decode(bytes(), DRAWN_WIDTH)?.asImageBitmap()?.also { drawn.put(key, it) } }.getOrNull()
    }

    /** What was just sent need not be fetched to be shown. */
    fun sent(one: Unsent, message: Message) {
        runCatching {
            folder.mkdirs()
            one.pictures.zip(message.pictures).forEach { (here, there) -> here.file.copyTo(File(folder, there.id), overwrite = true) }
        }
    }

    /** Where the camera app writes the next photo: another place each time, as the last one may
     * still be read. */
    fun cameraFile(): Uri {
        val folder = camera(context).apply { mkdirs() }
        // Of photos that were not taken after all.
        folder.listFiles().orEmpty().filter { it.lastModified() < System.currentTimeMillis() - HOUR }.forEach { it.delete() }
        return FileProvider.getUriForFile(context, files(context), File(folder, "${UUID.randomUUID()}.jpg"))
    }

    /** The picture as it is sent, or null when it cannot be read. */
    suspend fun load(uri: Uri, outbox: Outbox): Chosen? = withContext(Dispatchers.IO) {
        try {
            shrink(context.contentResolver.openInputStream(uri)!!.use { it.readBytes() })?.let { (jpeg, width, height) ->
                outbox.keep(jpeg, width, height)
            }
        } catch (_: Exception) {
            null
        } catch (_: OutOfMemoryError) {
            null
        } finally {
            // As the camera wrote it, it says where it was taken.
            if (uri.authority == files(context)) uri.lastPathSegment?.let { File(camera(context), File(it).name).delete() }
        }
    }

    data class Small(val jpeg: ByteArray, val width: Int, val height: Int)

    companion object {
        private const val SHORT_SIDE = 1200
        private const val LONG_SIDE = 10000
        private const val DRAWN_WIDTH = 1080
        private const val HOUR = 3_600_000L

        fun files(context: Context) = "${context.packageName}.files"

        private fun folder(context: Context) = File(context.cacheDir, "pictures")
        private fun camera(context: Context) = File(context.cacheDir, "camera")

        /** What belongs to the account goes with it. */
        fun clear(context: Context) = listOf(folder(context), camera(context)).forEach { it.deleteRecursively() }

        private fun bounds(bytes: ByteArray) = BitmapFactory.Options().apply {
            inJustDecodeBounds = true
            BitmapFactory.decodeByteArray(bytes, 0, bytes.size, this)
        }

        private fun decode(bytes: ByteArray, width: Int): Bitmap? {
            val sample = Integer.highestOneBit(max(1, bounds(bytes).outWidth / width))
            return BitmapFactory.decodeByteArray(bytes, 0, bytes.size, BitmapFactory.Options().apply { inSampleSize = sample })
        }

        /** How much smaller it has to be. A long screenshot keeps its width, so it stays legible. */
        fun scale(width: Int, height: Int): Float =
            min(1f, min(SHORT_SIDE.toFloat() / min(width, height), LONG_SIDE.toFloat() / max(width, height)))

        /** Upright, on white, no larger than reading it needs, and without what the camera wrote
         * beside it, such as the place. */
        fun shrink(bytes: ByteArray): Small? {
            val size = bounds(bytes)
            if (size.outWidth <= 0 || size.outHeight <= 0) return null
            // Roughly first, so that a large photo is never whole in memory; then exactly.
            val sample = Integer.highestOneBit(max(1, (1 / scale(size.outWidth, size.outHeight)).toInt()))
            val rough = BitmapFactory.decodeByteArray(bytes, 0, bytes.size, BitmapFactory.Options().apply { inSampleSize = sample })
                ?: return null
            val exact = scale(rough.width, rough.height)
            val turn = when (ExifInterface(bytes.inputStream()).getAttributeInt(ExifInterface.TAG_ORIENTATION, 1)) {
                ExifInterface.ORIENTATION_ROTATE_90 -> 90f
                ExifInterface.ORIENTATION_ROTATE_180 -> 180f
                ExifInterface.ORIENTATION_ROTATE_270 -> 270f
                else -> 0f
            }
            val matrix = Matrix().apply {
                postScale(exact, exact)
                postRotate(turn)
            }
            val upright = Bitmap.createBitmap(rough, 0, 0, rough.width, rough.height, matrix, true)
            val flat = Bitmap.createBitmap(upright.width, upright.height, Bitmap.Config.ARGB_8888)
            Canvas(flat).apply {
                drawColor(Color.WHITE)
                drawBitmap(upright, 0f, 0f, null)
            }
            val jpeg = ByteArrayOutputStream().also { flat.compress(Bitmap.CompressFormat.JPEG, 85, it) }.toByteArray()
            return Small(jpeg, flat.width, flat.height)
        }

        /** The pictures another app shared. Only what that app's own provider hands over: an
         * address into this app's files could otherwise make it send them. */
        fun shared(intent: Intent, own: String): List<Uri> {
            val all = when (intent.action) {
                Intent.ACTION_SEND -> listOfNotNull(IntentCompat.getParcelableExtra(intent, Intent.EXTRA_STREAM, Uri::class.java))
                Intent.ACTION_SEND_MULTIPLE -> IntentCompat.getParcelableArrayListExtra(intent, Intent.EXTRA_STREAM, Uri::class.java).orEmpty()
                else -> emptyList()
            }
            return all.filter { it.scheme == "content" && it.authority?.substringAfterLast('@')?.startsWith(own) == false }
        }

        fun sharedText(intent: Intent): String? {
            if (intent.action != Intent.ACTION_SEND) return null
            val text = intent.getStringExtra(Intent.EXTRA_TEXT)?.trim().orEmpty()
            val title = intent.getStringExtra(Intent.EXTRA_SUBJECT)?.trim().orEmpty()
            return (if (title.isEmpty() || title in text) text else "$title\n$text").trim().ifEmpty { null }
        }
    }
}
