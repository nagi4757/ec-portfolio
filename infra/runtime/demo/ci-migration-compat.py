#!/usr/bin/env python3
"""Shows that the released API keeps working on the schema of a new one.

usage: ci-migration-compat.py <released commit> <new commit>   (MIGRATION=automatic|stop|none, the verdict of ci-migration-rule.py)

When a release is rolled back, the previous API runs on the migrated database: migrations are never undone. So, with both APIs
built from their commits:
  1. the released commit's own integration tests run with the new migrations added;
  2. the released API fills a database, the new API migrates it, and the released API starts again and serves the old and new rows.
The database holds at least two rows in every table a migration changes, because a rule can fit an empty or one-row table only.

Exit 1 when the released API does not work, when a row changed under MIGRATION=automatic, or when the schema lost or changed
something under it. A text column that went to utf8mb4 and still compares without case is not such a change: it holds what it held.
Needs Docker, Java 21 (JAVA_HOME) and the network for Gradle. Everything it starts is on this computer.
"""
import contextlib
import json
import os
import pathlib
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
import xml.etree.ElementTree

MIGRATIONS = "apps/api/src/main/resources/db/migration"
HISTORY = "flyway_schema_history"
READY_SECONDS = 120
# Tests about the migrations themselves, which count them, say nothing about the released API. They carry the tag; the two names
# are the ones of releases from before the tag.
GRADLE_INIT = """
allprojects { afterEvaluate { tasks.named('integrationTest') {
    options { excludeTags 'migration' }
    filter { excludeTestsMatching '*applies Flyway migrations V1 through*'
             excludeTestsMatching '*migrates existing confirmed orders to preparing*' }
} } }
"""
SCHEMA = {
    "column": """SELECT table_name, column_name, column_type, is_nullable, column_default, extra, character_set_name, collation_name,
        generation_expression FROM information_schema.columns WHERE table_schema = DATABASE()""",
    "index": """SELECT table_name, index_name, seq_in_index, column_name, non_unique, sub_part, index_type
        FROM information_schema.statistics WHERE table_schema = DATABASE()""",
    "key": """SELECT table_name, constraint_name, column_name, ordinal_position, referenced_table_name, referenced_column_name
        FROM information_schema.key_column_usage WHERE table_schema = DATABASE()""",
    "reference": """SELECT table_name, constraint_name, update_rule, delete_rule
        FROM information_schema.referential_constraints WHERE constraint_schema = DATABASE()""",
    "check": "SELECT table_name, constraint_name, check_clause FROM information_schema.check_constraints WHERE constraint_schema = DATABASE()",
    "table": "SELECT table_name, engine, table_collation, table_type FROM information_schema.tables WHERE table_schema = DATABASE()",
}


# Where a column and a table name their character set and collation; the collation is the last of them.
CHARACTERS = {"column": slice(6, 8), "table": slice(2, 3)}


class Failed(Exception):
    pass


def log(message):
    print("[migration-compat] %s" % message, flush=True)


def run(*command, **options):
    done = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", check=False, **options)
    if done.returncode:
        raise Failed("%s failed: %s" % (" ".join(command[:3]), (done.stderr or done.stdout).strip()[-1500:]))
    return done.stdout


def tail(path, lines=60):
    """The end of a log, without the positions of stack traces."""
    text = path.read_text(encoding="utf-8", errors="replace").splitlines()
    return "\n".join([line for line in text if not re.match(r"\s+(at |\.\.\. )", line)][-lines:])


def to_utf8mb4(kind, row, after):
    """Whether only the character set of this column or table changed, to utf8mb4, and both collations ignore case."""
    if kind not in CHARACTERS:
        return False
    place = CHARACTERS[kind]

    def collation(any_row):
        return (any_row[place] or ("",))[-1] or ""

    def others(any_row):
        return any_row[:place.start] + any_row[place.stop:]

    return collation(row).endswith("_ci") and any(
        others(new) == others(row) and re.fullmatch(r"utf8mb4_\w+_ci", collation(new)) for new in after[kind])


