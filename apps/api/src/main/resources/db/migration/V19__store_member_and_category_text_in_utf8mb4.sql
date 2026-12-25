-- V2 and V3 named no character set, so categories and users took the default of
-- the database. That is not utf8mb4 on the Demo's RDS, and a member with a
-- Japanese name could not sign up (#247). Every other table names utf8mb4.
--
-- CONVERT keeps the rows, the lengths and the UNIQUE key on users.email, and
-- also changes the default that later columns of the table take.
ALTER TABLE users CONVERT TO CHARACTER SET utf8mb4;
ALTER TABLE categories CONVERT TO CHARACTER SET utf8mb4;
