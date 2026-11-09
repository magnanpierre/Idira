"""The agent page's backend: the rules it must keep, from its source.

    python3 -m unittest discover -s apps/chat -p 'test_*.py'
"""

import ast
import pathlib
import unittest

SOURCE = (pathlib.Path(__file__).parent / "api.py").read_text(encoding="utf-8")
TREE = ast.parse(SOURCE)


class Rules(unittest.TestCase):
    def test_no_commands_and_no_database(self):
        imported = {a.name for n in ast.walk(TREE) if isinstance(n, ast.Import) for a in n.names}
        self.assertFalse(imported & {"subprocess", "psycopg", "psycopg2", "docker", "pty"})

    def test_every_api_route_needs_a_viewer(self):
        for node in ast.walk(TREE):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for d in node.decorator_list:
                    if isinstance(d, ast.Call) and getattr(d.func, "attr", "") in ("get", "post") and d.args[0].value.startswith("/api/"):
                        self.assertIn("who", [a.arg for a in node.args.args], node.name)

    def test_no_token_is_returned_or_printed(self):
        self.assertNotIn("print(", SOURCE)
        # Only what a route returns reaches the browser. caller() is internal.
        for route in ast.walk(TREE):
            if isinstance(route, (ast.FunctionDef, ast.AsyncFunctionDef)) and any(
                    getattr(getattr(d, "func", None), "attr", "") in ("get", "post") for d in route.decorator_list):
                for node in ast.walk(route):
                    if isinstance(node, ast.Return) and isinstance(node.value, ast.Dict):
                        keys = {k.value for k in node.value.keys if isinstance(k, ast.Constant)}
                        self.assertFalse(keys & {"token", "access_token", "mcp_key"}, (route.name, keys))

    def test_the_on_behalf_of_flow_uses_only_this_windows_sign_in(self):
        ask = next(n for n in ast.walk(TREE) if isinstance(n, ast.AsyncFunctionDef) and n.name == "ask")
        body = ast.get_source_segment(SOURCE, ask)
        self.assertIn('"token": who["token"]', body)
        self.assertIn('if not who["token"]:', body)
        self.assertNotIn("_sessions", body)   # never looked up by the name in the request

    def test_the_session_reaches_the_page_only_in_a_fragment(self):
        self.assertIn('f"{back}#session={session}"', SOURCE)

    def test_nobody_gets_the_key_flow_only_and_a_limited_number_of_times(self):
        ask = next(n for n in ast.walk(TREE) if isinstance(n, ast.AsyncFunctionDef) and n.name == "ask")
        body = ast.get_source_segment(SOURCE, ask)
        self.assertIn('if not who["token"]:', body)
        self.assertIn("count_anonymous_ask(who)", body)
        self.assertIn("ANONYMOUS_ASKS_PER_HOUR", SOURCE)
        self.assertIn('"token": None}', SOURCE)

    def test_signing_out_ends_only_this_windows_session(self):
        route = next(n for n in ast.walk(TREE) if isinstance(n, ast.FunctionDef) and n.name == "signout")
        body = ast.get_source_segment(SOURCE, route)
        self.assertIn('who["id"].split(":", 1)[1]', body)
        self.assertNotIn("request", body)

    def test_the_autonomous_routes_send_no_person_or_token(self):
        route = next(n for n in ast.walk(TREE) if isinstance(n, ast.AsyncFunctionDef) and n.name == "autonomous")
        body = ast.get_source_segment(SOURCE, route)
        self.assertIn("count_anonymous_ask(who)", body)
        self.assertNotIn('who["token"]', body)
        self.assertNotIn("mcp_key", body)

    def test_a_token_for_someone_else_is_refused(self):
        self.assertIn('actual.lower() != PEOPLE[person]["user"].lower()', SOURCE)


if __name__ == "__main__":
    unittest.main()
