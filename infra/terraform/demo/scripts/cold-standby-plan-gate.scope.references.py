#!/usr/bin/env python3
"""What the plan gate tools read from the Demo root, for the scope test.

Prints one line per finding, from the exporter, the gate and the suite:

  PATH <repository path>   a Demo file (or, with /x, a directory) one of them names
  TERRAFORM <file>         a Demo Terraform file the exporter or the gate names
  UNREVIEWED <role> <call> a call that reads or copies a whole directory and is
                           not one of the reviewed calls below

A read through a name not written in these files needs a directory-wide call,
which shows up as UNREVIEWED until it is reviewed here.
"""
import ast
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
DEMO = SCRIPTS.parent
SOURCES = {"exporter": "cold-standby-plan-export.py", "gate": "cold-standby-plan-gate.py", "suite": "cold-standby-plan-test.py"}
# The whole-directory reads and copies, by their exact source text.
REVIEWED = {
    "exporter": {'shutil.copytree(DEMO / asset, directory / asset)', 'directory.glob("*.tfstate*")'},
    "gate": set(),
    # The P3-r source copies every Demo Terraform file; the exporter and the gate
    # then read their own names back from the copy.
    "suite": {'ORIGINAL.exporter.DEMO.glob("*.tf")', 'shutil.copy2(path, demo / path.name)',
              'shutil.copytree(ORIGINAL.exporter.DEMO / asset, demo / asset)'},
}
# The console root the exporter writes in its own temporary directory.
NOT_DEMO = {"main.tf"}
DIRECTORY_CALLS = {"glob", "rglob", "iterdir", "listdir", "scandir", "walk", "copytree", "copy", "copy2", "copyfile"}


def scan(role, text):
    tree = ast.parse(text)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in DIRECTORY_CALLS:
            # ast.walk is the syntax tree walk, not a directory read.
            if ast.get_source_segment(text, node.func.value) != "ast":
                segment = ast.get_source_segment(text, node)
                if segment not in REVIEWED[role]:
                    yield "UNREVIEWED %s %s" % (role, " ".join(segment.split()))
        if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
            continue
        value = node.value
        if not value or value in NOT_DEMO or "\n" in value or ".." in value or value.startswith("/"):
            continue
        if role != "suite" and value.endswith(".tf") and "/" not in value:
            yield "TERRAFORM " + value
        # A file of the Demo root or of scripts/, a directory of the Demo root, or a
        # path below scripts/ ("fixtures/..."). A bare word such as "ssm" is not
        # taken for scripts/ssm.
        if set(value) <= {".", "/"}:
            continue
        if (DEMO / value).is_file() or ((DEMO / value).is_dir() and value != "scripts"):
            yield "PATH infra/terraform/demo/%s%s" % (value, "/x" if (DEMO / value).is_dir() else "")
        if (SCRIPTS / value).is_file() or ("/" in value and (SCRIPTS / value).exists()):
            yield "PATH infra/terraform/demo/scripts/%s%s" % (value, "/x" if (SCRIPTS / value).is_dir() else "")


def main():
    for role, name in SOURCES.items():
        for line in scan(role, (SCRIPTS / name).read_text()):
            print(line)


if __name__ == "__main__":
    main()