def lost(before, after):
    """What of the schema is no longer there as it was: (kind, table, name) of each."""
    return sorted({(kind, row[0], row[1]) for kind in SCHEMA for row in before[kind] - after[kind] if not to_utf8mb4(kind, row, after)})


def changed_tables(before, after):
    """The tables of the old schema that the migrations touched."""
    old = {row[0] for row in before["table"]}
    return sorted({row[0] for kind in SCHEMA for row in before[kind] ^ after[kind]} & old - {HISTORY})


class Services:
    """MariaDB and Redis in containers, the API as a process, all with throwaway credentials."""

    def __init__(self, folder):
        self.folder, self.containers, self.api = folder, [], None
        self.password, self.jwt = secrets.token_hex(16), secrets.token_hex(32)

    def start(self):
        settings = {**os.environ, "MARIADB_ROOT_PASSWORD": self.password, "MARIADB_PASSWORD": self.password}
        # The default of the Demo's RDS, not of the image: a table that names no character set differs between the two (#247).
        self.database = self.container(3306, "-e", "MARIADB_ROOT_PASSWORD", "-e", "MARIADB_PASSWORD", "-e", "MARIADB_USER=ec_user",
                                       "-e", "MARIADB_DATABASE=ec", "mariadb:10.11", "--character-set-server=latin1", "--collation-server=latin1_swedish_ci",
                                       env=settings)
        self.redis = self.container(6379, "redis:7")
        # The image starts a server without TCP first, to create the user; only the final one answers on the port.
        self.wait("MariaDB", lambda: self.sql("SELECT 1", "-h127.0.0.1"))

    def container(self, port, *arguments, **options):
        name = run("docker", "run", "-d", "--rm", "-p", "127.0.0.1::%d" % port, *arguments, **options).strip()
        self.containers.append(name)
        return run("docker", "port", name, str(port)).split()[0].rsplit(":", 1)[1]

    def wait(self, name, ready, alive=lambda: True):
        end = time.monotonic() + READY_SECONDS
        while time.monotonic() < end:
            try:
                if ready():
                    return
            except (Failed, OSError):
                pass
            if not alive():
                break
            time.sleep(0.5)
        raise Failed("%s did not become ready." % name)

    def sql(self, statement, *arguments):
        """The rows as tuples; NULL is None, so it differs from an empty string and from the word."""
        text = run("docker", "exec", "-i", "-e", "MYSQL_PWD=" + self.password, self.containers[0], "mariadb", "-uroot", "--xml",
                   *arguments, "ec", input=statement)
        rows = xml.etree.ElementTree.fromstring(text).iter("row") if text.strip() else ()
        null = "{http://www.w3.org/2001/XMLSchema-instance}nil"
        return [tuple(None if field.get(null) else field.text or "" for field in row) for row in rows]

    def start_api(self, name, jar):
        """Starts the API and waits until it is ready, migrations included."""
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        self.output = self.folder / (name + ".log")
        environment = {
            "PATH": os.environ["PATH"], "SPRING_PROFILES_ACTIVE": "local", "SERVER_PORT": str(self.port), "SERVER_ADDRESS": "127.0.0.1",
            "DB_PORT": self.database, "DB_PASSWORD": self.password, "REDIS_PORT": self.redis, "APP_AUTH_JWT_SECRET": self.jwt,
        }
        with self.output.open("w", encoding="utf-8") as output:
            self.api = subprocess.Popen([java(), "-jar", str(jar)], env=environment, stdout=output, stderr=subprocess.STDOUT)
        self.wait("The %s API" % name, lambda: self.call("GET", "/actuator/health/readiness")[0] == 200, lambda: self.api.poll() is None)

    def stop_api(self):
        if self.api and self.api.poll() is None:
            self.api.terminate()
            try:
                self.api.wait(40)
            except subprocess.TimeoutExpired:
                self.api.kill()
                self.api.wait()

    def close(self):
        self.stop_api()
        if self.containers:
            subprocess.run(["docker", "rm", "-f", "-v", *self.containers], capture_output=True, check=False)

    def call(self, method, path, body=None, token=None, key=None):
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        if key:
            headers["Idempotency-Key"] = key
        request = urllib.request.Request("http://127.0.0.1:%d%s" % (self.port, path), method=method, headers=headers,
                                         data=None if body is None else json.dumps(body).encode())
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                text, status = response.read(), response.status
        except urllib.error.HTTPError as error:
            text, status = error.read(), error.code
        try:
            return status, json.loads(text) if text else None
        except ValueError:
            return status, None

    def expect(self, status, method, path, body=None, token=None, key=None):
        got, answer = self.call(method, path, body, token, key)
        if got != status:
            raise Failed("%s %s answered %s instead of %s." % (method, path, got, status))
        return answer

    def schema(self):
        return {kind: set(self.sql(query)) for kind, query in SCHEMA.items()}

    def rows(self, columns):
        """Every row of the given columns, {table: [column, ...]}."""
        return {table: sorted(self.sql("SELECT %s FROM `%s`" % (", ".join("`%s`" % name for name in names), table)), key=repr)
                for table, names in columns.items()}


