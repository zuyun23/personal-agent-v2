package dev.personalagent

import android.app.Application
import android.content.Context
import dev.personalagent.payments.PaymentsAt
import java.time.Instant

open class App : Application(), PaymentsAt {
    lateinit var home: Home
        private set

    override fun onCreate() {
        super.onCreate()
        home = make()
        val system = Thread.getDefaultUncaughtExceptionHandler()
        Thread.setDefaultUncaughtExceptionHandler { thread, error ->
            home.crashes.note(error, Home.VERSION)
            // The system ends the app as before.
            system?.uncaughtException(thread, error)
        }
        home.begin()
    }

    protected open fun make() = Home(this)

    override val paymentsWanted get() = home.store.payments && home.store.paired

    override fun payment(app: String, title: String?, text: String?, at: Instant) = home.payment(app, title, text, at)
}

val Context.home: Home get() = (applicationContext as App).home
