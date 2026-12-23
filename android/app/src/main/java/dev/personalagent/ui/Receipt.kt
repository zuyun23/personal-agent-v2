package dev.personalagent.ui

import org.json.JSONObject

/** What was stored for the user, written by the server and not by the model, with a way back. */
data class Receipt(val id: Long, val text: String, val undone: Boolean, val canUndo: Boolean) {
    companion object {
        fun of(json: JSONObject) =
            Receipt(json.getLong("id"), json.getString("text"), json.getBoolean("undone"), json.getBoolean("can_undo"))
    }
}
