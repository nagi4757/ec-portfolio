#!/usr/bin/env python3
"""Tests for ci-migration-rule.py: the verdict of single files, then the script in throwaway repositories."""
import importlib.util
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parent
SCRIPT = HERE / "ci-migration-rule.py"
ROOT = HERE.parents[2]
spec = importlib.util.spec_from_file_location("ci_migration_rule", SCRIPT)
rule = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rule)

AUTOMATIC = {
    "a new table with rules, an index and a key to an old table": """
        CREATE TABLE reviews (
            id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY, -- one; two
            product_id BIGINT NOT NULL,
            state VARCHAR(8) NOT NULL DEFAULT 'a;b',
            CONSTRAINT uk_reviews UNIQUE (product_id, state),
            CONSTRAINT fk_reviews FOREIGN KEY (product_id) REFERENCES products (id) ON DELETE CASCADE,
            CONSTRAINT chk_reviews CHECK (state IN ('it''s', "b", 'c\\'d'))
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE utf8mb4_bin COMMENT 'x';
        CREATE INDEX idx_reviews ON reviews (state(4), product_id);
        ALTER TABLE reviews ADD CONSTRAINT uk_state UNIQUE (state), ADD CONSTRAINT chk_id CHECK (id > 0);""",
    "nullable columns": "ALTER TABLE orders ADD COLUMN a INT, ADD COLUMN b VARCHAR(9) NULL AFTER a, ADD COLUMN c TEXT DEFAULT NULL FIRST;",
    "columns with a constant default": """ALTER TABLE orders ADD COLUMN a INT NOT NULL DEFAULT 0, ADD COLUMN b DECIMAL(10, 2) UNSIGNED NOT NULL DEFAULT -1.5,
        ADD COLUMN c VARCHAR(9) COLLATE utf8mb4_bin NOT NULL DEFAULT 'it''s; \\'x', ADD COLUMN d BOOLEAN DEFAULT TRUE NOT NULL,
        ADD COLUMN e TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6), ADD COLUMN f TIMESTAMP NULL""",
    "a CHECK on columns of the same file": """alter table orders add column a int not null default 0, add column `b` varchar(9) null;
        ALTER TABLE orders ADD CONSTRAINT chk CHECK (a >= 0 AND (`b` IS NULL OR b IN ('X', 'Y')) AND a NOT BETWEEN 5 AND 6), ADD CHECK (a <> 7)""",
    "a FOREIGN KEY on a nullable column of the same file": """ALTER TABLE orders ADD COLUMN coupon_id BIGINT NULL,
        ADD CONSTRAINT fk FOREIGN KEY (coupon_id) REFERENCES coupons (id) ON DELETE SET NULL ON UPDATE RESTRICT""",
    "indexes that are not unique": "CREATE INDEX i ON orders (status, id);\nALTER TABLE orders ADD INDEX j (status), ADD KEY `k` (`id`);",
    "an existing table to utf8mb4": "alter table users  convert to character set UTF8MB4;\nALTER TABLE `categories` CONVERT TO CHARACTER SET utf8mb4",
    "comments of every kind": "# one\n-- DROP TABLE a;\n--\n/* DROP\nTABLE b; */ CREATE TABLE c (id INT);",
}

