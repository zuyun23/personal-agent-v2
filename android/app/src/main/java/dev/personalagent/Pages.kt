package dev.personalagent

import android.Manifest
import android.net.Uri
import android.os.Build
import android.os.SystemClock
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.isImeVisible
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.NavigationBarItemDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.saveable.rememberSaveableStateHolder
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.painterResource
import androidx.lifecycle.compose.LifecycleResumeEffect
import androidx.lifecycle.compose.LifecycleStartEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import dev.personalagent.chat.ChatActions
import dev.personalagent.chat.ChatScreen
import dev.personalagent.link.Link
import dev.personalagent.pages.At
import dev.personalagent.pages.Ways
import dev.personalagent.pages.money.Looking
import dev.personalagent.payments.PaymentListener
import dev.personalagent.payments.PaymentsScreen
import dev.personalagent.setup.PairActions
import dev.personalagent.setup.PairScreen
import dev.personalagent.setup.Settings
import dev.personalagent.setup.SettingsActions
import dev.personalagent.setup.SettingsScreen
import dev.personalagent.system.Permissions
import dev.personalagent.system.Updater
import dev.personalagent.system.updateText
import dev.personalagent.ui.Frame
import dev.personalagent.ui.Said
import dev.personalagent.ui.palette
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.time.Instant
import java.time.YearMonth
import java.time.ZoneId

/** Joins the pages to what they show. The pages themselves know neither the server nor each
 * other. */
@Composable
fun Pages(activity: MainActivity) {
    val home = activity.home
    val who by home.who.collectAsStateWithLifecycle()
    when (val it = who) {
        Home.Who.Unknown -> Box(Modifier.fillMaxSize().background(palette.paper))
        Home.Who.Nobody -> Pair(home, activity)
        // Another account is another app: nothing on screen is kept from one to the next.
        is Home.Who.One -> key(it.account) { Paired(home, it.account, activity) }
    }
}

