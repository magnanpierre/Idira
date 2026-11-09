#!/usr/bin/env python3
"""Prove the today path contains no Idira, so nobody can say the first half of
the demo was rigged. Standard library only.  make prove-boundary

A grep cannot make this argument: credentials.py holds both paths side by side
and its comments discuss Idira throughout. So the Python is followed instead,
from each workload's entry point, with CREDENTIAL_SOURCE fixed to "static":

  * a branch on SOURCE is taken or skipped, and code after an
    `if SOURCE == "static": ... return` is not reached;
  * the mTLS paths are skipped because they need settings (OFF_ENV) that the
    today manifests must not contain, which this also checks;
  * every name, attribute, import and string left is checked. Comments and
    docstrings never run, so they do not count.

The today manifests, the workflow outside its Friday step, and the workloads'
requirements and Dockerfile are checked as text, with comments removed.

NOT scanned, because they hold both paths on purpose and choose between them:
infra/host/*.sh and Terraform. Friday-only files are named in FRIDAY_ONLY.
"""

import ast
import pathlib
import re
import sys

FORBIDDEN = re.compile(
    r"idira|conjur|cyberark|secretsmgr|secrets[_ -]?hub|privilege[_ -]?cloud|spiffe|svid|\bswa\b|swa[-_]|authn[-_]", re.I)
OFF_ENV = {"TELEHEALTH_MTLS_URL", "MTLS_ALLOW"}
ENV_FILE_LINE = re.compile(r"^\s*- path: idira/[a-z0-9-]+\.\$\{[A-Z0-9]+_CREDENTIAL_SOURCE:-static\}\.env$")
TODAY_MANIFESTS = ["datacentre/workloads.yml", "infra/k8s/cloud/workloads.yaml", "infra/k8s/agents/agents.yaml",
                   "infra/k8s/clinical/gateway.yaml", "infra/k8s/clinical/gateway-nodeport.yaml",
                   "infra/k8s/clinical/hapi.yaml", "infra/k8s/clinical/synthea-job.yaml"]
FRIDAY_ONLY = ["apps/workloads/reminders_agent.py", "infra/k8s/agents/reminders.yaml", "infra/k8s/agents/reminders-schedule.yaml", "infra/k8s/cloud/portal-friday.yaml", "infra/k8s/cloud/telehealth-mtls.yaml", "infra/k8s/cloud/telehealth-friday.yaml",
               "infra/k8s/agents/agents-friday.yaml", "datacentre/idira/*.idira.env"]
WORKFLOW = ".github/workflows/portal-deploy.yml"


class Reach:
    """Everything reachable with CREDENTIAL_SOURCE=static, across modules."""

    def __init__(self, root):
        self.root = pathlib.Path(root)
        self.hits, self.seen, self.queue = [], set(), []

    def add_module(self, path, library):
        path = pathlib.Path(path)
        if path not in self.seen:
            self.seen.add(path)
            self.queue.append((path, library))

    def run(self):
        while self.queue:
            Module(self, *self.queue.pop()).walk()


class Module:
    def __init__(self, reach, path, library):
        self.reach, self.path, self.library = reach, path, library
        self.tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        self.functions = {n.name: n for n in self.tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        self.done, self.pending = set(), []

    def walk(self):
        self.block(self.tree.body, set())
        if self.library:  # another module may call any public function
            self.pending.extend(n for n in self.functions if not n.startswith("_"))
        while self.pending:
            name = self.pending.pop()
            if name not in self.done:
                self.done.add(name)
                self.block(self.functions[name].body, set())

    def hit(self, node, text):
        if isinstance(text, str) and FORBIDDEN.search(text):
            rel = self.path.relative_to(self.reach.root)
            self.reach.hits.append(f"{rel}:{getattr(node, 'lineno', '?')}: {text[:70]!r}")

    def fold(self, test, off):
        """True or False if this test is decided on the static path, else None."""
        if isinstance(test, ast.Name):
            return False if test.id in off else None
        if isinstance(test, ast.Compare) and len(test.ops) == 1 and isinstance(test.ops[0], (ast.Eq, ast.NotEq)):
            left, right = test.left, test.comparators[0]
            source = (isinstance(left, ast.Name) and left.id == "SOURCE") or (isinstance(left, ast.Attribute) and left.attr == "SOURCE")
            if source and isinstance(right, ast.Constant) and isinstance(right.value, str):
                return (right.value == "static") == isinstance(test.ops[0], ast.Eq)
        if self.env_off(test):
            return False
        if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
            value = self.fold(test.operand, off)
            return None if value is None else not value
        if isinstance(test, ast.BoolOp):
            values = [self.fold(v, off) for v in test.values]
            decisive = isinstance(test.op, ast.Or)  # True decides an or, False decides an and
            if decisive in values:
                return decisive
            if all(v is not None for v in values):
                return not decisive
        return None

    @staticmethod
    def env_off(node):
        return (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get"
                and node.args and isinstance(node.args[0], ast.Constant) and node.args[0].value in OFF_ENV)

    def block(self, stmts, off):
        """Walk statements in order. True if the block always ends here."""
        for i, s in enumerate(stmts):
            if i == 0 and isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant):
                continue  # a docstring
            if isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if s not in self.functions.values():  # nested: part of what encloses it
                    self.block(s.body, set(off))
            elif isinstance(s, ast.ClassDef):  # a framework calls its methods
                self.block(s.body, set())
            elif isinstance(s, ast.If):
                value = self.fold(s.test, off)
                if value is True and self.block(s.body, off):
                    return True
                if value is False and self.block(s.orelse, off):
                    return True
                if value is None:
                    self.expr(s.test)
                    ended = self.block(s.body, off)
                    if self.block(s.orelse, off) and ended:
                        return True
            elif isinstance(s, (ast.Import, ast.ImportFrom)):
                self.imported(s)
            elif isinstance(s, (ast.Return, ast.Raise)):
                self.expr(s)
                return True
            else:
                if isinstance(s, ast.Assign) and self.env_off(s.value):
                    off.update(t.id for t in s.targets if isinstance(t, ast.Name))
                for field, value in ast.iter_fields(s):
                    if field in ("body", "orelse", "finalbody"):
                        self.block(value, off)
                    elif field == "handlers":
                        for handler in value:
                            self.expr(handler.type)
                            self.block(handler.body, off)
                    elif isinstance(value, list):
                        for item in value:
                            self.expr(item)
                    else:
                        self.expr(value)
        return False

    def expr(self, node):
        if not isinstance(node, ast.AST):
            return
        if isinstance(node, ast.IfExp):
            value = self.fold(node.test, set())
            if value is None:
                self.expr(node.test)
            if value is not False:
                self.expr(node.body)
            if value is not True:
                self.expr(node.orelse)
            return
        if isinstance(node, ast.Name):
            self.hit(node, node.id)
            if node.id in self.functions:
                self.pending.append(node.id)
        elif isinstance(node, ast.Attribute):
            self.hit(node, node.attr)
        elif isinstance(node, ast.Constant):
            self.hit(node, node.value)
        elif isinstance(node, ast.keyword):
            self.hit(node, node.arg)
        for child in ast.iter_child_nodes(node):
            self.expr(child)

    def imported(self, s):
        names = [a.name for a in s.names]
        if isinstance(s, ast.ImportFrom):
            self.hit(s, s.module or "")
            base = self.path.parent if s.level else self.path.parent
            prefix = (s.module or "").split(".") if s.module else []
            if s.level == 0 and not s.module:
                return
            candidates = [base.joinpath(*prefix), *(base.joinpath(*prefix, n) for n in names)]
        else:
            candidates = [self.path.parent.joinpath(*n.split(".")) for n in names]
        for n in names:
            self.hit(s, n)
        for c in candidates:
            if c.with_suffix(".py").is_file() and c.with_suffix(".py") != self.path:
                self.reach.add_module(c.with_suffix(".py"), library=True)


