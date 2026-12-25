"""The borders in docs/architecture.zh-CN.md, checked on every import there is."""

import ast
import re
from pathlib import Path

import pytest

from app import main  # noqa: F401  # Every table is known after this.
from app.core.db import Base

ROOT = Path(__file__).resolve().parents[1]
FILES = sorted((ROOT / "app").rglob("*.py"))

# From the bottom up. A module may import from layers below its own, and from its own unit.
LAYERS = [
    ("app.core",),
    ("app.accounts", "app.llm"),
    ("app.kernel",),
    ("app.chat", "app.phone"),
    ("app.domains",),
    ("app.areas", "app.cli", "app.main"),
]
# Inside kernel, in this order. (api is what the pages of all layers share.)
KERNEL = [("changes", "notices", "things", "gauges"), ("domain",), ("loop", "api")]
# The same inside the one domain that is large.
MONEY = [
    ("models",),
    ("words", "same", "lines", "totals", "bill_files"),
    ("book", "months", "balances", "bill_rules"),
    ("notices", "imports"),
    ("bills", "queries"),
    ("patterns",),
    ("noticing",),
    ("findings",),
    ("tools",),
    ("api",),
    ("domain",),
]
PLANS = [("models",), ("progress",), ("service",), ("tools", "api"), ("domain",)]
TOPICS = [("models",), ("service",), ("sorter", "tools", "api"), ("domain",)]


def name_of(path: Path) -> str:
    parts = path.relative_to(ROOT).with_suffix("").parts
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


MODULES = {name_of(path): path for path in FILES}


def imports(module: str) -> set[str]:
    """All of them: those in functions and those for type checking count like any other."""
    found = set()
    for node in ast.walk(ast.parse(MODULES[module].read_text())):
        if isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, f"{module}: imports by full name only"
            for alias in node.names:
                whole = f"{node.module}.{alias.name}"
                found.add(whole if whole in MODULES else node.module)
    return {name for name in found if name.split(".")[0] == "app"}


def layer(module: str) -> int:
    for number, prefixes in enumerate(LAYERS):
        if any(module == p or module.startswith(p + ".") for p in prefixes):
            return number
    raise AssertionError(f"{module} is in no layer")


def unit(module: str) -> str:
    """What belongs together: a package, or one domain."""
    parts = module.split(".")
    return ".".join(parts[:3] if parts[1] == "domains" else parts[:2])


INSIDE = [m for m in MODULES if m not in ("app", "app.domains")]


@pytest.mark.parametrize("module", INSIDE)
def test_imports_go_down(module):
    for other in imports(module):
        if unit(other) == unit(module):
            continue
        assert layer(other) < layer(module) or layer(module) == len(LAYERS) - 1, (
            f"{module} must not import {other}"
        )


def test_domains_use_only_the_public_side_of_the_chat():
    for module in INSIDE:
        if module.startswith("app.domains."):
            chat = {m for m in imports(module) if m.startswith("app.chat")}
            assert chat <= {"app.chat.public"}, module


def test_only_the_list_knows_the_domains():
    for module in INSIDE:
        known = {unit(m) for m in imports(module) if m.startswith("app.domains.")}
        assert known <= {unit(module)} or module == "app.areas", module


@pytest.mark.parametrize(
    "package, names",
    [
        ("app.kernel", KERNEL),
        ("app.domains.money", MONEY),
        ("app.domains.plans", PLANS),
        ("app.domains.topics", TOPICS),
    ],
)
def test_the_order_inside(package, names):
    order = {f"{package}.{name}": number for number, some in enumerate(names) for name in some}
    assert order.keys() == {module for module in MODULES if module.startswith(f"{package}.")}
    for module in order:
        for other in imports(module) & order.keys():
            assert order[other] < order[module], f"{module} must not import {other}"


def test_there_are_no_circles():
    done, path = set(), []

    def visit(module: str) -> None:
        assert module not in path, " -> ".join([*path[path.index(module) :], module])
        if module in done:
            return
        path.append(module)
        for other in sorted(imports(module)):
            visit(other)
        done.add(path.pop())

    for module in MODULES:
        visit(module)


def test_packages_are_empty():
    """Or importing one module would bring in others that nobody named."""
    for path in FILES:
        if path.name == "__init__.py":
            assert not path.read_text().strip(), path


def test_tables_point_only_to_users_and_their_own():
    """A domain can go, or change its tables, without anyone else noticing. And whatever is
    kept for a user goes with the user."""
    owner = {
        mapper.local_table.name: unit(mapper.class_.__module__) for mapper in Base.registry.mappers
    }
    assert set(owner) == set(Base.metadata.tables)
    for table in Base.metadata.tables.values():
        targets = {key.column.table.name for key in table.foreign_keys}
        for target in targets - {"users"}:
            assert owner[target] == owner[table.name], f"{table.name} points to {target}"
        assert table.name == "users" or targets, f"{table.name} belongs to no user"
        for key in table.foreign_keys:
            assert key.ondelete in ("CASCADE", "SET NULL"), f"{table.name}.{key.parent.name}"


# --- the web page ---

WEB = ROOT.parent / "web"
# From the bottom up, as above. What stands in one line does not know of each other.
WEB_LAYERS = [
    {"dom.js", "days.js", "icons.js", "server.js"},
    {"receipts.js", "sheet.js"},
    {"chat", "pages", "door.js", "account.js", "notices.js", "news.js"},
    {"app.js"},
]
# Inside a folder, in this order.
WEB_INSIDE = [
    {"markdown.js", "pictures.js", "outbox.js", "page.js", "amounts.js", "charts.js"},
    {"steps.js", "compose.js", "placed.js", "bills.js"},
    {"live.js", "row.js", "noted.js", "noticed.js", "planned.js", "reminded.js"},
    {"chat.js"} | {"reminders.js", "money.js", "book.js", "people.js", "topic.js", "memory.js"},
    {"about.js"},
]


def scripts() -> dict[str, set[str]]:
    """Each file of the page with the files it imports."""
    found = {}
    for path in WEB.rglob("*.js"):
        lines = re.findall(r"^import (?:.* from )?\"(.+)\";$", path.read_text(), re.M)
        assert len(lines) == len(re.findall(r"\bimport\b\s*[\w{*\"(]", path.read_text())), path
        found[str(path.relative_to(WEB))] = {
            str((path.parent / line).resolve().relative_to(WEB)) for line in lines
        }
    return found


def at(layers: list[set[str]], name: str) -> int:
    [number] = [n for n, names in enumerate(layers) if name in names]
    return number


def test_the_page_imports_down():
    for script, others in scripts().items():
        folder, _, name = script.rpartition("/")
        for other in others:
            if folder and other.startswith(f"{folder}/"):
                fine = at(WEB_INSIDE, other.split("/")[1]) < at(WEB_INSIDE, name)
            else:
                fine = at(WEB_LAYERS, other.split("/")[0]) < at(WEB_LAYERS, script.split("/")[0])
            assert fine, f"{script} must not import {other}"