def java():
    return str(pathlib.Path(os.environ["JAVA_HOME"], "bin/java")) if os.environ.get("JAVA_HOME") else "java"


class Shop:
    """What a customer and an administrator do. Two of each thing, so no table is left with a single row."""

    ADDRESS = {"recipientName": "Test", "postalCode": "100-0001", "prefecture": "Tokyo", "city": "Chiyoda", "addressLine1": "1-1", "phoneNumber": "0300000000"}

    def __init__(self, services):
        self.services, self.password, self.people, self.seen = services, secrets.token_hex(12), [], {}

    def login(self, email):
        return self.services.expect(200, "POST", "/api/public/auth/login", {"email": email, "password": self.password})["accessToken"]

    def fill(self):
        """Everything through the API; the two tables it only fills with an outside provider get their rows directly."""
        expect, run_id = self.services.expect, uuid.uuid4().hex[:8]
        self.admin = "admin-%s@example.test" % run_id
        customers = ["%s-%s@example.test" % (name, run_id) for name in ("first", "second")]
        for email in [self.admin, *customers]:
            expect(201, "POST", "/api/public/auth/signup", {"email": email, "password": self.password, "name": "Test"})
        self.services.sql("UPDATE users SET role = 'ADMIN' WHERE email = '%s'" % self.admin)
        admin = self.login(self.admin)
        for number in (1, 2):
            expect(201, "POST", "/api/admin/categories", {"name": "Category %s %d" % (run_id, number)}, admin)
        products = [expect(201, "POST", "/api/admin/products", {"name": "Product %s %d" % (run_id, number), "price": 500 * number,
                                                                "stockQuantity": 100}, admin)["id"] for number in (1, 2)]
        for email in customers:
            token = self.login(email)
            orders = []
            for method, status in (("mock:success", 201), ("mock:success", 201), ("mock:success", 201), ("mock:declined", None)):
                for product in products:
                    expect(200, "POST", "/api/user/cart/items", {"productId": product, "quantity": 2}, token)
                body = {"shippingAddress": self.ADDRESS, "paymentMethodId": method}
                if status:
                    orders.append(expect(status, "POST", "/api/user/checkout", body, token, str(uuid.uuid4()))["order"]["id"])
                elif self.services.call("POST", "/api/user/checkout", body, token, str(uuid.uuid4()))[0] >= 500:
                    raise Failed("A declined payment ended in a server error.")
            expect(200, "POST", "/api/user/orders/%d/refund" % orders[0], None, token, str(uuid.uuid4()))
            for state in ("PREPARING", "SHIPPED"):
                expect(200, "PATCH", "/api/admin/orders/%d/status" % orders[1], {"status": state}, admin)
            expect(200, "POST", "/api/user/cart/items", {"productId": products[0], "quantity": 1}, token)
        self.people += customers
        tables = {row[0] for row in self.services.sql(SCHEMA["table"])}
        if "user_identities" in tables:
            self.services.sql("INSERT INTO user_identities (user_id, issuer, subject) SELECT id, 'https://issuer.example.test', email "
                              "FROM users WHERE email LIKE '%%%s%%'" % run_id)
        if "payjp_webhook_events" in tables:
            self.services.sql("INSERT INTO payjp_webhook_events (event_id, event_type, livemode, status) VALUES "
                              "('a%s', 'test', 0, 'DONE'), ('b%s', 'test', 0, 'IGNORED')" % (run_id, run_id))

    def look(self):
        """What the API shows of everything filled so far."""
        expect, admin = self.services.expect, self.login(self.admin)
        seen = {"products": expect(200, "GET", "/api/public/products?size=50"), "categories": expect(200, "GET", "/api/public/categories"),
                "admin orders": expect(200, "GET", "/api/admin/orders?size=100", None, admin)}
        seen["product"] = expect(200, "GET", "/api/public/products/%d" % seen["products"]["items"][0]["id"])
        for email in self.people:
            token = self.login(email)
            seen[email] = [expect(200, "GET", path, None, token) for path in ("/api/user/auth/me", "/api/user/cart", "/api/user/orders")]
            seen[email] += [expect(200, "GET", "/api/user/orders/%d" % order["id"], None, token) for order in seen[email][2]]
            if len(seen[email][2]) < 3:
                raise Failed("The orders of a customer are missing.")
        return seen


