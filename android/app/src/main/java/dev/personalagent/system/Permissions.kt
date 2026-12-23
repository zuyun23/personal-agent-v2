package dev.personalagent.system

import android.annotation.SuppressLint
import android.content.ActivityNotFoundException
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.PowerManager
import android.provider.Settings
import androidx.core.app.NotificationManagerCompat

/** What the system has to allow for reminders to get through, and where that is done. */
object Permissions {
    fun notifications(context: Context): Boolean = NotificationManagerCompat.from(context).areNotificationsEnabled()

    /** Whether the system leaves the app alone in the background. */
    fun background(context: Context): Boolean =
        context.getSystemService(PowerManager::class.java).isIgnoringBatteryOptimizations(context.packageName)

    /** Xiaomi has a switch of its own, and no way to ask how it stands. */
    fun hasAutostart(context: Context): Boolean =
        context.packageManager.getLaunchIntentForPackage(AUTOSTART.packageName) != null || android.os.Build.MANUFACTURER.equals("xiaomi", true)

    fun askNotifications(context: Context) = open(
        context,
        Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS).putExtra(Settings.EXTRA_APP_PACKAGE, context.packageName),
    )

    // Not for an app store; reminders are what the app is for.
    @SuppressLint("BatteryLife")
    fun askBackground(context: Context) =
        open(context, Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:${context.packageName}")))

    fun askAutostart(context: Context) = open(context, Intent().setComponent(AUTOSTART))

    fun askReadingNotifications(context: Context) = open(context, Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS))

    /** Not every phone has every page of settings; the one about this app is always there. */
    private fun open(context: Context, page: Intent) {
        try {
            context.startActivity(page)
        } catch (_: ActivityNotFoundException) {
            details(context)
        } catch (_: SecurityException) {
            details(context)
        }
    }

    private fun details(context: Context) =
        context.startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:${context.packageName}")))

    private val AUTOSTART =
        ComponentName("com.miui.securitycenter", "com.miui.permcenter.autostart.AutoStartManagementActivity")
}