# What stops, on which line, and a word of the reason.
STOPS = {
    "INSERT": ("INSERT INTO products (name) VALUES ('a');", 1, "statements"),
    "UPDATE": ("CREATE TABLE a (id INT);\n\nUPDATE orders\nSET a = 1;", 3, "statements"),
    "DELETE": ("DELETE FROM orders;", 1, "statements"),
    "DROP TABLE": ("DROP TABLE orders;", 1, "statements"),
    "TRUNCATE": ("TRUNCATE orders;", 1, "statements"),
    "RENAME TABLE": ("RENAME TABLE a TO b;", 1, "statements"),
    "SET": ("SET foreign_key_checks = 0;", 1, "statements"),
    "a trigger": ("CREATE TRIGGER t BEFORE INSERT ON orders FOR EACH ROW SET NEW.a = 1;", 1, "statements"),
    "IF NOT EXISTS": ("CREATE TABLE IF NOT EXISTS a (id INT);", 1, "statements"),
    "OR REPLACE": ("CREATE OR REPLACE TABLE a (id INT);", 1, "statements"),
    "a table from rows": ("CREATE TABLE a (id INT) AS SELECT id FROM orders;", 1, "statements"),
    "a table from rows without AS": ("CREATE TABLE a (id INT) SELECT (1);", 1, "parentheses"),
    "a table like another": ("CREATE TABLE a LIKE b;", 1, "statements"),
    "an unknown table option": ("CREATE TABLE a (id INT) WITH SYSTEM VERSIONING;", 1, "statements"),
    "a table of another schema": ("CREATE TABLE other.a (id INT);", 1, "statements"),
    "a unique index": ("CREATE UNIQUE INDEX i ON orders (a);", 1, "statements"),
    "a fulltext index": ("CREATE FULLTEXT INDEX i ON orders (a);", 1, "statements"),
    "DROP COLUMN": ("ALTER TABLE orders\n  ADD COLUMN a INT NULL,\n  DROP COLUMN b;", 3, "forms"),
    "DROP CONSTRAINT": ("ALTER TABLE orders DROP CONSTRAINT c;", 1, "forms"),
    "MODIFY": ("ALTER TABLE users MODIFY a VARCHAR(9) NULL;", 1, "forms"),
    "CHANGE": ("ALTER TABLE users CHANGE a b INT;", 1, "forms"),
    "RENAME": ("ALTER TABLE users RENAME TO people;", 1, "forms"),
    "an option of the table": ("ALTER TABLE users ENGINE=MyISAM;", 1, "forms"),
    "another character set": ("ALTER TABLE users CONVERT TO CHARACTER SET latin1;", 1, "forms"),
    "utf8, which holds less": ("ALTER TABLE users CONVERT TO CHARACTER SET utf8;", 1, "forms"),
    "utf8mb3": ("ALTER TABLE users CONVERT TO CHARACTER SET utf8mb3;", 1, "forms"),
    "the default of the server": ("ALTER TABLE users CONVERT TO CHARACTER SET DEFAULT;", 1, "forms"),
    "utf8mb4 with a collation": ("ALTER TABLE users CONVERT TO CHARACTER SET utf8mb4 COLLATE utf8mb4_bin;", 1, "forms"),
    "the default of the table only": ("ALTER TABLE users DEFAULT CHARACTER SET utf8mb4;", 1, "forms"),
    "an option without CONVERT": ("ALTER TABLE users CHARACTER SET = utf8mb4;", 1, "forms"),
    "one column to utf8mb4": ("ALTER TABLE users MODIFY name VARCHAR(255) CHARACTER SET utf8mb4 NOT NULL;", 1, "forms"),
    "utf8mb4 after another clause": ("ALTER TABLE users ADD COLUMN a INT NULL,\nCONVERT TO CHARACTER SET utf8mb4;", 2, "forms"),
    "utf8mb4 before another clause": ("ALTER TABLE users CONVERT TO CHARACTER SET utf8mb4,\nADD COLUMN a INT NULL;", 1, "forms"),
    "utf8mb4 for a table that may be missing": ("ALTER TABLE IF EXISTS users CONVERT TO CHARACTER SET utf8mb4;", 1, "forms"),
    "utf8mb4 for the whole database": ("ALTER DATABASE ec CHARACTER SET utf8mb4;", 1, "statements"),
    "utf8mb4 for a column of the same file that is ascii": (
        "ALTER TABLE users ADD COLUMN a VARCHAR(9) CHARACTER SET ascii NULL;\nALTER TABLE users CONVERT TO CHARACTER SET utf8mb4;", 2, "its own"),
    "a column without the word COLUMN": ("ALTER TABLE users ADD a INT;", 1, "forms"),
    "NOT NULL without a default": ("ALTER TABLE orders ADD COLUMN a INT NOT NULL;", 1, "without a default"),
    "NOT NULL with the default NULL": ("ALTER TABLE orders ADD COLUMN a INT NOT NULL DEFAULT NULL;", 1, "without a default"),
    "a bare TIMESTAMP": ("ALTER TABLE orders ADD COLUMN a TIMESTAMP;", 1, "TIMESTAMP"),
    "a default of a function": ("ALTER TABLE orders ADD COLUMN a VARCHAR(36) DEFAULT (UUID());", 1, "forms"),
    "a computed column": ("ALTER TABLE orders ADD COLUMN a INT AS (b + 1) VIRTUAL;", 1, "forms"),
    "SERIAL, which is NOT NULL and UNIQUE": ("ALTER TABLE orders ADD COLUMN a SERIAL;", 1, "forms"),
    "a rule inside of a column": ("ALTER TABLE orders ADD COLUMN a INT NULL UNIQUE;", 1, "forms"),
    "a CHECK of an old column": ("ALTER TABLE orders ADD COLUMN a INT NULL, ADD CONSTRAINT c CHECK (a > 0 OR status = 'x');", 1, "status"),
    "a CHECK that calls a function": ("ALTER TABLE orders ADD COLUMN a INT NULL, ADD CONSTRAINT c CHECK (ABS(a) > 0);", 1, "ABS"),
    "a CHECK of nothing": ("ALTER TABLE orders ADD CONSTRAINT c CHECK (1 = 1);", 1, "CHECK"),
    "a CHECK of a column of another table": (
        "ALTER TABLE users ADD COLUMN a INT NULL;\nALTER TABLE orders ADD CONSTRAINT c CHECK (a > 0);", 2, "CHECK"),
    "a CHECK before its column": ("ALTER TABLE orders ADD CONSTRAINT c CHECK (a > 0), ADD COLUMN a INT NULL;", 1, "CHECK"),
    "a FOREIGN KEY of an old column": ("ALTER TABLE orders ADD CONSTRAINT f FOREIGN KEY (user_id) REFERENCES users (id);", 1, "holds a value"),
    "a FOREIGN KEY of a column with a default": (
        "ALTER TABLE orders ADD COLUMN a BIGINT NOT NULL DEFAULT 1,\nADD CONSTRAINT f FOREIGN KEY (a) REFERENCES users (id);", 2, "holds a value"),
    "a FOREIGN KEY of a new and an old column": (
        "ALTER TABLE orders ADD COLUMN a INT NULL, ADD FOREIGN KEY (a, user_id) REFERENCES users (a, id);", 1, "holds a value"),
    "a FOREIGN KEY that deletes orders": (
        "ALTER TABLE orders ADD COLUMN a INT NULL, ADD FOREIGN KEY (a) REFERENCES users (id) ON DELETE CASCADE;", 1, "deletes"),
    "UNIQUE of a new column with a default": (
        "ALTER TABLE orders ADD COLUMN a INT NOT NULL DEFAULT 0, ADD CONSTRAINT u UNIQUE (a);", 1, "UNIQUE"),
    "UNIQUE of a new nullable column": ("ALTER TABLE orders ADD COLUMN a INT NULL, ADD UNIQUE KEY u (a);", 1, "UNIQUE"),
    "removing from a table of the same file": ("CREATE TABLE a (id INT, b INT);\nALTER TABLE a DROP COLUMN b;", 2, "other than adding"),
    "an executable comment": ("CREATE TABLE a (id INT) /*!50100 ENGINE=InnoDB */;", 1, "executable comment"),
    "a MariaDB comment": ("/*M!100100 DROP TABLE a */;", 1, "executable comment"),
    "a placeholder": ("CREATE TABLE ${name} (id INT);", 1, "placeholder"),
    "-- without a space": ("CREATE TABLE a (id INT);--1", 1, "not followed by a space"),
    "a comment that does not end": ("CREATE TABLE a (id INT); /* DROP", 1, "does not end"),
    "a string that does not end": ("CREATE TABLE a (id INT) COMMENT 'x;", 1, "does not end"),
    "parentheses that do not match": ("CREATE TABLE a (id INT;", 1, "parentheses"),
    "an empty file": ("-- nothing\n", 1, "no statement"),
    "DELIMITER": ("DELIMITER //\nCREATE TABLE a (id INT)//", 1, "statements"),
}


