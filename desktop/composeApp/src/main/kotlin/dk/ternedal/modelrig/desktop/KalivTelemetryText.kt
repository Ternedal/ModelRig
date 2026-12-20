package dk.ternedal.modelrig.desktop

/**
 * The one place where the desktop writes VRAM and gigabyte text (#2656 review P2-N1b).
 *
 * A figure can only be shown as a [MeasuredGigabytes], and that type can only be made from a
 * value the rig reported. workflow_agent3_pkt8_integration_chrome.py refuses "VRAM" or "GB"
 * text anywhere else in the desktop sources and a literal number handed to the factories,
 * and DesktopChromeSafetyTest reads every page as one text, so a figure split over several
 * text nodes is seen too.
 */
@JvmInline
internal value class MeasuredGigabytes private constructor(val value: Double) {
    companion object {
        /** Bytes from a rig response (model list, model sizes). */
        fun fromRigBytes(bytes: Long): MeasuredGigabytes = MeasuredGigabytes(bytes / 1_000_000_000.0)

        /** Gigabytes from rig telemetry. */
        fun fromRigTelemetry(gigabytes: Double): MeasuredGigabytes = MeasuredGigabytes(gigabytes)
    }
}

internal const val VRAM_NOT_MEASURED = "VRAM ikke målt"

internal fun gigabytesText(size: MeasuredGigabytes): String = "%.1f GB".format(size.value)

internal fun modelVramText(size: MeasuredGigabytes): String = "%.1f GB VRAM".format(size.value)

internal fun vramUsageText(used: MeasuredGigabytes, total: MeasuredGigabytes, format: (Double) -> String): String =
    "VRAM ${format(used.value)} / ${format(total.value)} GB"

/** A gigabyte figure the rig reported as text in its audit fields (shown as given). */
internal fun rigReportedGigabytesText(label: String, reported: String): String = "$label: $reported GB"
