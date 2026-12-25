#!/usr/bin/env python3
"""Decides whether the Flyway migrations between two commits can be released without a person.

usage: ci-migration-rule.py <released commit> <new commit>

automatic: every new migration only adds what the released version does not notice, and no statement can fail because of the
rows a table holds. That is CREATE TABLE, and on a table that exists already: ADD COLUMN that is NULL or has a constant
default, a CHECK or FOREIGN KEY on columns added in the same file, and an index that is not unique.
One form changes what is there: ALTER TABLE t CONVERT TO CHARACTER SET utf8mb4, as the only clause, on a table whose columns
name no character set of their own. utf8mb4 holds every text of the other sets, so the values stay. The rows can still make it
fail in one case: two values of a UNIQUE column that are equal in the new collation only.
stop: everything else, and everything this script does not recognize. A stopped migration can be merged; it is released only
after a person has reviewed it. Whether the released version still works is a separate question: ci-migration-compat.py.

Prints the verdict of each file. With GITHUB_OUTPUT: migration=none|automatic|stop and stopped=<versions, comma separated>.
Exit 0 with a verdict; 1 when the commits cannot be compared, or when the API could not start on the released database.
"""
import os
import re
import subprocess
import sys

MIGRATIONS = "apps/api/src/main/resources/db/migration"
SOURCES = "apps/api/src/main"
BUILD_FILE = "apps/api/build.gradle.kts"
PROPERTIES = "apps/api/src/main/resources/application.properties"

NAME = r"`?(\w+)`?"
CLOCK = r"CURRENT_TIMESTAMP(?: ?\( ?\d? ?\))?"
# A default every existing row gets alike. A function call, such as RAND() or UUID(), is not one.
CONSTANT = rf"(?:NULL|TRUE|FALSE|-?\d+(?:\.\d+)?|'s'|{CLOCK})"
TYPE = (
    r"(?:TINYINT|SMALLINT|MEDIUMINT|INT|INTEGER|BIGINT|DECIMAL|NUMERIC|FLOAT|DOUBLE|BOOLEAN|BOOL|CHAR|VARCHAR|BINARY|VARBINARY"
    r"|TINYTEXT|TEXT|MEDIUMTEXT|LONGTEXT|TINYBLOB|BLOB|MEDIUMBLOB|LONGBLOB|DATE|TIME|DATETIME|TIMESTAMP|JSON|UUID)"
    r"(?: ?\( ?\d+(?: ?, ?\d+)? ?\))?(?: UNSIGNED)?"
)
ATTRIBUTE = (
    rf"(?:NOT NULL|NULL|DEFAULT {CONSTANT}|CHARACTER SET \w+|CHARSET \w+|COLLATE \w+|ON UPDATE {CLOCK}|COMMENT 's'|FIRST|AFTER `?\w+`?)"
)
OPTION = (
    r"(?:ENGINE ?=? ?\w+|(?:DEFAULT )?(?:CHARSET|CHARACTER SET) ?=? ?\w+|(?:DEFAULT )?COLLATE ?=? ?\w+|COMMENT ?=? ?'s')"
)
INDEX_COLUMNS = r"\((?:[\w`, ]|\( ?\d+ ?\))+\)"
CREATE_TABLE = re.compile(rf"CREATE TABLE {NAME} ?(\(.*\))((?: {OPTION})*)", re.I)
CREATE_INDEX = re.compile(rf"CREATE INDEX `?\w+`? ON {NAME} ?{INDEX_COLUMNS}", re.I)
ALTER_TABLE = re.compile(rf"ALTER TABLE {NAME} (.+)", re.I)
TO_UTF8MB4 = re.compile(r"CONVERT TO CHARACTER SET utf8mb4", re.I)
OWN_CHARACTERS = re.compile(r"\b(?:CHARACTER SET|CHARSET|COLLATE)\b", re.I)
ADD_COLUMN = re.compile(rf"ADD COLUMN {NAME} ({TYPE})((?: {ATTRIBUTE})*)", re.I)
ADD_INDEX = re.compile(rf"ADD (?:INDEX|KEY) `?\w+`? ?{INDEX_COLUMNS}", re.I)
ADD_CHECK = re.compile(r"ADD (?:CONSTRAINT `?\w+`? )?CHECK ?\((.*)\)", re.I)
ADD_FOREIGN_KEY = re.compile(
    r"ADD (?:CONSTRAINT `?\w+`? )?FOREIGN KEY ?\(([\w`, ]+)\) REFERENCES `?\w+`? ?\([\w`, ]+\)((?: ON (?:DELETE|UPDATE) (?:RESTRICT|NO ACTION|SET NULL|CASCADE))*)",
    re.I,
)
CHECK_WORDS = {"IN", "IS", "NOT", "NULL", "AND", "OR", "BETWEEN", "LIKE", "TRUE", "FALSE"}


