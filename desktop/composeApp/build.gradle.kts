import org.jetbrains.compose.desktop.application.dsl.TargetFormat

plugins {
    kotlin("jvm")
    kotlin("plugin.compose")
    kotlin("plugin.serialization")
    id("org.jetbrains.compose")
}

repositories {
    google()
    mavenCentral()
    maven("https://maven.pkg.jetbrains.space/public/p/compose/dev")
}

dependencies {
    implementation(compose.desktop.currentOs)
    implementation(compose.material3)
    implementation("org.jetbrains.kotlinx:kotlinx-serialization-json:1.13.0")
    // QR-parring, rig-siden. SAMME artefakt som Android-appen bruger til at
    // LAESE koden — her bruges den til at SKRIVE den. Ren Java, ingen
    // Android/Play Services-binding.
    implementation("com.google.zxing:core:3.6.0")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-core:1.11.0")
    // SQLite-first, per project convention. Android uses its built-in SQLite;
    // plain JVM needs an explicit embedded driver -- this is that driver, not a
    // server (no network, single file, no separate process). Version verified
    // against Maven Central 2026-07-04.
    implementation("org.xerial:sqlite-jdbc:3.55.0.0")
    // Windows DPAPI bridge. jna-platform brings the matching core JNA artifact;
    // no secret or encryption key is implemented in application code.
    implementation("net.java.dev.jna:jna-platform:5.19.1")

    testImplementation(kotlin("test"))
}

compose.desktop {
    application {
        mainClass = "dk.ternedal.modelrig.desktop.MainKt"
        nativeDistributions {
            // Only Deb declared: this project ships desktop as OS-native UBER
            // JARS (packageUberJarForCurrentOS in CI), never native installers.
            // Dmg/Msi were template leftovers -- and Dmg's config-time
            // validation rejects any 0.x version outright (verified locally),
            // which forced the jar filenames to lie about the app version
            // ("1.0.0" on every release). Deb accepts 0.x, so keeping just it
            // lets packageVersion tell the truth.
            targetFormats(TargetFormat.Deb)
            packageName = "Kaliv"
            packageVersion = "2.0.23"
        }
    }
}

kotlin {
    jvmToolchain(21)
}

// CI shows why a test failed, not only where (#2657: a Windows-only UiContrastTest failure was
// reported as "AssertionError at UiContrastTest.kt:209" with its list of texts hidden).
tasks.withType<Test>().configureEach {
    testLogging { exceptionFormat = org.gradle.api.tasks.testing.logging.TestExceptionFormat.FULL }
}
