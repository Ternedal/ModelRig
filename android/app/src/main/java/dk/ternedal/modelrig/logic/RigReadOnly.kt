package dk.ternedal.modelrig.logic

import dk.ternedal.modelrig.net.ConversationGoneException

/**
 * U1-S3c (P1.1 on #2629): the one check every sending path makes, against the database and
 * not the screen, before anything for a conversation leaves the phone (text, tools, document
 * chat, cloud, voice, a confirmation card, a retry). A conversation the rig reported deleted
 * is read-only here: the check throws a local [ConversationGoneException] (`fromRig = false`:
 * nothing was sent, nothing new is known about the rig).
 */
object RigReadOnly {
    fun check(isRigDeleted: (Long?) -> Boolean, convId: Long?) {
        if (convId != null && isRigDeleted(convId)) throw ConversationGoneException(fromRig = false)
    }
}
