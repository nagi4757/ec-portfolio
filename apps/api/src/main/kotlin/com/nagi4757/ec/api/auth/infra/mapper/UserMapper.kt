package com.nagi4757.ec.api.auth.infra.mapper

import org.apache.ibatis.annotations.Insert
import org.apache.ibatis.annotations.Mapper
import org.apache.ibatis.annotations.Options
import org.apache.ibatis.annotations.Param
import org.apache.ibatis.annotations.Select
import org.apache.ibatis.annotations.Update
import java.util.Date

@Mapper
interface UserMapper {
    @Select(
        """
        SELECT id, email, password_hash, name, role, created_at
        FROM users
        WHERE id = #{id}
        """
    )
    fun selectById(id: Long): UserRecord?

    @Select(
        """
        SELECT id, email, password_hash, name, role, created_at
        FROM users
        WHERE email = #{email}
        LIMIT 1
        """
    )
    fun selectByEmail(email: String): UserRecord?

    /**
     * Takes a row lock on the user for the rest of the transaction.
     *
     * Checkout serialises on this: without it, two requests from the same customer
     * can each look for an in-flight payment, each find none, and each start a
     * charge. Locking the user is enough because every reservation for that customer
     * has to pass through here first.
     */
    @Select(
        """
        SELECT id
        FROM users
        WHERE id = #{id}
        FOR UPDATE
        """
    )
    fun lockById(id: Long): Long?

    @Insert(
        """
        INSERT INTO users (email, password_hash, name, role, created_at)
        VALUES (#{email}, #{passwordHash,jdbcType=VARCHAR}, #{name}, #{role}, #{createdAt})
        """
    )
    @Options(useGeneratedKeys = true, keyProperty = "id")
    fun insert(record: UserRecord): Int

    @Update(
        """
        UPDATE users
        SET email = #{email}
        WHERE id = #{id}
        """
    )
    fun updateEmail(@Param("id") id: Long, @Param("email") email: String): Int
}

data class UserRecord(
    var id: Long? = null,
    var email: String? = null,
    var passwordHash: String? = null,
    var name: String? = null,
    var role: String? = null,
    var createdAt: Date? = null
)