def source(commit, folder):
    folder.mkdir()
    archive = folder / "source.tar"
    run("git", "archive", "-o", str(archive), commit, "apps/api")
    run("tar", "-xf", str(archive), "-C", str(folder))
    return folder / "apps/api"


def gradle(project, output, *arguments):
    """Without the Kotlin daemon: two builds at once run out of its memory, and it would outlive this script."""
    command = ["./gradlew", "--no-daemon", "-Pkotlin.compiler.execution.strategy=in-process", *arguments]
    with output.open("w", encoding="utf-8") as stream:
        return subprocess.Popen(command, cwd=project, stdout=stream, stderr=subprocess.STDOUT, start_new_session=True)


def finish(process, output, what):
    if process.wait():
        raise Failed("%s failed:\n%s" % (what, tail(output)))


def the_jar(project, folder):
    jars = [jar for jar in (project / "build/libs").glob("*.jar") if not jar.name.endswith("-plain.jar")]
    if len(jars) != 1:
        raise Failed("Expected one jar in %s." % project)
    return shutil.copy(jars[0], folder / (project.parents[1].name + ".jar"))


def count_tests(project):
    results = [xml.etree.ElementTree.parse(path).getroot() for path in (project / "build/test-results/integrationTest").glob("*.xml")]
    return sum(int(suite.get("tests")) - int(suite.get("skipped")) for suite in results)