class Unreadable(Exception):
    """The text has a form this script does not follow, so nothing in the file is judged."""


def fail(message):
    print("[migration-rule] ERROR: %s" % message, file=sys.stderr)
    sys.exit(1)


def git(*arguments):
    done = subprocess.run(["git", *arguments], capture_output=True, text=True, encoding="utf-8", check=False)
    if done.returncode:
        fail("git %s failed: %s" % (" ".join(arguments[:2]), done.stderr.strip()[-300:]))
    return done.stdout


def show(commit, path):
    return git("show", "%s:%s" % (commit, path))


def without_comments(text):
    """The text at its old length: comments become spaces and the inside of strings becomes s, line breaks stay."""
    if re.search(r"/\*M?!|\$\{", text):
        raise Unreadable("an executable comment or a placeholder")
    out, at = [], 0
    while at < len(text):
        char = text[at]
        end = at + 1
        if text.startswith("--", at) or char == "#":
            if char == "-" and not re.match(r"--(\s|$)", text[at:at + 3]):
                raise Unreadable("-- that is not followed by a space")
            end = text.find("\n", at)
            end = len(text) if end < 0 else end
            out.append(" " * (end - at))
        elif text.startswith("/*", at):
            end = text.find("*/", at) + 2
            if end < 2:
                raise Unreadable("a comment that does not end")
            out.append(re.sub(r"[^\n]", " ", text[at:end]))
        elif char in "'\"":
            while text[end:end + 1] != char:  # A doubled quote reads as two strings side by side; see one_line.
                if end >= len(text):
                    raise Unreadable("a string that does not end")
                end += 2 if text[end] == "\\" else 1
            end += 1
            out.append("'" + re.sub(r"[^\n]", "s", text[at + 1:end - 1]) + "'")
        else:
            out.append(char)
        at = end
    return "".join(out)


def split(text, separator):
    """(offset, part) of the parts between separators that are outside of parentheses and strings."""
    parts, depth, start, quoted = [], 0, 0, False
    for at, char in enumerate(text):
        quoted ^= char == "'"
        if not quoted:
            depth += (char == "(") - (char == ")")
            if depth < 0:
                break
            if char == separator and depth == 0:
                parts.append((start, text[start:at]))
                start = at + 1
    if depth or quoted:
        raise Unreadable("parentheses that do not match")
    parts.append((start, text[start:]))
    return [(offset + len(part) - len(part.lstrip()), part.strip()) for offset, part in parts if part.strip()]


def one_line(sql):
    return re.sub(r"(?:'s*')+", "'s'", re.sub(r"\s+", " ", sql)).strip()


def names(text):
    return [name.strip(" `").lower() for name in text.split(",")]


def has_own_characters(table, texts):
    """Whether a column of this table names a character set or collation, such as ascii_bin for an identifier. CONVERT replaces it."""
    for text in texts:
        for _, raw in split(without_comments(text), ";"):
            found = re.fullmatch(r"(CREATE|ALTER) TABLE (?:IF (?:NOT )?EXISTS )?`?(\w+)`? ?(.*)", one_line(raw), re.I)
            if found and found[2].lower() == table:
                # Behind the columns of CREATE TABLE are the defaults of the table.
                columns = found[3][:found[3].rfind(")")] if found[1].upper() == "CREATE" else found[3]
                if OWN_CHARACTERS.search(columns):
                    return True
    return False


