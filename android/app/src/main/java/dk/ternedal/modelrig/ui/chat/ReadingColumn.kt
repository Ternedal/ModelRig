package dk.ternedal.modelrig.ui.chat

import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.layout.wrapContentWidth
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp

/**
 * U5-V7a: the conversation on a wide screen (tablet, phone on its side). Lines stop at [WIDTH],
 * about 75 characters, and the column is centred. A narrower screen looks exactly as before:
 * every limit here is the smaller of the old one and the column's.
 */
internal object ReadingColumn {
    val WIDTH: Dp = 640.dp
    val EDGE: Dp = 12.dp

    /** The space on each side of the column when [available] is what the conversation has. */
    fun side(available: Dp): Dp = maxOf(EDGE, (available - WIDTH) / 2)

    /** The user's bubble and media: 78 % of the screen, or of the column. */
    fun bubble(screenWidthDp: Int): Dp = minOf((screenWidthDp * 0.78f).dp, WIDTH * 0.78f)

    /** Kaliv's text: 93 % of the screen, or the whole column. */
    fun answer(screenWidthDp: Int): Dp = minOf((screenWidthDp * 0.93f).dp, WIDTH)
}

/** The messages. The list itself keeps the full width, so it also scrolls from the margins. */
@Composable
internal fun ReadingList(
    state: LazyListState,
    modifier: Modifier = Modifier,
    content: LazyListScope.() -> Unit,
) {
    BoxWithConstraints(modifier) {
        LazyColumn(
            state = state,
            modifier = Modifier.fillMaxSize(),
            contentPadding = PaddingValues(horizontal = ReadingColumn.side(maxWidth), vertical = 10.dp),
            content = content,
        )
    }
}

/** What stands under the messages (field, cards) follows the same column, edges included. */
internal fun Modifier.readingColumn(): Modifier =
    fillMaxWidth()
        .wrapContentWidth(Alignment.CenterHorizontally)
        .widthIn(max = ReadingColumn.WIDTH + ReadingColumn.EDGE * 2)
        .fillMaxWidth()
