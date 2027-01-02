import java.io.File
import java.util.Properties

plugins {
    id("com.android.application")
    kotlin("plugin.compose")
    id("io.github.takahirom.roborazzi")
}

// The historical signing identity is exposed in public Git history.
// This compatibility fallback is temporary: see security migration issue #2269.
// Prefer an external properties file, and never log its contents.
val externalSigningProperties = providers.environmentVariable("KALIV_SIGNING_PROPERTIES_FILE").orNull
val signingPropertiesFile = externalSigningProperties?.let { File(it) }
    ?: rootProject.file("signing/keystore.properties")
if (externalSigningProperties != null) {
    require(signingPropertiesFile.isFile) { "KALIV_SIGNING_PROPERTIES_FILE must point to an existing file" }
}
val ksProps = Properties().apply {
    if (signingPropertiesFile.isFile) signingPropertiesFile.inputStream().use { load(it) }
}
val signingKeystorePath = providers.environmentVariable("KALIV_SIGNING_KEYSTORE_FILE").orNull
if (signingKeystorePath != null) {
    require(externalSigningProperties != null) { "External signing keystore requires KALIV_SIGNING_PROPERTIES_FILE" }
}
if (externalSigningProperties != null) {
    require(signingKeystorePath != null) { "External signing properties require KALIV_SIGNING_KEYSTORE_FILE" }
}
val signingKeystoreFile = signingKeystorePath?.let { File(it) }
    ?: rootProject.file(ksProps.getProperty("storeFile") ?: "signing/modelrig.keystore")
if (signingKeystorePath != null) {
    require(signingKeystoreFile.isFile) { "KALIV_SIGNING_KEYSTORE_FILE must point to an existing file" }
}

