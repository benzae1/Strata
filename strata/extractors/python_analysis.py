"""AST-based complexity metrics and security signals for Python source."""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from dataclasses import dataclass

from strata.core.languages import name_tokens

FunctionNode = ast.FunctionDef | ast.AsyncFunctionDef

_NESTING = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.Try, ast.TryStar, ast.Match, ast.IfExp)
_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


@dataclass(frozen=True, slots=True)
class FunctionComplexity:
    """Complexity of one function, excluding functions nested inside it."""

    cyclomatic: int
    cognitive: int


@dataclass(frozen=True, slots=True)
class SecuritySignal:
    """One source location matching a security rule."""

    rule_id: str
    severity: str
    line: int
    message: str
    symbol: str = ""


# --- complexity -------------------------------------------------------------


def measure_function(node: FunctionNode) -> FunctionComplexity:
    """Return McCabe and nesting-weighted (cognitive) complexity for a function."""

    cyclomatic = 1
    for child in _walk_own_scope(node):
        cyclomatic += _branch_count(child)
    return FunctionComplexity(cyclomatic=cyclomatic, cognitive=_cognitive(node.body, 0))


def measure_module(tree: ast.Module) -> tuple[FunctionComplexity, ...]:
    """Return complexity for every function plus the module body itself."""

    measured = [
        measure_function(node)
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]
    module_cyclomatic = 1 + sum(_branch_count(node) for node in _walk_own_scope(tree))
    measured.append(
        FunctionComplexity(cyclomatic=module_cyclomatic, cognitive=_cognitive(tree.body, 0))
    )
    return tuple(measured)


def _walk_own_scope(node: ast.AST) -> Iterator[ast.AST]:
    for child in ast.iter_child_nodes(node):
        if isinstance(child, _SCOPES):
            continue
        yield child
        yield from _walk_own_scope(child)


def _branch_count(node: ast.AST) -> int:
    if isinstance(
        node,
        (ast.If, ast.IfExp, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler, ast.Assert),
    ):
        return 1
    if isinstance(node, ast.BoolOp):
        return len(node.values) - 1
    if isinstance(node, ast.comprehension):
        return 1 + len(node.ifs)
    if isinstance(node, ast.match_case):
        is_wildcard = isinstance(node.pattern, ast.MatchAs) and node.pattern.pattern is None
        return 0 if is_wildcard and node.guard is None else 1
    return 0


def _cognitive(nodes: list[ast.stmt], nesting: int) -> int:
    return sum(_cognitive_node(node, nesting) for node in nodes)


def _cognitive_node(node: ast.AST, nesting: int, *, is_elif: bool = False) -> int:
    if isinstance(node, _SCOPES):
        return 0
    if isinstance(node, ast.If):
        total = 1 if is_elif else 1 + nesting
        total += _cognitive_node(node.test, nesting)
        total += _cognitive(node.body, nesting + 1)
        if len(node.orelse) == 1 and isinstance(node.orelse[0], ast.If):
            return total + _cognitive_node(node.orelse[0], nesting, is_elif=True)
        if node.orelse:
            total += 1 + _cognitive(node.orelse, nesting + 1)
        return total
    if isinstance(node, (ast.Try, ast.TryStar)):
        total = _cognitive(node.body, nesting)
        for handler in node.handlers:
            total += 1 + nesting + _cognitive(handler.body, nesting + 1)
        return total + _cognitive(node.orelse, nesting) + _cognitive(node.finalbody, nesting)
    if isinstance(node, _NESTING):
        return (
            1
            + nesting
            + sum(_cognitive_node(child, nesting + 1) for child in ast.iter_child_nodes(node))
        )
    own = 1 if isinstance(node, ast.BoolOp) else 0
    return own + sum(_cognitive_node(child, nesting) for child in ast.iter_child_nodes(node))


# --- security signals -------------------------------------------------------

