-- PAY.JP webhook inbox and automatic reconciliation (ADR-004 B5).
--
-- The version is provisional, like V16 and V17: the open Cognito PRs take V14 and
-- V15, and the PAY.JP changes take V16 and V17. The number is confirmed against main
-- when this is merged.
--
-- payjp_webhook_events: one row per event id PAY.JP delivered. Only what identifies
-- the event and its processing is stored, never the payload: the payload's data is
-- the resource itself, and a payment flow event carries the flow's client secret.
--
--   event_id     the event id; the unique key is the de-duplication
--   event_type   the type the delivery named, used to skip types that change nothing
--   livemode     the mode the delivery named
--   resource_id  the data.id the delivery named. Only a hint for skipping work that
--                is already settled locally; anything acted on is first confirmed by
--                PAY.JP's own copy of the event
--   status       PENDING: to be processed. DONE: processed. IGNORED: nothing to do
--                (another mode, a type that changes nothing, not ours). FAILED: the
--                attempts ran out; left for an operator
--   attempts, next_attempt_at
--                a worker claims a row by moving next_attempt_at forward and counting
--                the attempt before it works on it, so a worker that dies mid-way
--                leaves the row to be retried after the backoff, and a row that keeps
--                failing stops after the configured number of attempts
--   last_error   a short code, never a message or a body
CREATE TABLE payjp_webhook_events (
    id              BIGINT PRIMARY KEY AUTO_INCREMENT,
    event_id        VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    event_type      VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    livemode        BOOLEAN NOT NULL,
    resource_id     VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NULL,
    status          VARCHAR(16) NOT NULL,
    attempts        INT NOT NULL DEFAULT 0,
    next_attempt_at TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    last_error      VARCHAR(64) NULL,
    received_at     TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    processed_at    TIMESTAMP(6) NULL,
    CONSTRAINT uk_payjp_webhook_events_event_id UNIQUE (event_id),
    CONSTRAINT chk_payjp_webhook_events_status
        CHECK (status IN ('PENDING', 'DONE', 'IGNORED', 'FAILED')),
    CONSTRAINT chk_payjp_webhook_events_attempts CHECK (attempts >= 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE INDEX idx_payjp_webhook_events_due
    ON payjp_webhook_events (status, next_attempt_at);

-- reconcile_checks, reconcile_next_at: the automatic reconciliation's schedule for
-- an attempt. A check is claimed by moving reconcile_next_at forward and counting it
-- before the provider is asked, so a pass that dies mid-way never repeats at once,
-- and an attempt that stays undecided is checked with a growing interval and at most
-- the configured number of times. The checks only look up; nothing here allows a
-- request to be sent.
ALTER TABLE payment_attempts
    ADD COLUMN reconcile_checks INT NOT NULL DEFAULT 0,
    ADD COLUMN reconcile_next_at TIMESTAMP(6) NULL;

ALTER TABLE refund_attempts
    ADD COLUMN reconcile_checks INT NOT NULL DEFAULT 0,
    ADD COLUMN reconcile_next_at TIMESTAMP(6) NULL;

-- A webhook names the flow or the refund; these find the attempt that holds it.
CREATE INDEX idx_payment_attempts_external_payment_id
    ON payment_attempts (external_payment_id);

CREATE INDEX idx_refund_attempts_external_refund_id
    ON refund_attempts (external_refund_id);
