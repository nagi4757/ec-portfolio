#!/usr/bin/env python3
"""Tests for what ci-migration-compat.py concludes, with a fake database and API. The real ones run in the Backend job of every
pull request that brings a migration or changes this check."""
import importlib.util
import pathlib
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("ci_migration_compat", HERE / "ci-migration-compat.py")
compat = importlib.util.module_from_spec(spec)
spec.loader.exec_module(compat)


def schema(*columns, **others):
    found = {kind: set() for kind in compat.SCHEMA}
    found["column"] = {tuple(column.split()) for column in columns}
    found["table"] = {(column[0], "InnoDB") for column in found["column"]}
    found.update(others)
    return found


BEFORE = schema("orders id int", "orders status text", "users id int", "flyway_schema_history version text")
MORE = ("orders id int", "orders status text", "users id int", "flyway_schema_history version text")


class Fake:
    """The released API sees `old`; the new one migrates it to `after` and leaves `rows` behind."""

    def __init__(self, after, rows=None, before=BEFORE, applied=("19",)):
        self.states, self.applied, self.log = [before, after], applied, []
        self.data = {"orders": [("1", "PAID"), ("2", "PAID")], "users": [("1",), ("2",)]}
        self.later = {**self.data, **(rows or {})}

    def start(self): self.log.append("start")
    def start_api(self, name, jar): self.log.append(name)
    def stop_api(self): self.log.append("stop")
    def sql(self, statement): return [(version,) for version in self.applied]
    def schema(self): return self.states.pop(0)
    def rows(self, columns): return {table: (self.data if len(self.states) else self.later)[table] for table in columns}


class Conclusions(unittest.TestCase):
    def check(self, services, verdict="automatic", looks=("same", "same", "more"), versions=("19",)):
        with mock.patch.object(compat, "Shop") as shop, mock.patch.object(compat, "log"):
            shop.return_value.look.side_effect = looks
            compat.check_rollback(services, {"released": "a", "new": "b"}, verdict, set(versions))
            self.assertEqual(shop.return_value.fill.call_count, 2)
        self.assertEqual(services.log, ["start", "released", "stop", "new", "stop", "released-again", "stop"])

    def refused(self, words, *arguments, **options):
        with self.assertRaisesRegex(compat.Failed, words):
            self.check(*arguments, **options)

    def test_only_added(self):
        self.check(Fake(schema(*MORE, "orders memo text", "reviews id int")))

    def test_nothing_added(self):
        self.check(Fake(BEFORE, applied=()), "none", versions=())

    def test_the_migration_did_not_run(self):
        self.refused("did not apply 19", Fake(BEFORE, applied=("18",)))

    def test_something_lost_under_automatic(self):
        for name, after in (
            ("column", schema("orders id int", "users id int", "flyway_schema_history version text")),
            ("type", schema("orders id bigint", "orders status text", "users id int", "flyway_schema_history version text")),
            ("index", schema(*MORE)),
        ):
            before = schema(*MORE, index={("orders", "status", "1")}) if name == "index" else BEFORE
            with self.subTest(name):
                self.refused("Correct the rule", Fake(after, before=before))
                self.refused("Correct the rule", Fake(after, before=before), "none")
                self.check(Fake(after, before=before), "stop")

    def test_rows_changed(self):
        rows = {"orders": [("1", "PAID"), ("2", "DONE")]}
        self.refused("Correct the rule", Fake(schema(*MORE, "orders memo text"), rows))
        self.check(Fake(schema(*MORE, "orders memo text"), rows), "stop", looks=("same", "other", "more"))

    def test_too_few_rows(self):
        services = Fake(schema(*MORE, "orders memo text"))
        services.data = services.later = {"orders": [("1", "PAID")], "users": [("1",), ("2",)]}
        self.refused("orders changed but held fewer", services)
        services = Fake(schema(*MORE, "orders memo text"))
        services.data = services.later = {"orders": [("1", "PAID"), ("2", "PAID")], "users": []}
        self.check(services)

    def test_the_released_api_shows_something_else(self):
        self.refused("shows its old data differently", Fake(schema(*MORE, "orders memo text")), looks=("same", "other", "more"))

    def test_the_verdict_has_to_be_known(self):
        for verdict in ("", "Automatic"):
            with self.assertRaises(compat.Failed):
                compat.main("a", "b", verdict)


if __name__ == "__main__":
    unittest.main()