def stop_reason_of_clause(clause, new_columns):
    """Why a clause of ALTER TABLE on a table that exists already stops, or None. Records the columns it adds."""
    column = ADD_COLUMN.fullmatch(clause)
    if column:
        attributes = column[3].upper()
        default = re.search(r" DEFAULT (\S+)", attributes)
        required = " NOT NULL" in attributes
        if required and (not default or default[1] == "NULL"):
            return "a NOT NULL column without a default: the released version cannot insert a row"
        if column[2].upper().startswith("TIMESTAMP") and not default and " NULL" not in attributes:
            return "a TIMESTAMP column that is neither NULL nor has a default: the server decides what it is"
        new_columns[column[1].lower()] = "constant" if default and default[1] != "NULL" else "null"
        return None
    if ADD_INDEX.fullmatch(clause):
        return None
    check = ADD_CHECK.fullmatch(clause)
    if check:
        words = [word for word in re.findall(r"`?\b[A-Za-z_]\w*\b`?", check[1].replace("'s'", "")) if word.upper() not in CHECK_WORDS]
        old = sorted({word for word in words if word.strip("`").lower() not in new_columns})
        return "a CHECK that reads more than the columns this file adds: %s" % ", ".join(old) if old or not words else None
    key = ADD_FOREIGN_KEY.fullmatch(clause)
    if key:
        if any(new_columns.get(name) != "null" for name in names(key[1])):
            return "a FOREIGN KEY on a column that holds a value in the existing rows"
        return "a FOREIGN KEY that deletes or changes existing rows" if "CASCADE" in key[2].upper() else None
    if re.match(r"ADD (?:CONSTRAINT `?\w+`? )?UNIQUE\b", clause, re.I):
        return "a UNIQUE rule on a table that exists already: the rows decide whether it can be added"
    return "not one of the forms that are released automatically"


def judge(text, earlier=()):
    """[(line, reason)] of what stops this migration; empty when it is automatic. `earlier`: the migrations before it."""
    try:
        clean = without_comments(text)
        statements = split(clean, ";")
        if not statements:
            raise Unreadable("no statement")
        new_tables, new_columns, stops = set(), {}, []
        for offset, raw in statements:
            sql = one_line(raw)
            created = CREATE_TABLE.fullmatch(sql)
            altered = ALTER_TABLE.fullmatch(sql)
            if created:
                split(created[2][1:-1], ",")  # One pair of parentheses, not `(id INT) SELECT (1)`.
                new_tables.add(created[1].lower())
            elif altered:
                table = altered[1].lower()
                clauses = split(raw, ",")
                skipped = re.match(r"ALTER\s+TABLE\s+`?\w+`?\s+", clauses[0][1], re.I).end()
                clauses[0] = (clauses[0][0] + skipped, clauses[0][1][skipped:])
                if table not in new_tables and len(clauses) == 1 and TO_UTF8MB4.fullmatch(one_line(clauses[0][1])):
                    if has_own_characters(table, [*earlier, text[:offset]]):
                        stops.append((clean.count("\n", 0, offset) + 1, "a table with a column that names its own character set or collation: CONVERT replaces it"))
                    continue
                for at, clause in clauses:
                    if table in new_tables:  # Empty until the release: any rule can be added.
                        reason = None if re.match(r"ADD\b", clause, re.I) else "a change of a table other than adding to it"
                    else:
                        reason = stop_reason_of_clause(one_line(clause), new_columns.setdefault(table, {}))
                    if reason:
                        stops.append((clean.count("\n", 0, offset + at) + 1, reason))
            elif not CREATE_INDEX.fullmatch(sql):
                stops.append((clean.count("\n", 0, offset) + 1, "not one of the statements that are released automatically"))
        return stops
    except Unreadable as why:
        return [(1, "cannot be read: %s" % why)]


