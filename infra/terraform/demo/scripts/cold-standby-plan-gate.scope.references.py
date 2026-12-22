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
import errno
import os
from pathlib import Path
import stat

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
# Terraform's working directory: git ignores it, and it is there only in a checkout where
# init or plan ran, so nothing below it is a reference.
WORKING_DIRECTORY = ".terraform"
DIRECTORY_CALLS = {"glob", "rglob", "iterdir", "listdir", "scandir", "walk", "copytree", "copy", "copy2", "copyfile"}


def file_type(directory, value):
    """The type (stat.S_IFMT) of what is at `value` below the open `directory`, None if nothing is or can be there.

    From an open directory, so the checkout's own path does not count towards the path limit: a name that is too long
    here is too long by itself. Not Path.is_file() and the like: Python 3.12 raises there for a string too long to be a
    path (a condition the gate compares, for one), and 3.14 answers False to every error. A path that cannot be read may
    be a reference, so any other error ends the scan."""
    try:
        return stat.S_IFMT(os.stat(value, dir_fd=directory).st_mode)
    except ValueError:  # a NUL, which no path has
        return None
    except OSError as error:
        if error.errno in (errno.ENOENT, errno.ENOTDIR, errno.ENAMETOOLONG):
            return None
        raise


def scan(role, text, demo, scripts):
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
        if set(value) <= {".", "/"} or WORKING_DIRECTORY in value.split("/"):
            continue
        in_demo, in_scripts = file_type(demo, value), file_type(scripts, value)
        if in_demo == stat.S_IFREG or (in_demo == stat.S_IFDIR and value != "scripts"):
            yield "PATH infra/terraform/demo/%s%s" % (value, "/x" if in_demo == stat.S_IFDIR else "")
        if in_scripts == stat.S_IFREG or ("/" in value and in_scripts is not None):
            yield "PATH infra/terraform/demo/scripts/%s%s" % (value, "/x" if in_scripts == stat.S_IFDIR else "")


def main():
    demo, scripts = os.open(DEMO, os.O_RDONLY), os.open(SCRIPTS, os.O_RDONLY)
    for role, name in SOURCES.items():
        for line in scan(role, (SCRIPTS / name).read_text(), demo, scripts):
            print(line)


if __name__ == "__main__":
    main()
