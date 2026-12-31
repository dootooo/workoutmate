package com.example.workoutmate

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.PI
import kotlin.math.sin

class RopeSwingCounterTest {
    private fun countSwing(
        rateHz: Double,
        seconds: Double = 12.0,
        amplitude: Float = 0.12f,
        noise: Float = 0f
    ): Int {
        val counter = RopeSwingCounter()
        var count = 0
        val frames = (seconds * 30).toInt()
        repeat(frames) { i ->
            val t = i / 30.0
            val signal = 2f + amplitude * sin(2.0 * PI * rateHz * t).toFloat() +
                noise * sin(2.0 * PI * 11.3 * t).toFloat()
            if (counter.updateSignal(signal, (t * 1000).toLong())) count++
        }
        return count
    }

    @Test
    fun countsFastCadenceAround220PerMinute() {
        // 220/min = 3.67 Hz, the cadence that defeated the old peak counter.
        val count = countSwing(rateHz = 220.0 / 60.0, noise = 0.02f)
        assertTrue("expected 40..44, was $count", count in 40..44)
    }

    @Test
    fun countsNormalAndFastCadences() {
        val normal = countSwing(rateHz = 2.0)
        val fast = countSwing(rateHz = 3.5)
        assertTrue("normal cadence undercounted: $normal", normal in 21..24)
        assertTrue("fast cadence undercounted: $fast", fast in 39..43)
    }

    @Test
    fun ignoresSmallLandmarkJitter() {
        assertEquals(0, countSwing(rateHz = 3.67, amplitude = 0.012f))
        // Peak-to-peak is 0.024 torso units, below the 0.035 swing floor.
        assertEquals(0, countSwing(rateHz = 1.5, amplitude = 0.012f))
    }

    @Test
    fun countsLowAmplitudeFastCadence() {
        // Short child doing fast, low-bounce jumps: peak-to-peak is only about
        // 0.04 torso units, with a little landmark noise on top.
        val count = countSwing(rateHz = 3.5, amplitude = 0.02f, noise = 0.004f)
        assertTrue("low-amplitude fast cadence undercounted: $count", count in 38..42)
    }

    @Test
    fun smallMovementAfterRealJumpsDoesNotKeepCounting() {
        val counter = RopeSwingCounter()
        var strong = 0
        var now = 0L
        // Eight seconds of full-amplitude jumps at 180/min.
        repeat(240) {
            val t = it / 30.0
            if (counter.updateSignal(2f + .12f * sin(2.0 * PI * 3.0 * t).toFloat(), now)) strong++
            now += 33L
        }
        assertTrue("warm-up jumps were not recognized: $strong", strong >= 21)
        // Let the final real landing swing finish before measuring the quiet tail.
        repeat(30) {
            counter.updateSignal(2f, now)
            now += 33L
        }
        val beforeNoise = strong
        // Afterwards the child is merely shifting weight: visible jitter, no jump.
        repeat(240) {
            val t = it / 30.0
            val micro = .008f * sin(2.0 * PI * 3.67 * t).toFloat() +
                .004f * sin(2.0 * PI * 7.1 * t).toFloat()
            if (counter.updateSignal(2f + micro, now)) strong++
            now += 33L
        }
        assertEquals(beforeNoise, strong)
    }

    @Test
    fun anchorUsesHeadShouldersAndBothHips() {
        val points = MutableList(MoveNetIndex.COUNT) { PosePoint(.5f, .5f, .9f) }
        for (i in 0..4) points[i] = PosePoint(.5f, .20f, .9f)
        points[MoveNetIndex.LEFT_SHOULDER] = PosePoint(.45f, .35f, .9f)
        points[MoveNetIndex.RIGHT_SHOULDER] = PosePoint(.55f, .35f, .9f)
        points[MoveNetIndex.LEFT_HIP] = PosePoint(.46f, .65f, .9f)
        points[MoveNetIndex.RIGHT_HIP] = PosePoint(.54f, .65f, .9f)
        // anchor=(.2+.35+.65+.65)/4=.4625; torso=.30 -> 1.54167
        val value = RopeSwingCounter.anchorSignal(PoseFrame(points), .30f)
        assertNotNull(value)
        assertEquals(1.5417f, value!!, .0002f)
        points[MoveNetIndex.RIGHT_HIP] = PosePoint(.54f, .65f, .1f)
        assertEquals(null, RopeSwingCounter.anchorSignal(PoseFrame(points), .30f))
    }

    @Test
    fun resetForgetsCadenceMemoryAndHistory() {
        val counter = RopeSwingCounter()
        for (i in 0 until 180) {
            val t = i / 30.0
            counter.updateSignal(2f + .12f * sin(2.0 * PI * 3.0 * t).toFloat(), (t * 1000).toLong())
        }
        assertTrue(counter.lastAmplitude > 0f)
        counter.reset()
        assertEquals(0f, counter.lastAmplitude, 0f)
        assertFalse(counter.updateSignal(2.0f, 1000L))
    }
}
