package com.nagi4757.ec.api.auth.infra.mapper

import org.apache.ibatis.annotations.Insert
import org.apache.ibatis.annotations.Mapper
import org.apache.ibatis.annotations.Param
import org.apache.ibatis.annotations.Select

@Mapper
interface UserIdentityMapper {
    @Select(
        """
        SELECT u.id AS user_id, u.email, u.role
        FROM user_identities ui
        JOIN users u ON u.id = ui.user_id
        WHERE ui.issuer = #{issuer}
          AND ui.subject = #{subject}
        """
    )
    fun selectLinkedUser(
        @Param("issuer") issuer: String,
        @Param("subject") subject: String
    ): LinkedUserRecord?

    @Insert(
        """
        INSERT INTO user_identities (user_id, issuer, subject)
        VALUES (#{userId}, #{issuer}, #{subject})
        """
    )
    fun insert(
        @Param("userId") userId: Long,
        @Param("issuer") issuer: String,
        @Param("subject") subject: String
    ): Int
}

data class LinkedUserRecord(
    var userId: Long? = null,
    var email: String? = null,
    var role: String? = null
)