def flyway_changes(old, new):
    """Changes of how Flyway runs, which no judgement of the SQL covers."""
    reasons = []
    found = set()
    for commit in (old, new):
        listed = subprocess.run(
            ["git", "grep", "-l", "-i", "-e", "flyway", commit, "--", SOURCES, ":(exclude)" + MIGRATIONS],
            capture_output=True, text=True, check=False)
        if listed.returncode > 1:
            fail("git grep failed: %s" % listed.stderr.strip()[-300:])
        found |= {line.split(":", 1)[1] for line in listed.stdout.splitlines()}
    for path in sorted(found - {PROPERTIES}):
        if git("diff", "--no-renames", "--name-only", old, new, "--", ":(literal)" + path):
            reasons.append("%s names Flyway and changed" % path)
    for path in (PROPERTIES, BUILD_FILE):
        hunks = git("diff", "--no-renames", "--no-color", "-U0", old, new, "--", path).split("\n@@")[1:]
        if any(re.match(r"[+-].*flyway", line, re.I) for hunk in hunks for line in hunk.splitlines()[1:]):
            reasons.append("%s changes a Flyway line" % path)
    return reasons


def version(path):
    named = re.fullmatch(re.escape(MIGRATIONS) + r"/V(\d+)__\w+\.sql", path)
    return int(named[1]) if named else None


def report(lines, rows, verdict, stopped):
    print("\n".join("[migration-rule] " + line for line in lines))
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            output.write("migration=%s\nstopped=%s\n" % (verdict, ",".join(stopped)))
    if os.environ.get("GITHUB_STEP_SUMMARY") and rows:
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
            summary.write("## Flyway migrations: %s\n\n| File | Release | Why |\n| --- | --- | --- |\n" % verdict)
            summary.write("".join("| `%s` | %s | %s |\n" % row for row in rows) + "\n")


def main(old, new):
    os.chdir(git("rev-parse", "--show-toplevel").strip())
    old, new = (git("rev-parse", "--verify", "--quiet", commit + "^{commit}").strip() for commit in (old, new))
    changed = [line.split("\t") for line in git("diff", "--no-renames", "--name-status", old, new, "--", MIGRATIONS).splitlines()]
    broken = [path for status, path in changed if status != "A"]
    if broken:
        fail("a released migration changed or is gone, so the API would not start: %s" % ", ".join(broken))
    released = [version(path) or 0 for path in git("ls-tree", "-r", "--name-only", old, "--", MIGRATIONS).splitlines()]
    if not released:
        fail("%s has no migration under %s" % (old, MIGRATIONS))

    lines, rows, stopped = [], [], []
    earlier = [show(old, path) for path in git("ls-tree", "-r", "--name-only", old, "--", MIGRATIONS).splitlines()]
    for path in sorted((path for _, path in changed), key=lambda path: (version(path) or 0, path)):
        name, number = path.rsplit("/", 1)[1], version(path)
        if number is None:
            stops = [(1, "not a versioned SQL migration named V<number>__<words>.sql")]
        elif number <= max(released):
            fail("%s is not newer than the released V%d, so Flyway refuses to start" % (name, max(released)))
        else:
            text = show(new, path)
            stops = judge(text, earlier)
            earlier.append(text)
        for line, reason in stops:
            lines.append("%s:%d: stop: %s" % (name, line, reason))
            if os.environ.get("GITHUB_ACTIONS") == "true":
                print("::warning file=%s,line=%d,title=Not released automatically::%s" % (path, line, reason))
        if stops:
            stopped.append("V%d" % number if number else name)
        else:
            lines.append("%s: automatic" % name)
        rows.append((name, "stop" if stops else "automatic", "<br>".join("line %d: %s" % stop for stop in stops) or "nothing to stop for"))
    settings = flyway_changes(old, new)
    for reason in settings:
        lines.append("stop: " + reason)
        rows.append(("Flyway settings", "stop", reason))
    if settings:
        stopped.append("flyway")
    verdict = "stop" if stopped else "automatic" if changed else "none"
    lines.append("%s..%s: %s" % (old[:8], new[:8], verdict))
    report(lines, rows, verdict, stopped)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print(__doc__, file=sys.stderr)
        sys.exit(2)
    main(*sys.argv[1:])