class Verdicts(unittest.TestCase):
    def test_automatic(self):
        for name, sql in AUTOMATIC.items():
            with self.subTest(name):
                self.assertEqual(rule.judge(sql), [])

    def test_stops(self):
        for name, (sql, line, words) in STOPS.items():
            with self.subTest(name):
                stops = rule.judge(sql)
                self.assertEqual([at for at, _ in stops], [line], stops)
                self.assertIn(words, stops[0][1])

    def test_an_automatic_statement_does_not_hide_a_stop(self):
        for name in STOPS.keys() - {"an empty file"}:
            with self.subTest(name):
                sql = STOPS[name][0]
                self.assertTrue(rule.judge("CREATE INDEX i ON orders (id);\n" + sql + "\n;CREATE TABLE last (id INT);"))

    def test_to_utf8mb4_only_without_characters_of_a_column(self):
        convert = "ALTER TABLE t CONVERT TO CHARACTER SET utf8mb4;"
        for name, earlier in {
            "the default of the table": "CREATE TABLE IF NOT EXISTS t (a VARCHAR(9), b DECIMAL(9, 2)) ENGINE=InnoDB DEFAULT CHARSET=latin1 COLLATE latin1_bin;",
            "a column of another table": "CREATE TABLE u (a VARCHAR(9) COLLATE utf8mb4_bin);\nALTER TABLE u ADD COLUMN t VARCHAR(9) CHARSET ascii NULL;",
            "a comment and a string": "-- COLLATE\nCREATE TABLE t (a VARCHAR(9) DEFAULT 'CHARSET');",
        }.items():
            with self.subTest(name):
                self.assertEqual(rule.judge(convert, [earlier]), [])
        for name, earlier in {
            "a character set in CREATE TABLE": "create table if not exists `T` (a VARCHAR(9) CHARACTER SET ascii, b INT);",
            "a collation in CREATE TABLE": "CREATE TABLE t (a INT, b VARCHAR(9) COLLATE utf8mb4_bin) DEFAULT CHARSET=utf8mb4;",
            "a column that was added later": "CREATE TABLE t (a INT);\nALTER TABLE t\n  ADD COLUMN b VARCHAR(9) CHARSET ascii NULL;",
        }.items():
            with self.subTest(name):
                self.assertIn("its own character set", rule.judge("\n" + convert, ["CREATE TABLE a (b INT);", earlier])[0][1])
                self.assertEqual(rule.judge("\n" + convert, [earlier])[0][0], 2)
        self.assertIn("cannot be read", rule.judge(convert, ["CREATE TABLE t (a INT) /*!50100 COLLATE x */;"])[0][1])

    def test_the_migrations_of_the_repository(self):
        folder = ROOT / rule.MIGRATIONS
        automatic, earlier = set(), []
        for number in range(1, 20):
            text = next(folder.glob("V%d__*.sql" % number)).read_text(encoding="utf-8")
            if not rule.judge(text, earlier):
                automatic.add("V%d" % number)
            earlier.append(text)
        self.assertEqual(automatic, {"V2", "V5", "V8", "V9", "V14", "V16", "V17", "V18", "V19"})
        # The tables whose identifiers compare byte for byte.
        for table in ("payment_attempts", "refund_attempts", "user_identities", "payjp_webhook_events"):
            with self.subTest(table):
                self.assertIn("its own", rule.judge("ALTER TABLE %s CONVERT TO CHARACTER SET utf8mb4;" % table, earlier)[0][1])


