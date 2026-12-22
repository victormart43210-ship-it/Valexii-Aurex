package ai.valexii.medaurus.synthetic

class ContainmentGuard {
    fun evaluateStaticOnly(): String = "OCTAGONAL_LATCHED_CONTAINMENT"
}

object OctagonalLatchPolicy {
    const val BINARY_EXECUTION_FORBIDDEN: Boolean = true
    const val AUTHORITY_STATE: String = "HOLD"
}
