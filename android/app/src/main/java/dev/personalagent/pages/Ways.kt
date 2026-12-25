package dev.personalagent.pages

/** The places in the app. They are text, because the system keeps them while the app is away and
 * notifications carry them: what one is called here must not change. Some say more after a "/". */
object At {
    const val CHAT = "chat"
    const val REMINDERS = "reminders"
    const val ABOUT = "about"
    const val MONEY = "overview"
    const val BOOK = "book"
    const val PEOPLE = "people"
    const val PLANS = "plans"
    const val MEMORY = "memory"
    const val TOPIC = "topic"
    const val SETTINGS = "settings"
    const val PAYMENTS = "payments"

    /** Where a side of the user's life is, by its key. */
    fun side(key: String) = if (key == "money") MONEY else "$TOPIC/$key"
}

/** What can be opened on top of a place, each with the id of what it is about. */
object On {
    const val NOTE = "note"
    const val DAY = "day"
    const val SENTENCES = "sentences"
    const val REMINDER = "reminder"
    const val PLAN = "plan"
    const val EDIT_PLAN = "edit-plan"
    const val ENDED = "ended"
    const val BALANCES = "balances"
    const val BALANCE = "balance"
    const val ENTRY = "entry"
    const val FINDING = "finding"
    const val INTEREST = "interest"
    const val SIDE = "side"
    const val NEW_SIDE = "new-side"

    /** Where something is put. */
    const val PLACE = "place"
}

/** The ways out of a page. No page knows what is there: it is joined in one place. */
class Ways(
    val go: (String) -> Unit = {},
    private val lay: (String) -> Unit = {},
    /** Puts words into the message box, for the user to finish and send. */
    val ask: (String) -> Unit = {},
) {
    fun open(what: String, id: String = "") = lay("$what/$id")
}
