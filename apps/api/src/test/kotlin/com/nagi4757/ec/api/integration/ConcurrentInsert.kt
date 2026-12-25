package com.nagi4757.ec.api.integration

import org.springframework.jdbc.core.JdbcTemplate
import org.springframework.transaction.support.TransactionTemplate
import java.time.Duration
import java.util.concurrent.CompletableFuture
import java.util.concurrent.TimeUnit

/**
 * Lets [second] lose a race for a unique key on [table], the same way every time.
 *
 * [first] inserts the key in a transaction that stays open. [second] runs on another
 * thread: its own look-up does not see the uncommitted row, and its insert waits for
 * this transaction. Only then is the first one committed.
 */
internal fun <T> TransactionTemplate.loseInsertRace(
    jdbcTemplate: JdbcTemplate,
    table: String,
    first: () -> Unit,
    second: () -> T
): T {
    val loser = execute {
        first()
        CompletableFuture.supplyAsync(second).also { awaitInsertInto(jdbcTemplate, table) }
    }
    return loser!!.get(20, TimeUnit.SECONDS)
}

private fun awaitInsertInto(jdbcTemplate: JdbcTemplate, table: String) {
    val deadline = System.nanoTime() + Duration.ofSeconds(20).toNanos()
    while (System.nanoTime() < deadline) {
        val waiting = jdbcTemplate.queryForObject(
            "SELECT COUNT(*) FROM information_schema.processlist WHERE id <> CONNECTION_ID() AND info LIKE ?",
            Int::class.java,
            "%INSERT INTO $table%"
        )
        if (waiting == 1) return
        Thread.sleep(20)
    }
    error("No other connection reached its insert into $table")
}