android {
    namespace = "dk.ternedal.modelrig"
    // 37, ikke 36: okhttp-android 5.5.0 (og dermed mockwebserver-bumpet i
    // #759) kræver at afhængige projekter kompilerer mod API 37 eller nyere.
    // compileSdk siger kun hvilke API'er koden MÅ bruge -- targetSdk og
    // minSdk er urørte, så hverken runtime-adfærd eller understøttede
    // enheder ændrer sig. Pixel 6a på riggen kører allerede SDK 37
    // (jf. A4-25f-evidensens android_sdk_int).
    compileSdk = 37

    defaultConfig {
        applicationId = "dk.ternedal.modelrig"
        minSdk = 26
        targetSdk = 35
        versionCode = 303          // monotonic, bumped every release (not tied to semver)
        versionName = "2.0.23"
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
    }

    signingConfigs {
        create("modelrig") {
            storeFile = signingKeystoreFile
            storePassword = ksProps.getProperty("storePassword")
            keyAlias = ksProps.getProperty("keyAlias") ?: "modelrig"
            keyPassword = ksProps.getProperty("keyPassword")
        }
    }

    buildTypes {
        debug {
            signingConfig = signingConfigs.getByName("modelrig")
        }
        create("a425f") {
            // Dedicated physical-test app identity. It installs next to normal
            // Kaliv and therefore owns a separate app sandbox, SharedPreferences
            // and AndroidKeyStore namespace. No product pairing state is reused.
            initWith(getByName("debug"))
            applicationIdSuffix = ".a425f"
            versionNameSuffix = "-a425f"
            isDebuggable = true
            matchingFallbacks += listOf("debug")
        }
        release {
            isMinifyEnabled = false
            signingConfig = signingConfigs.getByName("modelrig")
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    buildFeatures {
        buildConfig = true
        compose = true
    }
}

// AGP 9 built-in Kotlin inherits its JVM target from compileOptions above.

android.testOptions {
    unitTests {
        // Robolectric skal bruge rigtige ressourcer (temaer, fonte) til screenshots.
        isIncludeAndroidResources = true
        // Robolectric 4.17 kalder jdk.internal.access.SharedSecrets fra
        // AndroidInterceptors (FileDescriptor.setInt$), som JDK 17+ ikke
        // eksporterer til unnamed modules. Uden flaget fejler alle screenshot-
        // tests med IllegalAccessException (#1866). Gaelder kun test-JVM'en.
        all { it.jvmArgs("--add-exports=java.base/jdk.internal.access=ALL-UNNAMED") }
        // A red test in CI says what was thrown and from where, not the line of the test alone:
        // withTheLastRigGoneToo failed once (2/1-2027) and could not be explained from the log.
        all { it.testLogging.exceptionFormat = org.gradle.api.tasks.testing.logging.TestExceptionFormat.FULL }
    }
}

roborazzi {
    // Baselines bor i traeet og reviewes som enhver anden diff.
    outputDir.set(layout.projectDirectory.dir("src/test/screenshots"))
}

dependencies {
    // QR-parring. To afhaengigheder, begge bevidst valgt smaa:
    //  * zxing core er ren Java uden Android- eller Play Services-binding, og
    //    SAMME artefakt kan baade laese og skrive QR — rig-siden kan bruge den
    //    til at TEGNE koden, telefonen til at laese den.
    //  * CameraX giver et livscyklus-bundet kamera uden at vi skal skrive
    //    Camera2-state selv. Vi tager kun de fire moduler vi bruger.
    implementation("com.google.zxing:core:3.5.4")
    implementation("androidx.camera:camera-core:1.7.0")
    implementation("androidx.camera:camera-camera2:1.7.0")
    implementation("androidx.camera:camera-lifecycle:1.7.0")
    implementation("androidx.camera:camera-view:1.7.0")
    testImplementation("junit:junit:4.13.2")
    // Screenshot-regression: Robolectric 4.17 (SDK 36 + JDK 21) + Roborazzi.
    testImplementation("org.robolectric:robolectric:4.18.1")
    testImplementation("io.github.takahirom.roborazzi:roborazzi:1.79.0")
    testImplementation("io.github.takahirom.roborazzi:roborazzi-compose:1.81.0")
    testImplementation(platform("androidx.compose:compose-bom:2026.12.00"))
    testImplementation("androidx.compose.ui:ui-test-junit4")
    testImplementation("androidx.test.ext:junit:1.3.0")
    debugImplementation("androidx.compose.ui:ui-test-manifest")
    // org.json lives in the Android framework; the unit-test stub throws on
    // every call. StreamContract parses real NDJSON, so the tests need a real
    // implementation on the JVM test classpath.
    testImplementation("org.json:json:20260814")
    // Scheduler client contracts need a real HTTP boundary without relying on
    // JDK-only com.sun.net.httpserver, which is absent from AGP's test compiler.
    testImplementation("com.squareup.okhttp3:mockwebserver:5.5.1")
    val composeBom = platform("androidx.compose:compose-bom:2026.12.00")
    implementation(composeBom)
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.ui:ui-tooling-preview")
    implementation("androidx.activity:activity-compose:1.13.0")
    implementation("androidx.lifecycle:lifecycle-runtime-ktx:2.8.6")
    implementation("com.squareup.okhttp3:okhttp:5.5.1")
    // Videoafspilning i mediegalleriet (ModelRig #2275, godkendt af Anders
    // 28/10-2026): samme bibliotek som SkyPlayer (Media3/ExoPlayer). OkHttp-
    // modulet saa video gaar gennem galleriets egen klient: token kun til den
    // parrede rig, ingen redirects, Range-streaming. Ingen disk-cache.
    implementation("androidx.media3:media3-exoplayer:1.11.1")
    implementation("androidx.media3:media3-datasource-okhttp:1.11.1")
    implementation("androidx.media3:media3-ui:1.11.1")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.11.0")
    // Android 12+ splash. Without this the app only set windowBackground, which
    // the system splash overrides on 12+ -- so on a Pixel there was effectively
    // no branded splash. This API is the supported way to theme it.
    implementation("androidx.core:core-splashscreen:1.2.0")

    // T-044 Control Center UI/accessibility gate. These tests run on a real
    // API-35 emulator in CI because Compose's Accessibility Test Framework
    // integration requires API 34+ and is not supported by Robolectric.
    androidTestImplementation(composeBom)
    androidTestImplementation("androidx.compose.ui:ui-test-junit4")
    androidTestImplementation("androidx.compose.ui:ui-test-junit4-accessibility")
    androidTestImplementation("androidx.test.ext:junit:1.3.0")
    androidTestImplementation("androidx.test:runner:1.7.0")
    debugImplementation("androidx.compose.ui:ui-test-manifest")
}
