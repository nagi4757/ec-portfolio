package com.nagi4757.ec.api.payment.application

/** What an automatic reconciliation of one payment or refund found (ADR-004 B5). */
enum class ReconcileOutcome {
    /** The outcome is recorded (now or before) and the order finalised from it. */
    SETTLED,

    /** The provider answered: the payment is still open in the customer's hands. */
    OPEN,

    /** No decision: no usable answer, a check failed, or the provider is still working. */
    UNDECIDED,

    /** Not this database's: another database or test run shares the provider account. */
    NOT_OURS
}
