package com.nagi4757.ec.api.integration

import org.testcontainers.containers.MariaDBContainer

/**
 * MariaDB with the default character set of the Demo's RDS. The image itself defaults to
 * utf8mb4, which hides a table that names no character set: it takes latin1 on the Demo and
 * cannot store Japanese there (#247).
 */
class DemoMariaDb : MariaDBContainer<DemoMariaDb>("mariadb:10.11") {
    init {
        withCommand("--character-set-server=latin1", "--collation-server=latin1_swedish_ci")
    }
}
