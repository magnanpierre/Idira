"""Unit tests for the status page. No FastAPI, no AWS: the rules it must keep are
checked from its source, and what it shows from view.py.

    python3 -m unittest discover -s apps/status -p 'test_*.py'
"""

import ast
import os
import pathlib
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import view  # noqa: E402

HERE = pathlib.Path(__file__).parent
API = ast.parse((HERE / "api.py").read_text(encoding="utf-8"))
ALL_SOURCE = "\n".join(p.read_text(encoding="utf-8") for p in (HERE / "api.py", HERE / "view.py"))
SPEC = {w["id"]: w for w in view.WORKLOADS}


class Rules(unittest.TestCase):
    def test_the_only_post_is_sign_in_and_nothing_else_writes(self):
        routes = []
        for node in ast.walk(API):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for d in node.decorator_list:
                    if isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute) and getattr(d.func.value, "id", "") == "app" and d.func.attr != "on_event":
                        routes.append((d.func.attr, d.args[0].value))
        self.assertEqual(sorted(routes), [("get", "/api/rotation"), ("get", "/api/status"), ("get", "/auth/config"), ("post", "/auth/token")])

    def test_the_rotation_view_passes_only_its_fields(self):
        out = view.rotation_view({"ok": 3, "failed": 1, "password": "x", "secrets_written": {"ehr_tele_a": 5.0, "other": 6.0}}, "ehr_tele_a")
        self.assertEqual(out["aws_written_at"], 5.0)
        self.assertNotIn("password", out)
        self.assertNotIn("secrets_written", out)
        self.assertIsNone(view.rotation_view(None, "ehr_tele_a"))

    def test_no_commands_and_no_database(self):
        imported = {a.name for n in ast.walk(API) if isinstance(n, ast.Import) for a in n.names}
        imported |= {n.module for n in ast.walk(API) if isinstance(n, ast.ImportFrom)}
        self.assertFalse(imported & {"subprocess", "psycopg", "psycopg2", "docker", "pty"})
        code = [n.attr for n in ast.walk(API) if isinstance(n, ast.Attribute)]
        self.assertNotIn("system", code)
        self.assertNotIn("popen", code)
        strings = [n.value for n in ast.walk(API) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
        self.assertFalse([s for s in strings if "pg_authid" in s])

    def test_the_lambda_configuration_is_never_read(self):
        self.assertNotIn("get_function_configuration", ALL_SOURCE)
        self.assertNotIn("get_function(", ALL_SOURCE)


class Workloads(unittest.TestCase):
    def test_nine_workloads(self):
        self.assertEqual(len(view.WORKLOADS), 9)

    def test_health(self):
        self.assertEqual(view.health_of(None), "unreachable")
        self.assertEqual(view.health_of({"last_ok_at": 5, "last_error_at": 9}), "failing")
        self.assertEqual(view.health_of({"last_ok_at": 9, "last_error_at": 5}), "healthy")
        self.assertEqual(view.health_of({}), "up, no work yet")

    def test_mode_and_counters_come_from_the_workload(self):
        r = view.http_row(SPEC["hl7-bridge"], [{"credential_source": "idira", "ok": 4, "failed": 1, "last_ok_at": 9,
                                                 "db_user": "ehr_hl7_b"}])
        self.assertEqual((r["mode"], r["ok"], r["failed"], r["account"]), ("idira", 4, 1, "ehr_hl7_b"))

    def test_unreachable_has_no_mode_and_no_counters(self):
        r = view.http_row(SPEC["hl7-bridge"], [None])
        self.assertEqual((r["mode"], r["health"], r["ok"]), (None, "unreachable", None))

    def test_telehealth_on_a_stored_key_is_today_whatever_account_it_reads(self):
        spec = SPEC["telehealth"]
        synced = view.http_row(spec, [{"credential_source": "idira", "db_user": "ehr_tele_a"}])
        self.assertEqual(synced["mode"], "idira")
        self.assertIn("Secrets Hub", synced["detail"])
        held = view.http_row(spec, [{"credential_source": "static", "db_user": "ehr_tele_a"}])
        self.assertEqual((held["mode"], held["detail"]), ("today", None))

    def test_the_agent_and_mcp_server_are_one_row_and_the_worst_health_shows(self):
        spec = SPEC["prior-auth-agent"]
        up = {"credential_source": "static", "ok": 1, "failed": 0, "last_ok_at": 9}
        self.assertEqual(view.http_row(spec, [up, None])["health"], "unreachable")
        both = view.http_row(spec, [up, dict(up, ok=2)])
        self.assertEqual((both["mode"], both["ok"]), ("today", 3))

    def test_the_agent_on_idira_says_it_does_not_yet_act_for_a_person(self):
        spec = SPEC["prior-auth-agent"]
        up = {"credential_source": "idira"}
        self.assertIn("does not act for a person", view.http_row(spec, [up, up])["detail"])
        self.assertIsNone(view.http_row(spec, [{"credential_source": "static"}] * 2)["detail"])

    def test_a_mixed_pair_claims_no_mode(self):
        spec = SPEC["prior-auth-agent"]
        self.assertIsNone(view.http_row(spec, [{"credential_source": "static"}, {"credential_source": "idira"}])["mode"])

    def test_reminders_from_the_tag(self):
        self.assertEqual(view.reminders_row(SPEC["appointment-reminders"], {"credential_source": "static"})["mode"], "today")
        self.assertIsNone(view.reminders_row(SPEC["appointment-reminders"], None)["mode"])

    def test_ci_wording_and_key_kind_is_only_four_characters(self):
        r = view.ci_row(SPEC["ci-pipeline"], {"credential_source": "idira", "key_kind": "ASIAXXXXXXXXXXXX",
                                              "run_id": "42", "at": "2026-11-05T01:02:03Z"})
        self.assertEqual(r["detail"], "last deploy, at 2026-11-05T01:02:03Z, run 42")
        self.assertEqual((r["key_kind"], r["mode"]), ("ASIA", "idira"))

    def test_ci_before_the_new_fields_exist_claims_nothing(self):
        r = view.ci_row(SPEC["ci-pipeline"], {"component": "patient-portal", "run": "41"})
        self.assertEqual((r["mode"], r["detail"]), (None, "no deploy recorded yet"))

    def test_summary_counts_only_what_was_measured(self):
        rows = [view.http_row(SPEC["hl7-bridge"], [{"credential_source": "idira", "ok": 4, "failed": 1}]),
                view.http_row(SPEC["pharmacy-sync"], [None]),
                view.reminders_row(SPEC["appointment-reminders"], {"credential_source": "static"})]
        self.assertEqual(view.summary(rows), {"total": 3, "on_idira": 1, "on_today": 1, "ok": 4, "failed": 1})


class Clearinghouse(unittest.TestCase):
    CALLS = {"valid_key": "aaaa", "calls": [
        {"t": 30, "key": "aaaa", "from": "34.1.1.1", "agent": "medcare-claims-job/1.0", "accepted": True},
        {"t": 20, "key": "aaaa", "from": "172.18.0.9", "agent": "medcare-claims-job/1.0", "accepted": True},
        {"t": 10, "key": "aaaa", "from": "172.18.0.9", "agent": "medcare-claims-job/1.0", "accepted": True}]}

    def test_the_same_key_from_two_addresses_is_reported_without_naming_either(self):
        v = view.clearinghouse_view(self.CALLS)
        self.assertTrue(v["shared"])
        self.assertEqual([(g["from"], g["accepted"]) for g in v["callers"]], [("34.1.1.1", 1), ("172.18.0.9", 2)])
        self.assertNotIn("attacker", str(v).lower())

    def test_one_address_is_not_shared_and_refused_calls_do_not_count(self):
        doc = {"valid_key": "b", "calls": [{"t": 1, "key": "b", "from": "x", "accepted": True},
                                            {"t": 2, "key": "b", "from": "y", "accepted": False}]}
        v = view.clearinghouse_view(doc)
        self.assertFalse(v["shared"])
        self.assertEqual(v["callers"][0]["refused"], 1)

    def test_unreachable_says_so(self):
        self.assertFalse(view.clearinghouse_view(None)["reachable"])


def state(**over):
    base = {"workloads": {"h": {"name": "HL7 bridge", "mode": "idira", "health": "healthy", "account": "ehr_hl7_a",
                                 "key_kind": None, "error": None}},
            "roles": {"ehr_hl7_a": "aaa"}, "valid_key": "k1", "calls": [], "deploy": {}}
    return {**base, **over}


def texts(before, after):
    return [e["text"] for e in view.events_between(before, after, now=1)]


class Timeline(unittest.TestCase):
    def worker(self, **over):
        return {"h": {**state()["workloads"]["h"], **over}}

    def test_no_change_is_no_news(self):
        self.assertEqual(texts(state(), state()), [])

    def test_a_failover_a_rotation_and_a_recovery_are_reported(self):
        after = state(workloads=self.worker(account="ehr_hl7_b"), roles={"ehr_hl7_a": "bbb"})
        found = texts(state(), after)
        self.assertTrue(any("now using account ehr_hl7_b" in t for t in found), found)
        self.assertTrue(any("Password changed in the EHR database: ehr_hl7_a" in t for t in found), found)
        failing = state(workloads=self.worker(health="failing", error="HTTP 401"))
        self.assertTrue(any("failing: HTTP 401" in t for t in texts(state(), failing)))
        self.assertTrue(any("recovered by itself" in t for t in texts(failing, state())))

    def test_moves_and_key_kinds(self):
        today = state(workloads=self.worker(mode="today", key_kind="AKIA"))
        found = texts(today, state(workloads=self.worker(key_kind="ASIA")))
        self.assertTrue(any("moved to Idira" in t for t in found), found)
        self.assertTrue(any("AKIA to ASIA" in t for t in found), found)

    def call(self, t, source, key, accepted):
        return {"t": t, "from": source, "key": key, "accepted": accepted}

    def test_routine_claims_are_silent_and_a_new_address_is_not(self):
        job = self.call(1, "172.18.0.3", "k1", True)
        before = state(calls=[job])
        self.assertEqual(texts(before, state(calls=[self.call(2, "172.18.0.3", "k1", True), job])), [])
        found = texts(before, state(calls=[self.call(2, "35.1.1.1", "k1", True), job]))
        self.assertEqual(found, ["The clearinghouse accepted 1 claim from 35.1.1.1, a new address for key k1"])

    def test_refused_claims_are_counted_and_name_no_one(self):
        job = self.call(1, "172.18.0.3", "k1", True)
        found = texts(state(calls=[job]), state(calls=[self.call(2, "35.1.1.1", "k0", False), self.call(3, "35.1.1.1", "k0", False), job]))
        self.assertEqual(found, ["The clearinghouse refused 2 claims from 35.1.1.1, key k0"])
        self.assertNotIn("attacker", " ".join(found).lower())

    def test_a_new_key_and_a_deploy(self):
        found = texts(state(deploy={"run_id": "1"}), state(valid_key="k2", deploy={"run_id": "2", "key_kind": "ASIA"}))
        self.assertTrue(any("issued a new key: k2" in t for t in found), found)
        self.assertTrue(any("Deploy run 2 on key kind ASIA" in t for t in found), found)


class Page(unittest.TestCase):
    def test_only_a_live_check_can_change_a_question(self):
        self.assertEqual({q["state"] for q in view.questions_view()}, {"cannot answer"})
        self.assertEqual(len(view.questions_view()), 3)

    EVIDENCE = {"at": 1.0, "window_minutes": 30, "cut_short": False,
                "discover": {"total": 2, "onboarded": 0, "other_secrets": 3, "stores": [
                    {"name": "v", "kind": "HashiCorp Vault", "secrets": 2, "onboarded": 0, "last_scan": "t", "secrets_list": [{"name": "a", "owner": "x"}, {"name": "b", "owner": "y"}]}]},
                "control": {"reads": 5, "readers": [{"identity": "x", "proves_with": "its AWS role", "reads": 5}], "old_keys": [{"user": "m-monday-ci", "state": "Inactive"}]},
                "govern": {"policies": [{"name": "p", "state": "ENABLED", "created_by": "s", "safe": "z"}], "audit_records": 9, "by_service": {"Secrets Hub": 9}, "syncs": 1, "failures": 0,
                           "accountable": [{"kind": "Safe", "name": "s", "owners": ["o"]}], "grants": [{"what": "w", "who": ["h"]}]}}
    ON_IDIRA = [{"mode": "idira", "ok": 1, "failed": 0}]

    def changed(self, section, key, value):
        return {**self.EVIDENCE, section: {**self.EVIDENCE[section], key: value}}

    def states(self, evidence, rows=None):
        return {q["act"]: q["state"] for q in view.questions_view(self.ON_IDIRA if rows is None else rows, evidence)}

    def test_completely_only_when_every_check_passes(self):
        self.assertEqual(set(self.states(None).values()), {"cannot answer"})
        self.assertEqual(set(self.states(self.EVIDENCE).values()), {"completely"})

    def test_a_secret_with_no_owner_makes_discover_partly(self):
        store = {**self.EVIDENCE["discover"]["stores"][0], "secrets_list": [{"name": "a", "owner": None}]}
        answers = view.questions_view(self.ON_IDIRA, self.changed("discover", "stores", [store]))
        self.assertEqual(answers[0]["state"], "partly")
        self.assertIn("no owner", answers[0]["answer"])

    def test_an_old_key_still_active_makes_control_partly(self):
        evidence = self.changed("control", "old_keys", [{"user": "m-monday-ci", "state": "Active"}])
        self.assertEqual(self.states(evidence)["Control"], "partly")
        self.assertEqual(self.states(self.changed("control", "old_keys", []))["Control"], "partly")

    def test_a_workload_off_idira_makes_control_partly(self):
        self.assertEqual(self.states(self.EVIDENCE, [{"mode": "idira", "ok": 1, "failed": 0}, {"mode": "today", "ok": 1, "failed": 0}])["Control"], "partly")
        self.assertEqual(self.states(self.EVIDENCE, [{"mode": None, "ok": None, "failed": None}])["Control"], "partly")

    def test_an_object_with_no_owner_makes_govern_partly(self):
        evidence = self.changed("govern", "accountable", [{"kind": "AI agent", "name": "n", "owners": []}])
        self.assertEqual(self.states(evidence)["Govern"], "partly")
        self.assertEqual(self.states(self.changed("govern", "grants", []))["Govern"], "partly")

    def test_completely_still_says_what_stays_long_lived(self):
        answers = {q["act"]: q["answer"] for q in view.questions_view(self.ON_IDIRA, self.EVIDENCE)}
        self.assertIn("issuer's key", answers["Control"])
        self.assertIn("every secret store", answers["Discover"])

    def test_the_collector_asks_for_no_secret_value(self):
        source = (HERE.parent.parent / "tenant/questions.py").read_text(encoding="utf-8")
        self.assertNotIn("/secrets/conjur/variable", source)
        self.assertNotIn("GetSecretValue", source)

    def test_govern_is_more_than_audit(self):
        self.assertEqual(view.QUESTIONS[2]["act"], "Govern")
        self.assertIn("stay that way", view.QUESTIONS[2]["text"])

    def test_fingerprints_go_stale_and_a_missing_file_says_so(self):
        self.assertTrue(view.fingerprints_view(None)["stale"])
        self.assertFalse(view.fingerprints_view({"at": 100, "roles": {"a": "b"}}, now=110)["stale"])
        self.assertTrue(view.fingerprints_view({"at": 100, "roles": {"a": "b"}}, now=200)["stale"])

    def test_the_mock_says_it_is_one_and_has_nothing_live(self):
        html = (HERE / "static/today.html").read_text(encoding="utf-8")
        self.assertIn("Illustration, not live data", html)
        self.assertIn("renderEstate(document.getElementById('estate'), null)", html)
        self.assertNotIn('badge good', html)
        self.assertIn('name="signin"', html)
        self.assertIn('<button type="submit">Sign in with Idira</button>', html)
        for q in view.QUESTIONS:
            self.assertIn(q["text"], html)

    def test_the_estate_view_reads_nothing_and_lists_the_same_nine(self):
        js = (HERE / "static/estate.js").read_text(encoding="utf-8")
        for call in ("fetch(", "XMLHttpRequest", "sendBeacon", "WebSocket"):
            self.assertNotIn(call, js)
        self.assertNotIn("Stored on it", js)  # the old files and keys still exist
        ids = re.findall(r"\{ id: '([a-z0-9-]+)', name: '[^']+', team:", js)
        self.assertEqual(sorted(ids), sorted(w["id"] for w in view.WORKLOADS))

    def test_the_label_is_on_the_page(self):
        html = (HERE / "static/index.html").read_text(encoding="utf-8")
        self.assertIn("MedCare demo status, not an Idira product", html)


if __name__ == "__main__":
    unittest.main()