@Composable
private fun Pair(home: Home, activity: MainActivity) {
    val state by home.pairing.state.collectAsStateWithLifecycle()
    LaunchedEffect(Unit) { home.pairing.begin() }
    var copied by remember { mutableStateOf<Said?>(null) }
    Box(Modifier.background(palette.paper).navigationBarsPadding().imePadding()) {
        Frame("配对这台手机", said = copied, heard = { copied = null }) {
            PairScreen(
                state,
                PairActions(
                    copy = {
                        activity.copy(state.command.orEmpty())
                        copied = Said("已复制")
                    },
                    step = home.pairing::step, host = home.pairing::host, port = home.pairing::port, code = home.pairing::code, connect = home.pairing::connect,
                    same = home.pairing::same, other = { home.pairing.step(state.step) }, pair = home.pairing::pair,
                ),
            )
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun Paired(home: Home, account: Account, activity: MainActivity) {
    var at by rememberSaveable { mutableStateOf(At.CHAT) }
    // Where the user was last below 关于我, and what they opened the settings from.
    var below by rememberSaveable { mutableStateOf(At.ABOUT) }
    var before by rememberSaveable { mutableStateOf(At.CHAT) }
    // What lies on top of the page, the last one uppermost.
    var opened by rememberSaveable { mutableStateOf(emptyList<String>()) }
    // How far down each page was, and what was chosen on it.
    val held = rememberSaveableStateHolder()

    /** [saying]: what was just done is still to be said there. */
    fun go(next: String, saying: Boolean = false) {
        if (!saying) account.changes.heard()
        opened = emptyList()
        if (next == at) return
        // Who has gone up begins at the top the next time.
        if (next == Places.above(at) && !Places.isTab(at)) held.removeState(at)
        if (next == At.SETTINGS && at != At.PAYMENTS) before = at
        if (Places.tab(next) == Tab.ABOUT) below = next
        at = next
    }
    val up = { (if (at == At.SETTINGS) before else Places.above(at))?.let { go(it) } ?: Unit }
    val asked by activity.asked.collectAsStateWithLifecycle()
    LaunchedEffect(asked) {
        asked?.let {
            // What it tells of was paid just now.
            if (it == At.BOOK) account.look(Looking(YearMonth.now()))
            go(it)
            activity.asked.value = null
        }
    }
    // Straight after pairing: what the system has to allow for reminders to get through.
    val fresh by home.justPaired.collectAsStateWithLifecycle()
    LaunchedEffect(fresh) {
        if (fresh) go(At.SETTINGS)
        home.justPaired.value = false
    }
    BackHandler(at != At.CHAT, up)
    // Counts up whenever the user comes back from somewhere, perhaps from the system's settings.
    var returned by remember { mutableIntStateOf(0) }
    LifecycleResumeEffect(Unit) {
        returned++
        onPauseOrDispose {}
    }
    val permission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { returned++ }
    // Notifications may have been allowed just now, and some may be waiting for that.
    LaunchedEffect(returned) { account.notices.look() }
    val askNotifications = {
        // Asked in the app once or twice; after that Android only lets it be done in its settings.
        if (Build.VERSION.SDK_INT >= 33 && activity.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != android.content.pm.PackageManager.PERMISSION_GRANTED &&
            (!home.askedNotifications || activity.shouldShowRequestPermissionRationale(Manifest.permission.POST_NOTIFICATIONS))
        ) {
            home.askedNotifications = true
            permission.launch(Manifest.permission.POST_NOTIFICATIONS)
        } else {
            Permissions.askNotifications(activity)
        }
    }
    val arrive = { next: String ->
        // From the sum of this month on 关于我, and not to where the user last looked.
        if (next == At.BOOK && at == At.ABOUT) account.look(Looking(YearMonth.now()))
        go(next)
    }
    val ways = Ways(arrive, { opened = opened + it }) { words ->
        // What is there already is not thrown away.
        if (account.chat.draft.value.text.isBlank()) account.chat.draft.update { it.copy(text = words) }
        else account.chat.said.value = Said("输入框里还有没发的话")
        go(At.CHAT)
    }
    val here = Here(home, account, ways, { go(At.SETTINGS) }, up, opened.isNotEmpty(), returned)
    Column(Modifier.fillMaxSize().background(palette.paper).imePadding()) {
        Box(Modifier.weight(1f)) {
            when (at) {
                At.CHAT -> ChatPage(home, account, activity, returned, here.settings, askNotifications)
                At.SETTINGS -> SettingsPage(home, account, activity, returned, askNotifications, { go(At.PAYMENTS) }, up)
                At.PAYMENTS -> PaymentsPage(home, account, activity, returned, up)
                else -> held.SaveableStateProvider(at) { ServerPage(at, here) }
            }
        }
        // Under the keyboard it would only take room.
        if (!WindowInsets.isImeVisible) Tabs(Places.tab(at)) { tab ->
            // Back to where the user was; touched once more, to the first page.
            go(if (tab == Tab.ABOUT && Places.tab(at) != tab) below else tab.at)
        }
    }
    opened.lastOrNull()?.let { level ->
        Opened(
            level, here, close = { opened = emptyList() }, back = { opened = opened.dropLast(1) }.takeIf { opened.size > 1 },
            made = { go(At.side(it), saying = true) }, gone = { go(At.ABOUT, saying = true) },
        )
    }
}

@Composable
fun Tabs(chosen: Tab?, open: (Tab) -> Unit) = NavigationBar(containerColor = palette.field) {
    Tab.entries.forEach { tab ->
        NavigationBarItem(
            tab == chosen, { open(tab) }, { Icon(painterResource(tab.icon), null) }, label = { Text(tab.title, style = dev.personalagent.ui.Tiny) },
            colors = NavigationBarItemDefaults.colors(
                selectedIconColor = palette.accent, selectedTextColor = palette.accent, indicatorColor = palette.bubble,
                unselectedIconColor = palette.soft, unselectedTextColor = palette.soft,
            ),
        )
    }
}

/** Said under the title when there is something to say, and not for a moment's break. */
@Composable
fun connection(home: Home): String? {
    val state by home.link.state.collectAsStateWithLifecycle()
    val words = when (val it = state) {
        Link.State.On -> null
        Link.State.Off, Link.State.Connecting -> "正在连接…"
        is Link.State.Broken -> it.why.words + if (it.why == Link.Why.AWAY) "，会自动重试" else ""
    }
    val shown by produceState<String?>(null, words) {
        if (words != null && value == null) delay(1_500)
        value = words
    }
    return shown
}

@Composable
fun Gear(open: () -> Unit) = IconButton(open) { Icon(Icons.Default.Settings, "设置", tint = palette.soft) }

@Composable
private fun ChatPage(home: Home, account: Account, activity: MainActivity, returned: Int, settings: () -> Unit, askNotifications: () -> Unit) {
    val chat = account.chat
    val pictures = account.pictures
    val said by chat.said.collectAsStateWithLifecycle()
    val state by chat.state.collectAsStateWithLifecycle()
    val unsent by chat.outbox.waiting.collectAsStateWithLifecycle()
    val draft by chat.draft.collectAsStateWithLifecycle()
    val gallery = rememberLauncherForActivityResult(ActivityResultContracts.PickMultipleVisualMedia(4)) { activity.pick(account, it) }
    // Kept, because the system may end the app while the camera is open.
    var photo by rememberSaveable { mutableStateOf<String?>(null) }
    val camera = rememberLauncherForActivityResult(ActivityResultContracts.TakePicture()) { taken ->
        photo?.takeIf { taken }?.let { activity.pick(account, listOf(Uri.parse(it))) }
    }
    LifecycleStartEffect(Unit) {
        chat.show(true)
        onStopOrDispose { chat.show(false) }
    }
    val actions = remember {
        ChatActions(
            write = { text -> chat.draft.update { it.copy(text = text) } },
            send = chat::sendDraft,
            unpick = chat::unpick,
            choosePictures = { gallery.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly)) },
            takePicture = {
                val next = pictures.cameraFile()
                photo = next.toString()
                runCatching { camera.launch(next) }
            },
            older = chat::older,
            retry = chat::retry,
            again = { chat.again(it.id) },
            edit = { chat.edit(it.id) },
            undo = chat::undo,
            picture = pictures::draw,
            chosen = pictures::draw,
            clock = SystemClock::elapsedRealtime,
        )
    }
    val notice = remember(returned) {
        when {
            !home.tray.allowed -> "通知没有打开，提醒到不了" to askNotifications
            !Permissions.background(activity) -> "锁屏后可能收不到提醒，要允许在后台保持连接" to { Permissions.askBackground(activity) }
            else -> null
        }
    }
    Told(account, "助手", connection(home), actions = { Gear(settings) }, other = said, heard = { chat.said.value = null }) {
        ChatScreen(state, unsent, draft, actions, notice)
    }
}

@Composable
private fun SettingsPage(home: Home, account: Account, activity: MainActivity, returned: Int, askNotifications: () -> Unit, payments: () -> Unit, back: () -> Unit) {
    val link by home.link.state.collectAsStateWithLifecycle()
    val update by home.updater.state.collectAsStateWithLifecycle()
    val offline by produceState<kotlin.Pair<Int, Int>?>(null, link, returned) {
        val now = System.currentTimeMillis()
        value = withContext(Dispatchers.IO) { home.gaps.offline(now) }?.let { (minutes, since) -> minutes to ((now - since) / 3_600_000).toInt() }
    }
    val leaving by home.leaving.collectAsStateWithLifecycle()
    val settings = remember(link, update, offline, returned, leaving) {
        Settings(
            name = home.store.name,
            server = home.store.host,
            connection = when (val it = link) {
                Link.State.On -> "已连接"
                Link.State.Off, Link.State.Connecting -> "正在连接…"
                is Link.State.Broken -> it.why.words
            },
            connected = link !is Link.State.Broken,
            offline = offline,
            payments = home.store.payments,
            notifications = Permissions.notifications(activity),
            background = Permissions.background(activity),
            autostart = Permissions.hasAutostart(activity),
            update = updateText(update, BuildConfig.VERSION_NAME),
            leaving = leaving,
        )
    }
    val actions = SettingsActions(
        reconnect = home.link::poke,
        payments = payments,
        notifications = askNotifications,
        background = { Permissions.askBackground(activity) },
        autostart = { Permissions.askAutostart(activity) },
        update = {
            val ready = update as? Updater.State.Ready
            if (ready != null) activity.startActivity(Updater.installer(activity, ready.file)) else home.scope.launch { home.updater.look(fetch = true) }
        },
        unpair = { home.scope.launch { home.unpair() } },
    )
    Told(account, "设置", back = back) { SettingsScreen(settings, actions) }
}

@Composable
private fun PaymentsPage(home: Home, account: Account, activity: MainActivity, returned: Int, back: () -> Unit) {
    var on by remember { mutableStateOf(home.store.payments) }
    val changed by account.payments.changed.collectAsStateWithLifecycle()
    val seen by produceState(emptyList<dev.personalagent.payments.Payments.Seen>(), changed) {
        value = withContext(Dispatchers.IO) { account.payments.seen() }
    }
    val allowed = remember(returned) { PaymentListener.allowed(activity) }
    Told(account, "付款自动记账", back = back) {
        PaymentsScreen(on, allowed, seen, remember(seen) { Instant.now() }, ZoneId.systemDefault(), {
            on = it
            home.store.payments = it
            if (it) PaymentListener.look()
        }) { Permissions.askReadingNotifications(activity) }
    }
}
