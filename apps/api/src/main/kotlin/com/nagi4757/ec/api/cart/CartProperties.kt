package com.nagi4757.ec.api.cart

import org.springframework.boot.context.properties.ConfigurationProperties

/**
 * @property store where the carts are: `valkey` or `dynamodb`. Anything else, an empty
 *   value included, stops the start-up: a setting that was lost must not show every
 *   member an empty cart from the other store.
 */
@ConfigurationProperties("app.cart")
data class CartProperties(
    val store: String = VALKEY,
    val dynamodb: DynamoDbSettings = DynamoDbSettings()
) {
    /** @property endpoint a local DynamoDB container, for development and tests only; empty: Amazon DynamoDB. */
    data class DynamoDbSettings(
        val table: String = "",
        val region: String = "",
        val endpoint: String = ""
    )

    init {
        check(store == VALKEY || store == DYNAMODB) { "app.cart.store must be '$VALKEY' or '$DYNAMODB'" }
    }

    /** @param deployed whether a deployed profile (`demo`, `prod`) is active. */
    fun validatedDynamoDb(deployed: Boolean): DynamoDbSettings {
        check(TABLE.matches(dynamodb.table)) { "app.cart.dynamodb.table must be a table name" }
        check(REGION.matches(dynamodb.region)) { "app.cart.dynamodb.region must be an AWS region" }
        check(dynamodb.endpoint.isEmpty() || !deployed) { "app.cart.dynamodb.endpoint is for local containers only" }
        return dynamodb
    }

    companion object {
        const val VALKEY = "valkey"
        const val DYNAMODB = "dynamodb"
        private val TABLE = Regex("[a-zA-Z0-9_.-]{3,255}")
        private val REGION = Regex("[a-z]{2}(-[a-z]+)+-[0-9]")
    }
}
