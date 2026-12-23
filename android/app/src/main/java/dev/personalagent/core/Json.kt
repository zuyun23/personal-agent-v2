package dev.personalagent.core

import org.json.JSONArray
import org.json.JSONObject

/** Null for null, for what is not there, and for nothing but spaces. */
fun JSONObject.text(name: String): String? = if (isNull(name)) null else getString(name).ifBlank { null }

fun JSONObject.list(name: String): List<JSONObject> = optJSONArray(name)?.objects().orEmpty()

fun JSONArray.objects(): List<JSONObject> = List(length()) { getJSONObject(it) }

fun JSONArray.strings(): List<String> = List(length()) { getString(it) }

fun json(vararg pairs: Pair<String, Any?>): JSONObject =
    JSONObject().apply { pairs.forEach { (name, value) -> put(name, value ?: JSONObject.NULL) } }
