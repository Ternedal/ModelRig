package dk.ternedal.modelrig.timer

import android.app.NotificationManager
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import dk.ternedal.modelrig.net.ClientActionContract

/** The phone's own alarm for a Kaliv timer (#2166 A): fire, cancel before it rings, stop ringing. */
class TimerAlarmReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val id = intent.getStringExtra(KalivTimers.EXTRA_ID) ?: return
        if (!ClientActionContract.isActionId(id)) return
        when (intent.action) {
            KalivTimers.ACTION_FIRE -> KalivTimers.fired(context, id)
            KalivTimers.ACTION_CANCEL -> KalivTimers.cancel(context, id)
            KalivTimers.ACTION_STOP ->
                context.getSystemService(NotificationManager::class.java).cancel(KalivTimers.notificationId(id))
        }
    }
}

/** Alarms do not survive a reboot or an app update; the persisted timers are re-armed here. */
class TimerBootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        when (intent.action) {
            Intent.ACTION_BOOT_COMPLETED, Intent.ACTION_MY_PACKAGE_REPLACED -> KalivTimers.restore(context)
        }
    }
}
