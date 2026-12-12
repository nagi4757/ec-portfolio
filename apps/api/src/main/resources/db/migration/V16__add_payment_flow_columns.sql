-- PAY.JP Payment Flow checkout (ADR-004).
--
-- The version is provisional. The open Cognito PRs take V14 and V15, and Flyway
-- refuses a version older than the newest applied one, so this file keeps V16 and
-- its number is confirmed against main when it is merged.
--
-- provider: the provider an attempt belongs to. Every existing row was written by
-- the mock gateway, which is why it is the default.
--
-- provider_request_key, provider_request_sent_at: the idempotency key of the
-- provider-side create and the time it was first sent. Both are written before the
-- request leaves, so an unknown outcome can be resolved by re-sending the same key
-- while the provider still keeps it, and an operator can see what was sent and when.
-- The payment flow id itself goes into the existing external_payment_id.
--
-- provider_request_state: whether that create may be sent (again). NULL: never
-- sent. SENT: a request owns the send, or ended without recording an answer.
-- RESENDABLE: the last answer allows the same key again (502 / 503 / 504, network,
-- idempotency_timeout). BLOCKED: the answer must not be replayed (500,
-- idempotency_conflict); only a lookup or reconciliation resolves the attempt.
-- A send is claimed only from NULL or RESENDABLE, so at most one request is in
-- flight, and nothing moves a row out of BLOCKED.
ALTER TABLE payment_attempts
    ADD COLUMN provider VARCHAR(16) NOT NULL DEFAULT 'mock',
    ADD COLUMN provider_request_key VARCHAR(255) COLLATE utf8mb4_bin NULL,
    ADD COLUMN provider_request_sent_at TIMESTAMP(6) NULL,
    ADD COLUMN provider_request_state VARCHAR(16) NULL;

ALTER TABLE payment_attempts
    ADD CONSTRAINT chk_payment_attempts_provider CHECK (provider IN ('mock', 'payjp')),
    ADD CONSTRAINT chk_payment_attempts_provider_request_state
        CHECK (provider_request_state IN ('SENT', 'RESENDABLE', 'BLOCKED'));