_DESERIALIZERS = frozenset(
    f"{module}.{name}"
    for module in ("pickle", "cPickle", "_pickle", "marshal", "dill")
    for name in ("load", "loads", "Unpickler")
) | {"shelve.open"}
_SHELL_CALLS = frozenset(
    {"os.system", "os.popen", "subprocess.getoutput", "subprocess.getstatusoutput"}
)
_SUBPROCESS_CALLS = frozenset(
    f"subprocess.{name}" for name in ("run", "call", "check_call", "check_output", "Popen")
)
_SAFE_YAML_LOADERS = frozenset({"SafeLoader", "CSafeLoader", "BaseLoader", "CBaseLoader"})
_HTTP_MODULES = frozenset({"requests", "httpx"})
_SECRET_NAMES = (
    frozenset({"password"}),
    frozenset({"passwd"}),
    frozenset({"secret"}),
    frozenset({"token"}),
    frozenset({"api", "key"}),
    frozenset({"access", "key"}),
    frozenset({"private", "key"}),
)
# Names such as ``token_url`` or ``password_field`` describe a secret, not hold one.
_SECRET_DESCRIPTORS = frozenset(
    {
        "env", "field", "file", "header", "id", "label", "length", "limit", "max", "name",
        "names", "param", "path", "pattern", "prefix", "regex", "suffix", "title", "type",
        "url", "uri",
    }
)  # fmt: skip
_PLACEHOLDERS = frozenset(
    {"change", "changeme", "dummy", "example", "fake", "placeholder", "test", "todo", "xxx", "your"}
)
_SECRET_VALUE = re.compile(r"^[^\s{}<>$%]{8,}$")
_AWS_KEY = re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")


def find_security_signals(tree: ast.Module) -> tuple[SecuritySignal, ...]:
    """Return rule matches. Signals never contain the matched source text."""

    visitor = _SecurityVisitor(_import_aliases(tree))
    visitor.visit(tree)
    return tuple(
        sorted(visitor.signals, key=lambda item: (item.line, item.rule_id, item.symbol))
    )


def _import_aliases(tree: ast.Module) -> dict[str, str]:
    aliases: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    aliases[alias.asname] = alias.name
                else:
                    root = alias.name.split(".")[0]
                    aliases[root] = root
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            for alias in node.names:
                aliases[alias.asname or alias.name] = f"{node.module}.{alias.name}"
    return aliases