def check_rollback(services, jars, verdict, versions):
    services.start()
    shop = Shop(services)
    services.start_api("released", jars["released"])
    shop.fill()
    seen, before = shop.look(), services.schema()
    services.stop_api()
    columns = {}
    for row in sorted(before["column"], key=repr):
        if row[0] != HISTORY:
            columns.setdefault(row[0], []).append(row[1])
    data = services.rows(columns)

    services.start_api("new", jars["new"])
    services.stop_api()
    applied = {row[0] for row in services.sql("SELECT version FROM %s WHERE success = 1" % HISTORY)}
    if not versions <= applied:
        raise Failed("The new API did not apply %s." % ", ".join(sorted(versions - applied)))
    after = services.schema()
    touched = changed_tables(before, after)
    few = [table for table in touched if len(data[table]) < 2]
    if few:
        raise Failed("%s changed but held fewer than two rows, so this shows nothing: add rows to Shop.fill." % ", ".join(few))
    gone = lost(before, after)
    kept = {table: names for table, names in columns.items() if not any(item[0] in ("column", "table") and item[1] == table for item in gone)}
    now = services.rows(kept)
    rewritten = [table for table in kept if now[table] != data[table]]
    for item in gone:
        log("lost or changed: %s %s.%s" % item)
    for table in rewritten:
        log("rows changed: %s" % table)
    if verdict != "stop" and (gone or rewritten):
        raise Failed("ci-migration-rule.py found nothing to stop, but the migration changed what was there. Correct the rule first.")
    log("migrated %d filled tables, changed: %s" % (len(columns), ", ".join(touched) or "none"))

    services.start_api("released-again", jars["released"])
    if shop.look() != seen and not rewritten:
        raise Failed("The released API shows its old data differently after the migration.")
    shop.fill()
    shop.look()
    services.stop_api()
    log("the released API works on the migrated database")


def main(old, new, verdict):
    if verdict not in ("automatic", "stop", "none"):
        raise Failed("MIGRATION has to be automatic, stop or none.")
    os.chdir(run("git", "rev-parse", "--show-toplevel").strip())
    added = run("git", "diff", "--no-renames", "--name-only", "--diff-filter=A", old, new, "--", MIGRATIONS).split()
    versions = {match[1] for match in (re.search(r"/V(\d+)__[^/]+$", path) for path in added) if match}
    folder = pathlib.Path(tempfile.mkdtemp(prefix="migration-compat-"))
    services, running, started = Services(folder), [], time.monotonic()
    try:
        projects = {"released": source(old, folder / "released"), "new": source(new, folder / "new")}
        builds = {name: (gradle(project, folder / (name + "-build.log"), "bootJar"), folder / (name + "-build.log")) for name, project in projects.items()}
        running += [process for process, _ in builds.values()]
        for name, (process, output) in builds.items():
            finish(process, output, "The build of the %s API" % name)
        jars = {name: the_jar(project, folder) for name, project in projects.items()}
        for path in added:
            shutil.copy(projects["new"].parents[1] / path, projects["released"].parents[1] / path)
        log("built both after %d s; new migrations: %s" % (time.monotonic() - started, ", ".join(sorted(versions, key=int)) or "none"))
        (folder / "init.gradle").write_text(GRADLE_INIT)
        output = folder / "tests.log"
        tests = gradle(projects["released"], output, "-I", str(folder / "init.gradle"), "integrationTest")
        running.append(tests)
        check_rollback(services, jars, verdict, versions)
        finish(tests, output, "The integration tests of the released API on the new schema")
        ran = count_tests(projects["released"])
        if not ran:
            raise Failed("No integration test of the released API ran.")
        log("%d integration tests of the released API passed on the new schema" % ran)
        log("passed after %d s" % (time.monotonic() - started))
    except BaseException:
        if services.api and services.api.poll() not in (None, 143, -signal.SIGTERM):
            print(tail(services.output), file=sys.stderr)
        raise
    finally:
        services.close()
        for process in running:
            if process.poll() is None:
                with contextlib.suppress(ProcessLookupError, PermissionError):  # It ended in between.
                    os.killpg(process.pid, signal.SIGTERM)
                process.wait()
        for _ in range(60):  # A stopped Gradle writes its last files for a moment.
            shutil.rmtree(folder, ignore_errors=True)
            if not folder.exists():
                break
            time.sleep(0.5)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print(__doc__, file=sys.stderr)
        sys.exit(2)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    try:
        main(sys.argv[1], sys.argv[2], os.environ.get("MIGRATION", ""))
    except Failed as why:
        print("[migration-compat] FAILED: %s" % why, file=sys.stderr)
        sys.exit(1)
