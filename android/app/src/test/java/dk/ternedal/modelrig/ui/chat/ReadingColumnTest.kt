package dk.ternedal.modelrig.ui.chat

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.material3.Text
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.test.getUnclippedBoundsInRoot
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.onRoot
import androidx.compose.ui.test.performTouchInput
import androidx.compose.ui.test.swipe
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.DpRect
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.width
import dk.ternedal.modelrig.ui.theme.ModelRigTheme
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode

/** U5-V7a: a wide screen gets a centred column; a phone looks as it did. */
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [36])
class ReadingColumnTest {
    @get:Rule
    val compose = createComposeRule()

    // Long enough to fill a line, short enough that all three are on the lowest screen here.
    private val long = "Kaliv svarer med en lang sætning, der skal brydes. ".repeat(6).trim()
    private val question = "Et langt spørgsmål, der også skal brydes. ".repeat(6).trim()
    private val list = LazyListState()

    private fun conversation() {
        compose.setContent {
            ModelRigTheme {
                Column(Modifier.fillMaxSize()) {
                    ReadingList(list, Modifier.weight(1f).fillMaxWidth()) {
                        item { UserMessage(question) }
                        item { AssistantMessage(ChatMessageUi(isUser = false, text = long), Modifier.testTag("answer")) }
                        item {
                            ImageJobBubbleContent(
                                ImageJobPhase.Ended("Billedet kunne ikke laves. ".repeat(4)),
                            )
                        }
                        items(40) { Text("linje $it") }
                    }
                    Box(Modifier.readingColumn().height(60.dp).testTag("field"))
                }
            }
        }
    }

    private fun bounds(tag: String): DpRect = compose.onNodeWithTag(tag).getUnclippedBoundsInRoot()

    private fun near(want: Dp, got: Dp, what: String) = assertEquals(what, want.value, got.value, 1.5f)

    @Test
    fun theOldLimitsHoldUntilTheScreenIsWiderThanTheColumn() {
        for (width in listOf(320, 360, 393, 430, 600, 664)) {
            assertEquals("$width", 12.dp, ReadingColumn.side(width.dp))
        }
        for (width in listOf(320, 360, 393, 430, 600)) {
            assertEquals("$width", (width * 0.78f).dp, ReadingColumn.bubble(width))
            assertEquals("$width", (width * 0.93f).dp, ReadingColumn.answer(width))
        }
        assertEquals(320.dp, ReadingColumn.side(1280.dp))
        assertEquals(640.dp, ReadingColumn.answer(1280))
        assertEquals(499.2f, ReadingColumn.bubble(1280).value, 0.1f)
    }

    @Test
    @Config(qualifiers = "w393dp-h852dp-xxhdpi")
    fun aPhoneKeepsItsEdgesAndItsBubble() {
        conversation()
        near(12.dp, bounds("answer").left, "answer left")
        near((393 * 0.93f).dp, bounds("answer").width, "answer width")
        near(393.dp - 12.dp - 16.dp, compose.onNodeWithText(question).getUnclippedBoundsInRoot().right, "question right")
        near((393 * 0.78f).dp, bounds("image-job-bubble").width, "bubble width")
        near(0.dp, bounds("field").left, "field left")
        near(393.dp, bounds("field").width, "field width")
    }

    @Test
    @Config(qualifiers = "w1280dp-h800dp-land-hdpi")
    fun aTabletOnItsSideReadsInOneCentredColumn() {
        conversation()
        theColumnIsCentredIn(1280.dp)
    }

    @Test
    @Config(qualifiers = "w800dp-h1280dp-port-hdpi")
    fun aTabletUprightReadsInOneCentredColumn() {
        conversation()
        theColumnIsCentredIn(800.dp)
    }

    private fun theColumnIsCentredIn(screen: Dp) {
        val left = (screen - 640.dp) / 2
        near(left, bounds("answer").left, "answer left")
        near(640.dp, bounds("answer").width, "answer width")
        near(left + 640.dp - 16.dp, compose.onNodeWithText(question).getUnclippedBoundsInRoot().right, "question right")
        near(left, bounds("image-job-bubble").left, "bubble left")
        near(499.2f.dp, bounds("image-job-bubble").width, "bubble width")
        // The field's own edge (12 dp) puts its content on the same line as the text.
        near(left - 12.dp, bounds("field").left, "field left")
        near(664.dp, bounds("field").width, "field width")
    }

    @Test
    @Config(qualifiers = "w1280dp-h800dp-land-hdpi")
    fun theListScrollsFromTheMarginToo() {
        conversation()
        compose.onRoot().performTouchInput { swipe(Offset(30f, height * 0.7f), Offset(30f, height * 0.2f)) }
        compose.runOnIdle {
            assertTrue("a swipe in the margin moved nothing", list.firstVisibleItemIndex > 0 || list.firstVisibleItemScrollOffset > 0)
        }
    }
}
