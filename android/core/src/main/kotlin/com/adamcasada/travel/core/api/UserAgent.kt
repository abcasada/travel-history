package com.adamcasada.travel.core.api

/** The User-Agent every request sends: the app and its version, nothing about the person (rule 13). */
fun userAgent(versionName: String): String = "TravelCompanion/$versionName"
