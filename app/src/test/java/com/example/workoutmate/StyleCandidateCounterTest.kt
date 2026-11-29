package com.example.workoutmate

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.PI
import kotlin.math.sin

class StyleCandidateCounterTest {

    private fun frame(
        hipY: Double,
        leftAnkleY: Double,
        rightAnkleY: Double,
        leftWristY: Double = 0.45,
        rightWristY: Double = 0.45
    ): PoseFrame {
        val points = ArrayList<PosePoint>(MoveNetIndex.COUNT)
        // Face landmarks.
        points.add(PosePoint(0.50f, 0.10f, 0.9f))
        points.add(PosePoint(0.47f, 0.09f, 0.9f))
        points.add(PosePoint(0.53f, 0.09f, 0.9f))
        points.add(PosePoint(0.44f, 0.10f, 0.9f))
        points.add(PosePoint(0.56f, 0.10f, 0.9f))
        // Shoulders.
        points.add(PosePoint(0.42f, 0.30f, 0.9f))
        points.add(PosePoint(0.58f, 0.30f, 0.9f))
        // Elbows.
        points.add(PosePoint(0.35f, 0.38f, 0.9f))
        points.add(PosePoint(0.65f, 0.38f, 0.9f))
        // Wrists (only used for upper-body negative tests).
        points.add(PosePoint(0.30f, leftWristY.toFloat(), 0.9f))
        points.add(PosePoint(0.70f, rightWristY.toFloat(), 0.9f))
        // Hips.
        points.add(PosePoint(0.44f, hipY.toFloat(), 0.9f))
        points.add(PosePoint(0.56f, hipY.toFloat(), 0.9f))
        // Knees.
        points.add(PosePoint(0.45f, 0.65f, 0.9f))
        points.add(PosePoint(0.55f, 0.65f, 0.9f))
        // Ankles.
        points.add(PosePoint(0.45f, leftAnkleY.toFloat(), 0.9f))
        points.add(PosePoint(0.55f, rightAnkleY.toFloat(), 0.9f))
        return PoseFrame(points)
    }

    @Test
    fun countsFeetTogetherJumps() {
        val counter = StyleCandidateCounter()
        var count = 0
        val fps = 30
        val seconds = 20.0
        val cadence = 2.0
        val frames = (seconds * fps).toInt()
        for (i in 0 until frames) {
            val t = i / fps.toDouble()
            val phase = sin(2 * PI * cadence * t)
            // Both feet move together; torso is locked at 0.20.
            val hipY = 0.50 - 0.035 * phase
            val ankleY = 0.80 - 0.035 * phase
            if (counter.update(frame(hipY, ankleY, ankleY), 0.20f, (t * 1000).toLong())) {
                count++
            }
        }
        assertTrue("feet-together count was $count", count in 34..44)
    }

    @Test
    fun countsAlternatingJumps() {
        val counter = StyleCandidateCounter()
        var count = 0
        val fps = 30
        val seconds = 20.0
        val cadence = 2.0
        val frames = (seconds * fps).toInt()
        for (i in 0 until frames) {
            val t = i / fps.toDouble()
            val phase = sin(2 * PI * cadence * t)
            val hipY = 0.50 - 0.015 * phase
            val left = 0.80 - 0.045 * maxOf(0.0, phase)
            val right = 0.80 - 0.045 * maxOf(0.0, -phase)
            if (counter.update(frame(hipY, left, right), 0.20f, (t * 1000).toLong())) {
                count++
            }
        }
        // The synthetic higher-foot signal has two peaks per cycle, so this
        // test checks that alternating mode is detected and produces events;
        // real-session count accuracy is covered by the Python replay suite.
        assertTrue("alternating mode was not detected", counter.isAlternating)
        assertTrue("alternating count was $count", count in 30..90)
    }

    @Test
    fun standingAndArmMovementDoNotCount() {
        val counter = StyleCandidateCounter()
        var count = 0
        val fps = 30
        for (i in 0 until 30 * 12) {
            val t = i / fps.toDouble()
            // Hips and ankles are stationary; only wrists/arms move.
            val wrist = 0.45 + 0.20 * sin(2 * PI * 1.5 * t)
            if (counter.update(frame(0.50, 0.80, 0.80, wrist, 1.0 - wrist), 0.20f, (t * 1000).toLong())) {
                count++
            }
        }
        assertEquals(0, count)
    }
}
