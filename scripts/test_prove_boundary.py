"""Unit tests for the boundary scan: it must pass clean code AND catch a leak.

    python3 -m unittest discover -s scripts -p 'test_*.py'
"""

import importlib.util
import pathlib
import tempfile
import textwrap
import unittest

SPEC = importlib.util.spec_from_file_location(
    "prove_boundary", pathlib.Path(__file__).with_name("prove-boundary.py"))
boundary = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(boundary)

CREDENTIALS = '''
    """Discusses Idira in a docstring, which never runs."""
    import os
    SOURCE = os.environ.get("CREDENTIAL_SOURCE", "static")
    # A comment about conjur: never runs either.

    def _idira_secret(variable):
        return f"https://x.secretsmgr.cyberark.cloud/{variable}"

    def api_key(name):
        if SOURCE == "static":
            return open(os.environ[name]).read()
        if SOURCE == "idira":
            return _idira_secret(name)
        raise ValueError("unknown")
'''
WORKLOAD = '''
    from medcare import credentials

    def main():
        print(credentials.api_key("claims"))

    if __name__ == "__main__":
        main()
'''


class Tree:
    def __init__(self, files):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        for rel, body in files.items():
            path = self.root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(textwrap.dedent(body))

    def scan(self):
        try:
            return boundary.scan(self.root)[0]
        finally:
            self.tmp.cleanup()


BASE = {"apps/workloads/job.py": WORKLOAD, "apps/workloads/medcare/credentials.py": CREDENTIALS,
        "apps/workloads/medcare/__init__.py": ""}


class Scan(unittest.TestCase):
    def test_idira_only_behind_the_switch_passes(self):
        self.assertEqual(Tree(BASE).scan(), [])

    def test_idira_call_on_the_static_path_fails(self):
        leaked = CREDENTIALS.replace('return open(os.environ[name]).read()', 'return _idira_secret(name)')
        hits = Tree({**BASE, "apps/workloads/medcare/credentials.py": leaked}).scan()
        self.assertTrue(any("cyberark" in h for h in hits), hits)

    def test_idira_address_in_a_workload_fails(self):
        leaked = WORKLOAD.replace('"claims"', '"https://t.secretsmgr.cyberark.cloud/api"')
        self.assertTrue(Tree({**BASE, "apps/workloads/job.py": leaked}).scan())

    def test_code_after_a_static_return_is_not_reached_but_before_it_is(self):
        leaked = CREDENTIALS.replace('if SOURCE == "static":', 'x = "conjur"\n        if SOURCE == "static":')
        self.assertTrue(Tree({**BASE, "apps/workloads/medcare/credentials.py": leaked}).scan())

    def test_static_and_unknown_still_walks_the_body(self):
        leaked = CREDENTIALS.replace('if SOURCE == "static":',
                                     'if SOURCE == "static" and os.environ.get("X"):\n            return "conjur"\n        if SOURCE == "static":')
        self.assertTrue(Tree({**BASE, "apps/workloads/medcare/credentials.py": leaked}).scan())

    def test_mtls_skipped_only_while_its_setting_is_off(self):
        workload = '''
            import os

            def ask():
                from medcare import spiffe
                return spiffe.peer()

            def main():
                url = os.environ.get("TELEHEALTH_MTLS_URL")
                if url:
                    ask()

            if __name__ == "__main__":
                main()
        '''
        self.assertEqual(Tree({**BASE, "apps/workloads/portal.py": workload}).scan(), [])
        on = {**BASE, "apps/workloads/portal.py": workload, "infra/k8s/cloud/workloads.yaml": "env: TELEHEALTH_MTLS_URL\n"}
        self.assertTrue(Tree(on).scan())

    def test_a_requirement_fails(self):
        self.assertTrue(Tree({**BASE, "apps/workloads/requirements.txt": "cyberark-sdk==1\n"}).scan())

    def test_manifest_comment_passes_and_value_fails(self):
        self.assertEqual(Tree({**BASE, "datacentre/workloads.yml": "# Friday: Idira\nimage: x\n"}).scan(), [])
        self.assertTrue(Tree({**BASE, "datacentre/workloads.yml": "IDIRA_HOST: x\n"}).scan())

    def test_only_the_selected_env_file_line_is_allowed(self):
        line = "    env_file:\n      - path: idira/hl7.${HL7_CREDENTIAL_SOURCE:-static}.env\n"
        self.assertEqual(Tree({**BASE, "datacentre/workloads.yml": line}).scan(), [])
        self.assertTrue(Tree({**BASE, "datacentre/idira/hl7.static.env": "IDIRA_HOST=x\n"}).scan())

    def test_workflow_friday_step_is_skipped_and_the_rest_is_not(self):
        flow = """
            jobs:
              deploy:
                steps:
                  - name: Monday
                    if: env.CREDENTIAL_SOURCE == 'static'
                    run: echo ok
                  - name: Friday
                    if: env.CREDENTIAL_SOURCE == 'idira'
                    run: curl https://t.secretsmgr.cyberark.cloud
        """
        self.assertEqual(Tree({**BASE, boundary.WORKFLOW: flow}).scan(), [])
        leaked = flow.replace("run: echo ok", "run: curl https://t.secretsmgr.cyberark.cloud")
        self.assertTrue(Tree({**BASE, boundary.WORKFLOW: leaked}).scan())


if __name__ == "__main__":
    unittest.main()
