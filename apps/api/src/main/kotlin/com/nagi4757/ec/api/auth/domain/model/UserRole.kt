package com.nagi4757.ec.api.auth.domain.model

enum class UserRole {
    USER,
    ADMIN;

    /** The lower of this role and [other] (USER is lower than ADMIN). */
    fun atMost(other: UserRole): UserRole = minOf(this, other)

    companion object {
        /** A role name from a token; anything unknown counts as the lowest role. */
        fun fromGranted(name: String): UserRole = entries.firstOrNull { it.name == name } ?: USER
    }
}