class Script(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = pathlib.Path(folder.name)
        self.output = self.root / ".git/output"
        self.summary = self.root / ".git/summary"
        self.git("init", "-q", "-b", "main")
        self.write(rule.PROPERTIES, "server.port=8080\nspring.flyway.enabled=true\n")
        self.write(rule.BUILD_FILE, 'implementation("org.flywaydb:flyway-core:11.7.2")\nimplementation("a:b:1")\n')
        self.write(rule.SOURCES + "/kotlin/App.kt", "class App\n")
        self.write(rule.MIGRATIONS + "/V1__init.sql", "CREATE TABLE a (id INT);\n")
        self.write(rule.MIGRATIONS + "/V3__more.sql", "CREATE TABLE b (id INT);\n")
        self.old = self.commit()

    def git(self, *arguments):
        environment = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
        for role in ("AUTHOR", "COMMITTER"):
            environment.update({"GIT_%s_NAME" % role: "test", "GIT_%s_EMAIL" % role: "test@example.test"})
        return subprocess.run(["git", *arguments], cwd=self.root, env=environment, check=True, capture_output=True, text=True).stdout.strip()

    def write(self, path, text):
        (self.root / path).parent.mkdir(parents=True, exist_ok=True)
        (self.root / path).write_text(text, encoding="utf-8")

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", "change")
        return self.git("rev-parse", "HEAD")

    def run_script(self, old=None, new="HEAD", **environment):
        for file in (self.output, self.summary):
            file.write_text("")
        done = subprocess.run(
            [sys.executable, str(SCRIPT), old or self.old, new], cwd=self.root, capture_output=True, text=True, check=False,
            env={**os.environ, "GITHUB_ACTIONS": "false", "GITHUB_OUTPUT": str(self.output), "GITHUB_STEP_SUMMARY": str(self.summary), **environment})
        return done.returncode, done.stdout + done.stderr, self.output.read_text()

    def verdict(self, verdict, stopped=""):
        code, said, output = self.run_script()
        self.assertEqual((code, output), (0, "migration=%s\nstopped=%s\n" % (verdict, stopped)), said)
        return said

    def test_nothing_changed(self):
        self.write(rule.SOURCES + "/kotlin/App.kt", "class Application\n")
        self.commit()
        self.verdict("none")
        self.assertEqual(self.summary.read_text(), "")

    def test_an_automatic_migration(self):
        self.write(rule.MIGRATIONS + "/V4__c.sql", "CREATE TABLE c (id INT);\n")
        self.commit()
        self.assertIn("V4__c.sql: automatic", self.verdict("automatic"))
        self.assertIn("| `V4__c.sql` | automatic | nothing to stop for |", self.summary.read_text())

    def test_one_stop_among_automatic_ones(self):
        self.write(rule.MIGRATIONS + "/V4__c.sql", "CREATE TABLE c (id INT);\n")
        self.write(rule.MIGRATIONS + "/V5__d.sql", "-- why\nDROP TABLE a;\n")
        self.write(rule.MIGRATIONS + "/V10__e.sql", "DROP TABLE b;\n")
        self.commit()
        self.assertIn("V5__d.sql:2: stop", self.verdict("stop", "V5,V10"))
        code, said, _ = self.run_script(GITHUB_ACTIONS="true")
        self.assertEqual(code, 0)
        self.assertIn("::warning file=%s/V5__d.sql,line=2," % rule.MIGRATIONS, said)

    def test_to_utf8mb4_reads_the_released_and_the_new_migrations(self):
        convert = "ALTER TABLE %s CONVERT TO CHARACTER SET utf8mb4;\n"
        self.write(rule.MIGRATIONS + "/V5__d.sql", convert % "b")
        self.commit()
        self.verdict("automatic")
        self.write(rule.MIGRATIONS + "/V4__c.sql", "ALTER TABLE b ADD COLUMN code CHAR(9) COLLATE ascii_bin NULL;\n")
        self.old = self.commit()
        self.write(rule.MIGRATIONS + "/V6__e.sql", convert % "b")
        self.write(rule.MIGRATIONS + "/V7__f.sql", "ALTER TABLE a ADD COLUMN code CHAR(9) COLLATE ascii_bin NULL;\n")
        self.write(rule.MIGRATIONS + "/V8__g.sql", convert % "a")
        self.commit()
        said = self.verdict("stop", "V6,V8")
        self.assertIn("V6__e.sql:1: stop: a table with a column that names its own", said)

    def test_a_file_that_is_not_a_versioned_migration(self):
        for name in ("R__view.sql", "V4_1__c.sql", "afterMigrate.sql", "V4__c.sql.conf", "more/V4__c.sql"):
            with self.subTest(name):
                self.git("reset", "-q", "--hard", self.old)
                self.write(rule.MIGRATIONS + "/" + name, "CREATE TABLE c (id INT);\n")
                self.commit()
                self.verdict("stop", name.rsplit("/", 1)[-1])

    def test_flyway_settings(self):
        properties = (self.root / rule.PROPERTIES).read_text()
        build = (self.root / rule.BUILD_FILE).read_text()
        for name, path, text in (
            ("a new setting", rule.PROPERTIES, properties + "spring.flyway.out-of-order=true\n"),
            ("switched off", rule.PROPERTIES, properties.replace("enabled=true", "enabled=false")),
            ("another version", rule.BUILD_FILE, build.replace("11.7.2", "12.0.0")),
            ("a profile", "apps/api/src/main/resources/application-demo.yml", "spring:\n  flyway:\n    enabled: false\n"),
            ("code", rule.SOURCES + "/kotlin/App.kt", "import org.flywaydb.core.Flyway\nclass App\n"),
            ("a migration in code", rule.SOURCES + "/kotlin/db/migration/V4__c.kt", "import org.flywaydb.core.api.migration.BaseJavaMigration\n"),
        ):
            with self.subTest(name):
                self.git("reset", "-q", "--hard", self.old)
                self.write(path, text)
                self.commit()
                self.verdict("stop", "flyway")

    def test_code_that_names_flyway_and_changes_elsewhere(self):
        self.write(rule.SOURCES + "/kotlin/App.kt", "import org.flywaydb.core.Flyway\nval clean = false\n")
        self.old = self.commit()
        for text in ("import org.flywaydb.core.Flyway\nval clean = true\n", "class App\n"):
            with self.subTest(text):
                self.write(rule.SOURCES + "/kotlin/App.kt", text)
                self.commit()
                self.verdict("stop", "flyway")

    def test_other_lines_of_the_same_files(self):
        self.write(rule.PROPERTIES, (self.root / rule.PROPERTIES).read_text().replace("8080", "8081"))
        self.write(rule.BUILD_FILE, (self.root / rule.BUILD_FILE).read_text().replace("a:b:1", "a:b:2"))
        self.commit()
        self.verdict("none")

    def test_refused(self):
        def changed(): self.write(rule.MIGRATIONS + "/V1__init.sql", "CREATE TABLE a (id BIGINT);\n")
        def gone(): (self.root / rule.MIGRATIONS / "V1__init.sql").unlink()
        def older(): self.write(rule.MIGRATIONS + "/V2__late.sql", "CREATE TABLE c (id INT);\n")
        def same(): self.write(rule.MIGRATIONS + "/V3__again.sql", "CREATE TABLE c (id INT);\n")
        for change, words in ((changed, "V1__init.sql"), (gone, "V1__init.sql"), (older, "not newer"), (same, "not newer")):
            with self.subTest(change.__name__):
                self.git("reset", "-q", "--hard", self.old)
                change()
                self.commit()
                code, said, output = self.run_script()
                self.assertEqual((code, output), (1, ""), said)
                self.assertIn(words, said)

    def test_what_cannot_be_compared(self):
        self.assertEqual(self.run_script(old="0" * 40)[0], 1)
        self.assertEqual(self.run_script(new="missing")[0], 1)
        self.git("rm", "-q", "-r", rule.MIGRATIONS)
        self.assertEqual(self.run_script(old=self.commit())[0], 1)


if __name__ == "__main__":
    unittest.main()
