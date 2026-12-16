-- Members who sign up with Amazon Cognito have no password in this database
-- (ADR-002): Cognito holds it. Their password_hash is NULL, never a dummy
-- value, and the legacy sign-in refuses a user without one. Existing BCrypt
-- hashes are kept as they are.
ALTER TABLE users
    MODIFY password_hash VARCHAR(255) NULL;
