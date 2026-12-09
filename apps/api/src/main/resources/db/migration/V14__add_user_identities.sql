-- Sign-in identities from an external OpenID Connect provider (Amazon Cognito,
-- ADR-002), each linked to one internal user.
--
-- users.id stays the internal ID: orders.user_id and every ownership check keep
-- using it, so linking an identity changes nothing that is already stored. The
-- provider authenticates; users.role still decides USER or ADMIN.
--
-- An identity is the pair (issuer, subject): the provider's issuer URL and its
-- immutable user ID (the token's sub), never the email address, which the user
-- can change and which another person may register. Both columns compare
-- byte-for-byte (ascii_bin): OpenID Connect defines sub as a case-sensitive
-- string of at most 255 ASCII characters.
--
-- UNIQUE (issuer, subject): one identity links to at most one user, also when
-- two links are attempted at the same time (the second insert fails).
-- UNIQUE (user_id, issuer): a user has at most one identity per provider.
CREATE TABLE user_identities (
    id         BIGINT       NOT NULL AUTO_INCREMENT PRIMARY KEY,
    user_id    BIGINT       NOT NULL,
    issuer     VARCHAR(255) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    subject    VARCHAR(255) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    created_at TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uk_user_identities_issuer_subject UNIQUE (issuer, subject),
    CONSTRAINT uk_user_identities_user_issuer UNIQUE (user_id, issuer),
    CONSTRAINT fk_user_identities_user FOREIGN KEY (user_id) REFERENCES users (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
