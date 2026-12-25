package dk.ternedal.modelrig.ui

/** The screens of the app itself. The names are also what is tested in ScreenBackTest. */
internal enum class Screen { Splash, Setup, Chat, Convos, Models, Knowledge, Schedules, Audit, ControlCenter, CloudPicker, VoiceCloudPicker, RigStatus, Devices, Memories, QrScan, Onboarding }

/** What this phone has access to, as it is stored. Setup and Back share one of these. */
internal data class SourceAccess(val rig: Boolean = false, val cloud: Boolean = false) {
    val any: Boolean get() = rig || cloud
}

/**
 * Where Android's own Back goes: the same place as the arrow on the screen. Null leaves the app.
 * No `else`: a new screen does not compile until someone has said where Back goes from it.
 */
internal fun backFrom(screen: Screen, hasSource: Boolean): Screen? = when (screen) {
    Screen.Splash, Screen.Chat, Screen.Onboarding -> null
    // Without a rig or a cloud key there is no chat to go to.
    Screen.Setup -> if (hasSource) Screen.Chat else null
    Screen.QrScan, Screen.ControlCenter -> Screen.Setup
    Screen.Convos, Screen.Models, Screen.Knowledge, Screen.Schedules, Screen.Audit, Screen.CloudPicker,
    Screen.VoiceCloudPicker, Screen.RigStatus, Screen.Devices, Screen.Memories,
    -> Screen.Chat
}
