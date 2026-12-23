plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
    id("io.github.takahirom.roborazzi")
}

/** What differs from one installation to another comes from outside: see build.sh. */
fun given(name: String, otherwise: String) = System.getenv(name)?.ifBlank { null } ?: otherwise

android {
    namespace = "dev.personalagent"
    compileSdk = 35
    buildToolsVersion = "35.0.0"

    defaultConfig {
        applicationId = given("APP_ID", "dev.personalagent")
        minSdk = 26
        targetSdk = 35
        // Set by release.sh. A plain build is older than any release.
        versionCode = given("APP_CODE", "1").toInt()
        versionName = given("APP_NAME", "0.1")
        // The name of what is stored on the phone, and of the keys.
        buildConfigField("String", "STORE", "\"${given("APP_STORE", "agent")}\"")
        // The home screen finds the app by this name.
        manifestPlaceholders["launcher"] = given("APP_LAUNCHER", "dev.personalagent.Launcher")
    }
    buildTypes {
        release {
            // The key in the Docker volume: the same one for every build, or Android would not
            // take the next version for this app.
            signingConfig = signingConfigs.getByName("debug")
            isMinifyEnabled = false
        }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions { jvmTarget = "17" }
    buildFeatures {
        compose = true
        buildConfig = true
    }
    // Calls an older Android does not have. The tests cannot find them: they run on the
    // computer's Java, which has them all.
    lint {
        checkOnly += "NewApi"
        abortOnError = true
        textReport = true
    }
    testOptions {
        // Robolectric draws the pages as pictures without a phone or an emulator.
        unitTests.isIncludeAndroidResources = true
        unitTests.isReturnDefaultValues = true
        unitTests.all {
            it.maxHeapSize = "1400m"
            it.maxParallelForks = 2
            it.systemProperty("robolectric.graphicsMode", "NATIVE")
            it.systemProperty("robolectric.pixelCopyRenderMode", "hardware")
            // Google's copy of Maven Central; the original soon refuses files this large.
            it.systemProperty("robolectric.dependency.repo.id", "central-mirror")
            it.systemProperty("robolectric.dependency.repo.url", "https://maven-central.storage-download.googleapis.com/maven2")
            // They are for looking at, not compared with earlier ones.
            it.systemProperty("roborazzi.test.record", "true")
            it.testLogging.exceptionFormat = org.gradle.api.tasks.testing.logging.TestExceptionFormat.FULL
            // Always, for the tests against a real server: Gradle cannot see that it changed.
            it.outputs.upToDateWhen { System.getenv("AGENT_SERVER").isNullOrBlank() }
        }
    }
}

dependencies {
    // Licences: Apache 2.0 (androidx, Compose, OkHttp, coroutines, Roborazzi), BSD (JSch) and
    // MIT (Robolectric, for tests).
    val compose = platform("androidx.compose:compose-bom:2024.12.01")
    implementation(compose)
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.foundation:foundation")
    implementation("androidx.compose.material3:material3")
    implementation("androidx.activity:activity-compose:1.9.3")
    implementation("androidx.core:core-ktx:1.13.1")
    implementation("com.github.mwiede:jsch:0.2.21")
    implementation("com.squareup.okhttp3:okhttp:4.12.0")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.9.0")
    testImplementation(compose)
    testImplementation("junit:junit:4.13.2")
    testImplementation("com.squareup.okhttp3:mockwebserver:4.12.0")
    testImplementation("org.json:json:20240303")
    testImplementation("androidx.compose.ui:ui-test-junit4")
    testImplementation("org.robolectric:robolectric:4.14.1")
    testImplementation("io.github.takahirom.roborazzi:roborazzi:1.39.0")
    testImplementation("io.github.takahirom.roborazzi:roborazzi-compose:1.39.0")
    testImplementation("org.jetbrains.kotlinx:kotlinx-coroutines-test:1.9.0")
    debugImplementation("androidx.compose.ui:ui-test-manifest")
}
