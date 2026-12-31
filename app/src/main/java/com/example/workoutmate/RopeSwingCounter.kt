package com.example.workoutmate

import kotlin.math.abs
import kotlin.math.sign

/**
 * Camera-only jump-rope counter built around a multi-point vertical anchor.
 *
 * Unlike a single joint peak detector, the anchor averages the head, shoulders
 * and both hips. A swing is only completed after the pose retraces far enough
 * in the opposite direction, so landmark jitter does not become a count.
 * Each jump must contain both an upward and a downward swing with plausible
 * duration, excursion, and similarity to the recent jumping amplitude.
 *
 * The signal is normalised by the torso length captured before the set, which
 * keeps the thresholds usable for children at different distances and speeds.
 */
class RopeSwingCounter {
    private data class Swing(
        val direction: Int,
        val startMs: Long,
        val endMs: Long,
        val amplitude: Float
    )

    private var initialized = false
    private var direction = 0
    private var startY = 0f
    private var startMs = 0L
    private var extremeY = 0f
    private var extremeMs = 0L
    private var previousSwing: Swing? = null
    private var lastCountEndMs = Long.MIN_VALUE
    private val upwardHistory = ArrayDeque<Float>()
    private val downwardHistory = ArrayDeque<Float>()

    /** Excursion of the most recently accepted jump, in locked-torso units. */
    var lastAmplitude: Float = 0f
        private set

    fun reset() {
        initialized = false
        direction = 0
        startY = 0f
        startMs = 0L
        extremeY = 0f
        extremeMs = 0L
        previousSwing = null
        lastCountEndMs = Long.MIN_VALUE
        upwardHistory.clear()
        downwardHistory.clear()
        lastAmplitude = 0f
    }

    /** @return true on the frame that completes one validated jump. */
    fun update(landmarks: PoseFrame, lockedTorso: Float?, nowMs: Long): Boolean {
        val anchor = anchorSignal(landmarks, lockedTorso) ?: return false
        return updateSignal(anchor, nowMs)
    }

    internal fun updateSignal(signal: Float, nowMs: Long): Boolean {
        if (!initialized) {
            initialized = true
            startY = signal
            startMs = nowMs
            extremeY = signal
            extremeMs = nowMs
            return false
        }

        if (direction == 0) {
            val movement = signal - startY
            if (abs(movement) >= REVERSAL) {
                direction = sign(movement).toInt()
                extremeY = signal
                extremeMs = nowMs
            }
            return false
        }

        if (direction > 0) {
            if (signal > extremeY) {
                extremeY = signal
                extremeMs = nowMs
            } else if (extremeY - signal >= REVERSAL) {
                val closed = Swing(1, startMs, extremeMs, extremeY - startY)
                direction = -1
                startY = extremeY
                startMs = extremeMs
                extremeY = signal
                extremeMs = nowMs
                return acceptClosedSwing(closed)
            }
        } else {
            if (signal < extremeY) {
                extremeY = signal
                extremeMs = nowMs
            } else if (signal - extremeY >= REVERSAL) {
                val closed = Swing(-1, startMs, extremeMs, startY - extremeY)
                direction = 1
                startY = extremeY
                startMs = extremeMs
                extremeY = signal
                extremeMs = nowMs
                return acceptClosedSwing(closed)
            }
        }
        return false
    }

    private fun acceptClosedSwing(closed: Swing): Boolean {
        val previous = previousSwing
        previousSwing = closed
        if (closed.direction != 1 || previous == null || previous.direction != -1) {
            return false
        }

        val upward = previous
        val upwardMs = upward.endMs - upward.startMs
        val downwardMs = closed.endMs - closed.startMs
        val cycleMs = closed.endMs - upward.startMs
        if (upwardMs !in HALF_MIN_MS..HALF_MAX_MS ||
            downwardMs !in HALF_MIN_MS..HALF_MAX_MS ||
            cycleMs !in CYCLE_MIN_MS..CYCLE_MAX_MS
        ) {
            return false
        }

        val upAmplitude = upward.amplitude
        val downAmplitude = closed.amplitude
        if (upAmplitude !in MIN_AMPLITUDE..MAX_AMPLITUDE ||
            downAmplitude !in MIN_AMPLITUDE..MAX_AMPLITUDE
        ) {
            return false
        }
        // Remember the shape of this cadence. Once a few real jumps are known,
        // decaying or shuffling motions after a set are too small to be another.
        if (upwardHistory.size >= WARMUP_JUMPS &&
            upAmplitude < ADAPTIVE_ALPHA * upwardHistory.average().toFloat()
        ) {
            return false
        }
        if (downwardHistory.size >= WARMUP_JUMPS &&
            downAmplitude < ADAPTIVE_ALPHA * downwardHistory.average().toFloat()
        ) {
            return false
        }
        if (lastCountEndMs != Long.MIN_VALUE &&
            closed.endMs - lastCountEndMs < CYCLE_MIN_MS
        ) {
            return false
        }

        lastCountEndMs = closed.endMs
        lastAmplitude = minOf(upAmplitude, downAmplitude)
        appendHistory(upwardHistory, upAmplitude)
        appendHistory(downwardHistory, downAmplitude)
        return true
    }

    private fun appendHistory(history: ArrayDeque<Float>, value: Float) {
        history.addLast(value)
        while (history.size > HISTORY_JUMPS) history.removeFirst()
    }

    companion object {
        /**
         * Clean-room implementation of the camera counting strategy observed
         * in the reference app: multi-point vertical displacement, retrace
         * hysteresis, bounded half-cycle timing, and adaptive amplitude.
         * Values are in locked-torso units or milliseconds.
         */
        const val REVERSAL = 0.02f
        // Fast, low-bounce jumps of shorter children can fall well below the
        // old 0.06 gate (about 2.4 cm for a 40 cm torso). Keep the absolute
        // floor low and let the adaptive history gate reject post-set noise.
        const val MIN_AMPLITUDE = 0.035f
        const val MAX_AMPLITUDE = 2.0f
        const val HALF_MIN_MS = 30L
        const val HALF_MAX_MS = 700L
        const val CYCLE_MIN_MS = 140L
        const val CYCLE_MAX_MS = 1300L
        const val ADAPTIVE_ALPHA = 0.36f
        const val WARMUP_JUMPS = 3
        const val HISTORY_JUMPS = 8

        /** Head/shoulder/hip anchor, normalised by the torso locked at start. */
        fun anchorSignal(landmarks: PoseFrame, lockedTorso: Float?): Float? {
            if (landmarks.size < MoveNetIndex.COUNT || lockedTorso == null || lockedTorso < 1e-4f) {
                return null
            }
            val required = intArrayOf(
                MoveNetIndex.LEFT_SHOULDER, MoveNetIndex.RIGHT_SHOULDER,
                MoveNetIndex.LEFT_HIP, MoveNetIndex.RIGHT_HIP
            )
            if (required.any { landmarks[it].visibility < 0.2f }) return null
            val headY = (0..4).sumOf { landmarks[it].y.toDouble() }.toFloat() / 5f
            val shoulderY = (
                landmarks[MoveNetIndex.LEFT_SHOULDER].y +
                    landmarks[MoveNetIndex.RIGHT_SHOULDER].y
                ) / 2f
            val hipY = (
                landmarks[MoveNetIndex.LEFT_HIP].y +
                    landmarks[MoveNetIndex.RIGHT_HIP].y
                ) / 2f
            return (headY + shoulderY + 2f * hipY) / (4f * lockedTorso)
        }
    }
}