def no_comment(line):
    return re.sub(r"(^|\s)#.*$", "", line).rstrip()


def scan_text(root, rel, skip=None):
    hits = []
    for n, raw in enumerate((root / rel).read_text(encoding="utf-8").splitlines(), 1):
        line = no_comment(raw)
        if not (skip and skip(line)) and FORBIDDEN.search(line):
            hits.append(f"{rel}:{n}: {line.strip()[:70]!r}")
    return hits


def workflow_today_lines(text):
    """Every line of the workflow except the step that runs only on idira."""
    keep, step, numbered = [], [], list(enumerate(text.splitlines(), 1))
    def flush():
        if not any(re.search(r"if: *env\.CREDENTIAL_SOURCE *== *'idira'", l) for _, l in step):
            keep.extend(step)
        step.clear()
    for n, line in numbered:
        if re.match(r"\s*- name:", line):
            flush()
        step.append((n, line))
    flush()
    return keep


def scan(root):
    root = pathlib.Path(root)
    reach = Reach(root)
    for path in sorted((root / "apps/workloads").glob("*.py")):
        if str(path.relative_to(root)) in FRIDAY_ONLY:
            continue
        reach.add_module(path, library=False)
    for path in sorted((root / "apps/lambdas/reminders").glob("*.py")):
        reach.add_module(path, library=True)
    reach.run()
    hits = list(reach.hits)
    checked = {"python modules reached": len(reach.seen)}

    manifests = [m for m in TODAY_MANIFESTS if (root / m).is_file()]
    for rel in manifests:
        hits += scan_text(root, rel, skip=lambda line: bool(ENV_FILE_LINE.match(line)))
        for name in OFF_ENV:  # the mTLS paths above were skipped because of this
            if name in (root / rel).read_text(encoding="utf-8"):
                hits.append(f"{rel}: sets {name}, which the scan assumes is unset today")
    checked["today manifests"] = len(manifests)

    # An env file named *.static.env would be selected on the today path.
    selected = sorted((root / "datacentre/idira").glob("*.static.env")) if (root / "datacentre/idira").is_dir() else []
    hits += [f"{p.relative_to(root)}: selected on the today path" for p in selected]

    deps = [p for p in ("apps/workloads/requirements.txt", "apps/workloads/Dockerfile") if (root / p).is_file()]
    for rel in deps:
        hits += scan_text(root, rel)
    checked["dependency files"] = len(deps)

    if (root / WORKFLOW).is_file():
        for n, raw in workflow_today_lines((root / WORKFLOW).read_text(encoding="utf-8")):
            line = no_comment(raw)
            if FORBIDDEN.search(line):
                hits.append(f"{WORKFLOW}:{n}: {line.strip()[:70]!r}")
        checked["workflow, outside its Friday step"] = 1
    return hits, checked


def main():
    root = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else pathlib.Path(__file__).resolve().parent.parent)
    hits, checked = scan(root)
    print("Does the today path (CREDENTIAL_SOURCE=static) contain any Idira?\n")
    for what, count in checked.items():
        print(f"  checked  {count:>2}  {what}")
    print("  skipped      " + ", ".join(FRIDAY_ONLY) + " (Friday only)")
    print("  skipped      infra/host/*.sh, Terraform (hold both paths on purpose)\n")
    if hits:
        print(f"FAIL: {len(hits)} reference(s) on the today path")
        for h in hits:
            print(f"  {h}")
        return 1
    print("PASS: no Idira name, address or dependency on the today path")
    return 0


if __name__ == "__main__":
    sys.exit(main())
