package com.example.workoutmate

import java.util.ArrayDeque
import kotlin.math.abs
import kotlin.math.min

/**
 * Production-style candidate counter for jump rope.
 *
 * Unlike the old zero-crossing counter, it:
 *  - locks the torso scale for the session
 *  - estimates feet-together vs alternating over the last 1.2 s
 *  - fuses hip and higher-foot candidates when alternating
 *  - rejects candidates with too little local amplitude
 *
 * The caller still applies the pause/resume and lower-body-motion gates.
 */
class StyleCandidateCounter {

    private data class Sample(
        val t: Float,
        val hip: Float,
        val top: Float?,
        val diff: Float?
    )

    private class CrossingDetector(private val threshold: Float) {
        private var smoothed: Float? = null
        private var baseline: Float? = null
        private var above = false
        private var lastAt = -1f

        fun reset() {
            smoothed = null
            baseline = null
            above = false
            lastAt = -1f
        }

        fun update(value: Float?, t: Float): Boolean {
            if (value == null) return false
            val previous = smoothed
            if (previous == null) {
                smoothed = value
                baseline = value
                return false
            }
            val nextSmoothed = 0.60f * value + 0.40f * previous
            val nextBaseline = 0.12f * nextSmoothed + 0.88f * (baseline ?: nextSmoothed)
            smoothed = nextSmoothed
            baseline = nextBaseline
            val centered = nextSmoothed - nextBaseline
            val wasAbove = above
            if (centered > threshold) {
                above = true
            } else if (centered < -0.5f * threshold) {
                above = false
            }
            if (above && !wasAbove && (lastAt < 0f || t - lastAt >= REFRACTORY_S)) {
                lastAt = t
                return true
            }
            return false
        }
    }

    private val samples = ArrayDeque<Sample>()
    private val hipDetector = CrossingDetector(HIP_THRESHOLD)
    private val topDetector = CrossingDetector(TOP_THRESHOLD)
    private var lastEventAt = -1f
    private var styleAlternating = false
    private var styleKnown = false
    private var pendingStyle: Boolean? = null
    private var pendingStyleAt = 0f

    var lastAmplitude: Float = 0f
        private set

    var isAlternating: Boolean = false
        private set

    fun reset() {
        samples.clear()
        hipDetector.reset()
        topDetector.reset()
        lastEventAt = -1f
        styleAlternating = false
        styleKnown = false
        pendingStyle = null
        pendingStyleAt = 0f
        lastAmplitude = 0f
        isAlternating = false
    }

    /** @return true when a validated jump candidate should be counted. */
    fun update(landmarks: PoseFrame, lockedTorso: Float?, nowMs: Long): Boolean {
        val t = nowMs / 1000f
        val hip = PoseSignal.extract(landmarks, 0.5f, lockedTorso) ?: return false
        val legs = PoseSignal.extractLegSignals(landmarks, 0.2f, lockedTorso)
        val sample = Sample(t, hip, legs?.top, legs?.diff)
        samples.addLast(sample)
        while (samples.isNotEmpty() && t - samples.first.t > STYLE_WINDOW_S) {
            samples.removeFirst()
        }
        updateStyle()

        val hipEvent = hipDetector.update(hip, t)
        val topEvent = topDetector.update(legs?.top, t)
        val selected = if (styleAlternating) hipEvent || topEvent else hipEvent
        if (!selected) return false
        if (lastEventAt >= 0f && t - lastEventAt < REFRACTORY_S) return false

        val source: String = if (styleAlternating && topEvent && !hipEvent) "top" else "hip"
        val values = samples
            .filter { it.t >= t - EVENT_AMPLITUDE_WINDOW_S }
            .mapNotNull { if (source == "top") it.top else it.hip }
        val amplitude = amplitude(values)
        lastAmplitude = amplitude
        if (amplitude < MIN_EVENT_AMPLITUDE) return false

        lastEventAt = t
        return true
    }

    private fun updateStyle() {
        if (samples.size < 8) return
        val hipValues = samples.map { it.hip }
        val hipRange = amplitude(hipValues)
        val diffs = samples.mapNotNull { it.diff }
        if (hipRange < STYLE_MIN_HIP_RANGE || diffs.size < 6) return
        val ratio = amplitude(diffs) / hipRange

        if (!styleKnown) {
            styleKnown = true
            styleAlternating = ratio >= STYLE_ENTER
            isAlternating = styleAlternating
            return
        }
        val desired = if (styleAlternating) {
            if (ratio <= STYLE_EXIT) false else styleAlternating
        } else {
            if (ratio >= STYLE_ENTER) true else styleAlternating
        }
        if (desired == styleAlternating) {
            pendingStyle = null
            return
        }
        val t = samples.last.t
        if (pendingStyle != desired) {
            pendingStyle = desired
            pendingStyleAt = t
            return
        }
        if (t - pendingStyleAt < STYLE_HOLD_S) return
        styleAlternating = desired
        isAlternating = desired
        pendingStyle = null
    }

    private fun amplitude(values: List<Float>): Float {
        if (values.isEmpty()) return 0f
        val sorted = values.sorted()
        val low = sorted[((sorted.size - 1) * 0.05f).toInt()]
        val high = sorted[((sorted.size - 1) * 0.95f).toInt()]
        return abs(high - low)
    }

    companion object {
        private const val REFRACTORY_S = 0.2f
        private const val HIP_THRESHOLD = 0.028f
        private const val TOP_THRESHOLD = 0.020f
        private const val MIN_EVENT_AMPLITUDE = 0.05f
        private const val EVENT_AMPLITUDE_WINDOW_S = 0.6f
        private const val STYLE_WINDOW_S = 1.2f
        private const val STYLE_ENTER = 0.55f
        private const val STYLE_EXIT = 0.42f
        private const val STYLE_HOLD_S = 0.6f
        private const val STYLE_MIN_HIP_RANGE = 0.03f
    }
}