class _SecurityVisitor(ast.NodeVisitor):
    def __init__(self, aliases: dict[str, str]) -> None:
        self._aliases = aliases
        self._scope: list[str] = []
        self.signals: list[SecuritySignal] = []

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_scope(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_scope(node)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self._visit_scope(node)

    def _visit_scope(self, node: FunctionNode | ast.ClassDef) -> None:
        self._scope.append(node.name)
        self.generic_visit(node)
        self._scope.pop()

    def visit_Assign(self, node: ast.Assign) -> None:
        for target in node.targets:
            self._check_secret(target, node.value)
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        if node.value is not None:
            self._check_secret(node.target, node.value)
        self.generic_visit(node)

    def visit_Constant(self, node: ast.Constant) -> None:
        if isinstance(node.value, str) and _AWS_KEY.search(node.value):
            self._add("python.aws-access-key", "high", node, "AWS access key ID in source.")

    def visit_Call(self, node: ast.Call) -> None:
        self._check_call(node)
        self.generic_visit(node)

    def _add(self, rule_id: str, severity: str, node: ast.expr, message: str) -> None:
        self.signals.append(
            SecuritySignal(
                rule_id=rule_id,
                severity=severity,
                line=node.lineno,
                message=message,
                symbol=".".join(self._scope),
            )
        )

    def _check_call(self, node: ast.Call) -> None:
        name = self._resolve(node.func)
        dynamic = bool(node.args) and not isinstance(node.args[0], ast.Constant)
        keywords = {item.arg: item.value for item in node.keywords if item.arg is not None}

        if name in {"eval", "exec", "builtins.eval", "builtins.exec"} and dynamic:
            self._add(
                "python.dynamic-code", "medium", node, "Evaluates a non-constant expression."
            )
        elif name in _DESERIALIZERS:
            self._add(
                "python.unsafe-deserialization",
                "medium",
                node,
                f"{name} can execute code when given untrusted data.",
            )
        elif name in _SHELL_CALLS or (
            name in _SUBPROCESS_CALLS and _is_constant(keywords.get("shell"), True)
        ):
            self._add(
                "python.shell-command",
                "high" if dynamic else "low",
                node,
                f"{name} runs a {'non-constant' if dynamic else 'constant'} shell command.",
            )
        elif name in {"yaml.load", "yaml.load_all", "yaml.unsafe_load", "yaml.unsafe_load_all"}:
            loader = keywords.get("Loader") or (node.args[1] if len(node.args) > 1 else None)
            loader_name = self._resolve(loader).rsplit(".", 1)[-1] if loader is not None else ""
            if "unsafe" in name or loader_name not in _SAFE_YAML_LOADERS:
                self._add(
                    "python.unsafe-yaml", "medium", node, f"{name} without a safe loader."
                )
        elif name.split(".")[0] in _HTTP_MODULES and _is_constant(keywords.get("verify"), False):
            self._add(
                "python.tls-verification-disabled",
                "high",
                node,
                "TLS certificate verification is disabled.",
            )
        elif name == "ssl._create_unverified_context":
            self._add(
                "python.tls-verification-disabled",
                "high",
                node,
                "Creates an unverified TLS context.",
            )
        elif name in {"hashlib.md5", "hashlib.sha1"} and not _is_constant(
            keywords.get("usedforsecurity"), False
        ):
            self._add("python.weak-hash", "low", node, f"{name} is not collision resistant.")
        elif name == "tempfile.mktemp":
            self._add(
                "python.insecure-tempfile", "low", node, "tempfile.mktemp is open to races."
            )
        elif (
            isinstance(node.func, ast.Attribute)
            and node.func.attr in {"execute", "executemany", "executescript"}
            and node.args
            and _is_built_string(node.args[0])
        ):
            self._add(
                "python.sql-string-building",
                "medium",
                node,
                "SQL is built from strings instead of bound parameters.",
            )

    def _check_secret(self, target: ast.expr, value: ast.expr) -> None:
        if isinstance(target, ast.Name):
            name = target.id
        elif isinstance(target, ast.Attribute):
            name = target.attr
        else:
            return
        if not isinstance(value, ast.Constant) or not isinstance(value.value, str):
            return
        tokens = set(name_tokens(name))
        if tokens & _SECRET_DESCRIPTORS or not any(words <= tokens for words in _SECRET_NAMES):
            return
        text = value.value
        if not _SECRET_VALUE.match(text) or set(name_tokens(text)) & _PLACEHOLDERS:
            return
        if len(set(text)) < 5 or text.isalpha():
            return
        self._add(
            "python.hardcoded-secret", "medium", value, f"String literal assigned to '{name}'."
        )

    def _resolve(self, node: ast.expr | None) -> str:
        parts: list[str] = []
        current: ast.expr | None = node
        while isinstance(current, ast.Attribute):
            parts.append(current.attr)
            current = current.value
        if not isinstance(current, ast.Name):
            return ""
        parts.append(self._aliases.get(current.id, current.id))
        return ".".join(reversed(parts))


def _is_constant(node: ast.expr | None, value: object) -> bool:
    return isinstance(node, ast.Constant) and node.value is value


def _is_built_string(node: ast.expr) -> bool:
    if isinstance(node, ast.JoinedStr):
        return any(isinstance(part, ast.FormattedValue) for part in node.values)
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Mod)):
        return _has_string(node) and _has_dynamic(node)
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "format"
        and isinstance(node.func.value, ast.Constant)
    )


def _has_string(node: ast.expr) -> bool:
    if isinstance(node, ast.BinOp):
        return _has_string(node.left) or _has_string(node.right)
    return isinstance(node, ast.JoinedStr) or (
        isinstance(node, ast.Constant) and isinstance(node.value, str)
    )


def _has_dynamic(node: ast.expr) -> bool:
    if isinstance(node, ast.BinOp):
        return _has_dynamic(node.left) or _has_dynamic(node.right)
    return not isinstance(node, ast.Constant)
