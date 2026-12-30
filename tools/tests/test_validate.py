#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: Copyright (c) 2026 OpenHarmonyPCDeveloper
"""tools/validate 的测试。

在仓库根目录运行：
    python3 -m unittest discover -s tools/tests
只依赖标准库。其中“与参照实现核对”的测试需要第三方的 jsonschema，没有安装时会跳过。
"""
from __future__ import annotations

import ast
import contextlib
import hashlib
import importlib.machinery
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tools" / "fixtures"
EXAMPLE = ROOT / "examples" / "packages" / "m" / "moonkite-fib"
SCHEMA_DIR = ROOT / "schema"

try:
    import jsonschema  # type: ignore
    from referencing import Registry, Resource  # type: ignore
except ImportError:  # 目标机器上只保证有标准库
    jsonschema = None
    Registry = Resource = None


def _load_module(name: str, path: Path):
    """把没有 .py 扩展名的脚本文件当作模块加载（需要登记到 sys.modules，dataclass 才能工作）。"""
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


V = _load_module("ohos_ports_spec_validate", ROOT / "tools" / "validate")


def run(args, cwd=None):
    """在进程内运行校验工具（带 --json），返回 (退出码, JSON 输出)。"""
    out = io.StringIO()
    old = os.getcwd()
    try:
        if cwd:
            os.chdir(cwd)
        with contextlib.redirect_stdout(out):
            code = V.main([str(a) for a in args] + ["--json"])
    finally:
        os.chdir(old)
    return code, json.loads(out.getvalue())


def usage_error(args):
    """不加 --json 运行一个用法错误的命令行，返回 (退出码, 标准输出, 标准错误)。"""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = V.main([str(a) for a in args])
    return code, out.getvalue(), err.getvalue()


def main_output(args):
    """在进程内运行校验工具，返回 (退出码, 标准输出, 标准错误)。"""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = V.main([str(a) for a in args])
    return code, out.getvalue(), err.getvalue()


def issues_by_file(result, suffix):
    return [i for f in result["files"] if f["path"].replace("\\", "/").endswith(suffix) for i in f["issues"]]


def matches(issue, spec):
    if issue["code"] != spec["code"]:
        return False
    if "path" in spec and issue["path"] != spec["path"]:
        return False
    if "message_contains" in spec and spec["message_contains"] not in issue["message"]:
        return False
    return True


def all_errors(result):
    return [i for f in result["files"] for i in f["issues"] if i["severity"] == "error"]


def all_warnings(result):
    return [i for f in result["files"] for i in f["issues"] if i["severity"] == "warning"]


def duplicates(result):
    """同一个文件里，同一个位置、同一个代码、去掉条件说明后文字相同的问题，出现多于一次的那些。"""
    found = []
    for f in result["files"]:
        keys = [(i["code"], i["path"], i.get("location", ""), re.sub(r"（条件：.*）$", "", i["message"])) for i in f["issues"]]
        found += sorted({k for k in keys if keys.count(k) > 1})
    return found


def unreleased_is_empty(changelog: str) -> bool:
    """CHANGELOG 的 Unreleased 一节里没有记任何改动：没有条目（以“- ”开头的行），也没有分类小标题（###）。没有这一节也算空。"""
    match = re.search(r"^## \[Unreleased\][^\n]*\n(.*?)(?=^## \[|\Z)", changelog, re.S | re.M)
    if match is None:
        return True
    return not re.search(r"^\s*(?:- |### )", match.group(1), re.M)


def _walk_json(node, on_string):
    """访问文档里所有的字符串，包括对象的键名。"""
    if isinstance(node, str):
        on_string(node)
    elif isinstance(node, list):
        for value in node:
            _walk_json(value, on_string)
    elif isinstance(node, dict):
        for key, value in node.items():
            on_string(key)
            _walk_json(value, on_string)


def schema_patterns():
    """仓库所有 Schema 里用到的 pattern。"""
    found = set()

    def walk(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if key == "pattern" and isinstance(value, str):
                    found.add(value)
                else:
                    walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    for path in sorted(SCHEMA_DIR.rglob("*.json")):
        walk(json.loads(path.read_text(encoding="utf-8")))
    return sorted(found)


def strings_in(node):
    """文档里所有的字符串，包括键名。"""
    out = set()
    _walk_json(node, out.add)
    return out


def reference_documents():
    """与参照实现核对的文档：全部样例、示例包和模板里能读成 JSON、而且 kind 是六种之一的文件。"""
    docs = [p for p in (FIXTURES / "files").rglob("*.json") if p.name == "input.json" or p.parent.name == "valid"]
    docs += [p for p in (FIXTURES / "repo").rglob("*.json") if p.name != "expect.json"]
    docs += list(EXAMPLE.rglob("*.json")) + list((ROOT / "templates").glob("*.json"))
    for path in docs:
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            continue
        if isinstance(doc, dict) and doc.get("kind") in V.KIND_SCHEMA:
            yield path, doc


def ends_with_newline(node) -> bool:
    """文档里是否有字符串以换行符结尾。"""
    return any(s.endswith("\n") for s in strings_in(node))


def without_trailing_newline(node):
    """深拷贝一份文档，去掉每个字符串末尾的一个换行符（键名不变）。"""
    if isinstance(node, str):
        return node[:-1] if node.endswith("\n") else node
    if isinstance(node, list):
        return [without_trailing_newline(value) for value in node]
    if isinstance(node, dict):
        return {key: without_trailing_newline(value) for key, value in node.items()}
    return node


def tracked_json_files():
    """git 工作区里已跟踪的 JSON 文件（Path 的列表，已排序）。仓库目录不是 git 工作区，或者取不到列表时返回 None。"""
    if not (ROOT / ".git").exists():
        return None
    try:
        proc = subprocess.run(["git", "ls-files", "-z", "--", "*.json"], cwd=str(ROOT), capture_output=True, check=False)
    except OSError:
        return None
    if proc.returncode != 0:
        return None
    names = [os.fsdecode(part) for part in proc.stdout.split(b"\0") if part]
    if not names:
        return None
    return sorted(ROOT / name for name in names)


class TestWhenExpressions(unittest.TestCase):
    def test_parse_and_eval(self):
        cases = [
            ('runtime_version < "3.13"', {"runtime_version": "3.12"}, True),
            ('runtime_version < "3.13"', {"runtime_version": "3.13"}, False),
            ('runtime_version <= "3.12"', {"runtime_version": "3.12.0"}, True),
            ('runtime_version == "3.12.15"', {"runtime_version": "3.12.15"}, True),
            ('runtime == "python-3.12"', {"runtime": "python-3.12"}, True),
            ('runtime != "python-3.12"', {"runtime": "python-3.13"}, True),
            ('runtime_name == "python"', {"runtime_name": "python"}, True),
            ('arch != "aarch64"', {"arch": "x86_64"}, True),
            ('abi_generation >= 1 and api_level < 20', {"abi_generation": 2, "api_level": 26}, False),
            ('abi_generation >= 1 or api_level < 20', {"abi_generation": 2, "api_level": 26}, True),
            ('(arch == "aarch64" or arch == "x86_64") and runtime_version > "3.12.9"', {"arch": "x86_64", "runtime_version": "3.12.15"}, True),
        ]
        for expr, ctx, expected in cases:
            node = V.parse_when(expr)
            variables = {k: "version" if k.endswith("version") else ("integer" if k in ("abi_generation", "api_level") else "string") for k in ctx}
            self.assertEqual(V.eval_when(node, ctx, variables), expected, expr)

    def test_syntax_errors(self):
        for expr in [
            "",
            "runtime_version",
            "runtime_version <",
            'runtime_version < 3.13',
            "runtime_version < '3.13'",
            "(runtime_version < \"3.13\"",
            'runtime_version < "3.13")',
            'and runtime_version < "3.13"',
            'runtime_version < "3.13" runtime_version > "3.12"',
            "3.13 < runtime_version",
            "runtime version < \"3.13\"",
        ]:
            with self.assertRaises(V.WhenError, msg=expr):
                V.parse_when(expr)

    def test_check_when(self):
        variables = {"runtime": "string", "runtime_name": "string", "runtime_version": "version", "abi_generation": "integer", "api_level": "integer", "arch": "string"}
        self.assertIsNone(V.check_when(V.parse_when('runtime_version >= "3.12"'), variables))
        self.assertIsNone(V.check_when(V.parse_when('runtime == "python-3.12"'), variables))
        self.assertIn("未知的变量", V.check_when(V.parse_when('runtime_verion >= "3.12"'), variables))
        # 运行时只用 runtime、runtime_name、runtime_version 表示；其他名字都是未知的变量
        self.assertIn("未知的变量", V.check_when(V.parse_when('python_version >= "3.12"'), variables))
        self.assertIn("整数", V.check_when(V.parse_when('api_level == "26"'), variables))
        self.assertIn("双引号字符串", V.check_when(V.parse_when("arch == 26"), variables))
        self.assertIn("== 和 !=", V.check_when(V.parse_when('arch < "b"'), variables))
        self.assertIn("== 和 !=", V.check_when(V.parse_when('runtime < "python-3.13"'), variables))

    def test_runtime_cell_and_declared_variables(self):
        # 每个软件的运行时用“运行时的名字 + 运行时的具体版本”表示，取值来自运行时登记条目
        expected = {"runtime": "python-3.13", "runtime_name": "python", "runtime_version": "3.13.11", "abi_generation": 1, "api_level": 26, "arch": "aarch64"}
        registry = V.RuntimesRegistry(json.loads((FIXTURES / "files" / "valid" / "runtimes.json").read_text(encoding="utf-8")), "runtimes.json")
        self.assertEqual(registry.cell("python-3.13"), expected)
        self.assertEqual(registry.cell("pypy-3.10"), None)
        declared = V.Context().when_variables("python")
        self.assertEqual(set(declared), set(expected))
        self.assertEqual(declared, V.Context().when_variables(None))

    def test_compare_versions(self):
        # 按 PEP 440 的次序：dev < a < b < rc < 正式版 < post；3.13 等于 3.13.0。
        ordered = [
            "3.9", "3.10", "3.12", "3.12.0",
            "3.12.1rc1", "3.12.1", "3.12.1.post1",
            "3.13.0.dev1", "3.13.0a1", "3.13.0a2", "3.13.0b2", "3.13.0rc1", "3.13.0", "3.13", "3.13.1",
        ]
        for a, b in zip(ordered, ordered[1:]):
            self.assertLessEqual(V.compare_versions(a, b), 0, "%s <= %s" % (a, b))
        self.assertEqual(V.compare_versions("3.12", "3.12.0"), 0)
        self.assertLess(V.compare_versions("3.12.0dev1", "3.12.0a1"), 0)
        self.assertLess(V.compare_versions("3.12.0a1", "3.12.0b1"), 0)
        self.assertLess(V.compare_versions("3.12.0rc1", "3.12.0"), 0)
        self.assertGreater(V.compare_versions("3.12.0", "3.12.0rc1"), 0)
        self.assertLess(V.compare_versions("3.12.0", "3.12.0.post1"), 0)
        self.assertLess(V.compare_versions("3.12", "3.13"), 0)
        self.assertEqual(V.compare_versions("3.12.15", "3.12.15"), 0)


class TestSchemaFiles(unittest.TestCase):
    # 值是 Schema 的关键字，以及值是“Schema 列表”“名字到 Schema 的映射”的关键字。
    SINGLE = {"items", "additionalProperties", "unevaluatedProperties", "not", "if", "then", "else", "propertyNames", "contains"}
    MANY = {"allOf", "anyOf", "oneOf", "prefixItems"}
    NAMED = {"properties", "patternProperties", "$defs", "dependentSchemas"}

    def test_schemas_use_supported_keywords(self):
        known_formats = set(V.FORMATS)

        def walk(schema, where):
            for key, value in schema.items():
                if key not in V.SUPPORTED_KEYWORDS and not key.startswith("x-"):
                    self.fail("%s 用了校验工具不支持的关键字 %r" % (where, key))
                if key == "format":
                    self.assertIn(value, known_formats, "%s 用了未实现的 format %r" % (where, value))
                if key in self.SINGLE and isinstance(value, dict):
                    walk(value, where)
                elif key in self.MANY:
                    for sub in value:
                        walk(sub, where)
                elif key in self.NAMED:
                    for sub in value.values():
                        walk(sub, where)

        for path in sorted(SCHEMA_DIR.rglob("*.json")):
            walk(json.loads(path.read_text(encoding="utf-8")), path.relative_to(ROOT).as_posix())

    def test_kind_schema_table_points_to_existing_files(self):
        for kind, filename in V.KIND_SCHEMA.items():
            self.assertTrue((SCHEMA_DIR / filename).is_file(), kind)

    def test_unregistered_ecosystem_enum_lists_registered_ecosystems(self):
        # “生态名不在已登记的生态里”那一段用 not 加 enum 列出已登记的生态，必须与 schema/ecosystems/ 下的文件名一致，顺序不作要求；
        # 登记新生态时漏改这里，新生态的扩展字段会被拒绝
        registered = {p.name[: -len(V.ECOSYSTEM_SUFFIX)] for p in (SCHEMA_DIR / V.ECOSYSTEMS_DIRNAME).glob("*" + V.ECOSYSTEM_SUFFIX) if p.is_file()}
        self.assertTrue(registered)
        marker = "不在已登记的生态里"
        for filename in ("runtimes.schema.json", "build-record.schema.json"):
            with self.subTest(schema=filename):
                doc = json.loads((SCHEMA_DIR / filename).read_text(encoding="utf-8"))
                branches = [s for s in doc["allOf"] if marker in str(V._as_dict(s.get("if")).get("x-condition", ""))]
                self.assertEqual(len(branches), 1, "allOf 里应当恰有一段条件是“生态名%s”的 if/then" % marker)
                self.assertEqual(sorted(TestAddingEcosystem._find_not(branches[0]["if"])["enum"]), sorted(registered))

    def test_taxonomy_is_consistent(self):
        taxonomy = V.load_taxonomy(ROOT / "taxonomy.json")
        self.assertEqual(len(taxonomy.categories), 16)
        self.assertEqual(set(taxonomy.facets), {"role", "interface", "audience", "languages"})
        # 适用人群与 PyPI 的 Intended Audience 分类器对应，不含 Religion
        self.assertEqual(len(taxonomy.facets["audience"]), 13)
        self.assertNotIn("Religion", taxonomy.facets["audience"])
        # 实现语言是 GitHub Linguist 的编程语言清单（c++ 的 id 不按转写规则，也不收转写出的 cpp），加上 other
        languages = taxonomy.facets["languages"]
        self.assertEqual(len(languages), 590)
        self.assertTrue({"python", "c", "c++", "rust", "go", "typescript", "zig", "shell", "assembly", "other"} <= languages)
        self.assertTrue({"csharp", "ada", "objective-c", "objective-cpp", "plsql", "swift", "julia", "mojo", "verilog", "vhdl", "cobol"} <= languages, sorted(languages))
        self.assertFalse({"cpp"} & languages)
        topics = {t for ts in taxonomy.categories.values() for t in ts}
        self.assertIn("computer-use", topics)
        ids = [r["id"] for r in taxonomy.rules]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual({r["result"]["category"] for r in taxonomy.rules}, set(taxonomy.categories))


class TestSingleFileFixtures(unittest.TestCase):
    def test_valid_files_pass_without_warnings(self):
        for path in sorted((FIXTURES / "files" / "valid").glob("*.json")):
            with self.subTest(path=path.name):
                code, result = run([path])
                self.assertEqual((code, result["error_count"], result["warning_count"]), (0, 0, 0), json.dumps(result, ensure_ascii=False, indent=1))

    def test_rebuild_keeps_record_id(self):
        # 输入不变时产物的 sha256 不变；输入变了，重新构建后更新同一条构建记录的 sha256 和发布时间，record_id 不变
        valid = FIXTURES / "files" / "valid"
        first = json.loads((valid / "build-record.json").read_text(encoding="utf-8"))
        again = json.loads((valid / "build-record.republished.json").read_text(encoding="utf-8"))
        self.assertEqual(first["identity"], again["identity"])
        self.assertEqual(first["record_id"], again["record_id"])
        self.assertEqual(first["artifact"]["filename"], again["artifact"]["filename"])
        self.assertNotEqual(first["artifact"]["sha256"], again["artifact"]["sha256"])
        self.assertLess(first["artifact"]["published_at"], again["artifact"]["published_at"])
        for record in (first, again):
            self.assertNotIn("revision", record["identity"])

    def test_maintainers_optional_forms_pass(self):
        # maintainers 本身可选；写了时每一项是对象，account 必填，email 和 url 可选
        package = json.loads((FIXTURES / "files" / "valid" / "package.json").read_text(encoding="utf-8"))
        self.assertEqual(
            package["maintainers"],
            [{"account": "moonkite-maintainers", "email": "moonkite-maintainers@example.invalid", "url": "https://example.invalid/moonkite-maintainers"}],
        )
        forms = (
            None,  # 省略
            [],  # 空数组
            [{"account": "moonkite-maintainers"}],  # 只有账号名
            [{"account": "moonkite-maintainers", "email": "moonkite-maintainers@example.invalid"}],  # 账号名和邮箱
            [{"account": "moonkite-maintainers", "url": "https://example.invalid/moonkite-maintainers"}],  # 账号名和地址
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "package.json"
            for maintainers in forms:
                with self.subTest(maintainers=maintainers):
                    doc = dict(package)
                    if maintainers is None:
                        doc.pop("maintainers")
                    else:
                        doc["maintainers"] = maintainers
                    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                    code, result = run([path])
                    self.assertEqual((code, result["error_count"], result["warning_count"]), (0, 0, 0), json.dumps(result, ensure_ascii=False, indent=1))

    def test_invalid_files_report_expected_issues(self):
        cases = sorted(p for p in (FIXTURES / "files" / "invalid").iterdir() if p.is_dir())
        self.assertGreater(len(cases), 50)
        for case in cases:
            with self.subTest(case=case.name):
                expect = json.loads((case / "expect.json").read_text(encoding="utf-8"))
                code, result = run([case / "input.json"])
                self.assertEqual(code, 0 if expect["ok"] else 1, json.dumps(result, ensure_ascii=False, indent=1))
                issues = [i for f in result["files"] for i in f["issues"]]
                self.assertEqual(duplicates(result), [], "%s 的报告里有重复的问题" % case.name)
                for spec in expect["errors"]:
                    self.assertTrue(any(matches(i, spec) for i in issues), "%s 里没有报告 %s；实际报告：%s" % (case.name, spec, json.dumps(issues, ensure_ascii=False)))
                for spec in expect["warnings"]:
                    self.assertTrue(any(matches(i, spec) for i in issues), "%s 里没有警告 %s；实际报告：%s" % (case.name, spec, json.dumps(issues, ensure_ascii=False)))
                if expect["ok"]:
                    self.assertEqual(result["error_count"], 0, json.dumps(result, ensure_ascii=False, indent=1))
                else:
                    self.assertEqual(result["error_count"] > 0, True)


class TestRepoFixtures(unittest.TestCase):
    def test_repo_cases(self):
        cases = sorted(p for p in (FIXTURES / "repo").iterdir() if p.is_dir())
        self.assertGreater(len(cases), 25)
        for case in cases:
            with self.subTest(case=case.name):
                expect = json.loads((case / "expect.json").read_text(encoding="utf-8"))
                code, result = run([case / "repo"])
                self.assertEqual(code, 0 if expect["ok"] else 1, json.dumps(result, ensure_ascii=False, indent=1))
                issues = [i for f in result["files"] for i in f["issues"]]
                self.assertEqual(duplicates(result), [], "%s 的报告里有重复的问题" % case.name)
                for spec in expect["errors"]:
                    self.assertTrue(any(matches(i, spec) for i in issues_by_file(result, spec["file"])), "%s 里没有报告 %s" % (case.name, spec))
                for spec in expect["warnings"]:
                    self.assertTrue(any(matches(i, spec) for i in issues_by_file(result, spec["file"])), "%s 里没有警告 %s" % (case.name, spec))
                if expect["ok"]:
                    self.assertEqual(result["error_count"], 0)
                    if not expect["warnings"]:
                        self.assertEqual(result["warning_count"], 0, json.dumps(result, ensure_ascii=False, indent=1))

    def test_ok_repo_uses_runtimes_file(self):
        code, result = run([FIXTURES / "repo" / "ok" / "repo"])
        self.assertTrue(result["runtimes_file"].endswith("builders/runtimes.json"), result["runtimes_file"])


def _record_id(kind, identity):
    """与 docs/流程规则.md 的拼接规则相同：记录种类和 identity 的四项，按顺序用换行符拼接后取 sha256。"""
    values = [kind] + [str(identity.get(k, "")) for k in ("ecosystem", "name", "version", "runtime")]
    return hashlib.sha256("\n".join(values).encode("utf-8")).hexdigest()


class TestRecordId(unittest.TestCase):
    """记录编号由记录种类和 identity 的四项共五项算出，写法见 docs/流程规则.md。"""

    DOCUMENTED = {"ecosystem": "python", "name": "moonkite-fib", "version": "1.2.0", "runtime": "python-3.12"}

    def test_five_items_in_order(self):
        text = "build-record\npython\nmoonkite-fib\n1.2.0\npython-3.12"
        self.assertEqual(V.expected_record_id("build-record", self.DOCUMENTED), hashlib.sha256(text.encode("utf-8")).hexdigest())
        self.assertEqual(V.expected_record_id("build-record", self.DOCUMENTED), _record_id("build-record", self.DOCUMENTED))

    def test_kind_tells_build_and_verify_records_apart(self):
        # 同一个包版本在同一个运行时上两种记录先后存在时（例如先是验证兼容，后来改成需要适配），编号不同
        build = _record_id("build-record", self.DOCUMENTED)
        verify = _record_id("verify-record", self.DOCUMENTED)
        self.assertNotEqual(build, verify)
        valid = FIXTURES / "files" / "valid"
        first = json.loads((valid / "build-record.json").read_text(encoding="utf-8"))
        self.assertEqual(first["record_id"], _record_id("build-record", first["identity"]))
        # 把验证记录换成与构建记录相同的 identity：通过校验，编号仍然与构建记录的不同
        same = json.loads((valid / "verify-record.json").read_text(encoding="utf-8"))
        same["identity"] = dict(first["identity"])
        same["record_id"] = _record_id("verify-record", same["identity"])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "verify-record.json"
            path.write_text(json.dumps(same, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            code, result = run([path])
            self.assertEqual((code, result["error_count"]), (0, 0), json.dumps(result, ensure_ascii=False, indent=1))
        self.assertNotEqual(same["record_id"], first["record_id"])

    def test_documented_example(self):
        # 文档里的示例文本和哈希与规则一致
        text = (ROOT / "docs" / "流程规则.md").read_text(encoding="utf-8")
        self.assertIn("```\nbuild-record\npython\nmoonkite-fib\n1.2.0\npython-3.12\n```", text)
        hashes = re.findall(r"它的 sha256 是 `([0-9a-f]{64})`", text)
        self.assertEqual(hashes, [_record_id("build-record", self.DOCUMENTED)])

    def test_every_item_of_record_id_rejects_newlines(self):
        # docs/流程规则.md：五项的取值都不能含有换行符。中间、末尾、回车的换行符都拦住。
        # identity 四项的约束都写成 not 加 pattern，不依赖 $ 的含义：换用别的校验器（例如 Python 的 jsonschema，
        # 它的 $ 还能匹配在末尾换行符之前）时，末尾的换行符也拦得住。kind 是固定的两个值之一。
        valid = FIXTURES / "files" / "valid"
        not_newline = "不允许的取值：含有换行符"
        cases = [
            ("ecosystem", "py\nthon", "schema/not", not_newline),
            ("ecosystem", "python\n", "schema/not", not_newline),
            ("name", "moonkite\nfib", "schema/not", not_newline),
            ("name", "moonkite-fib\n", "schema/not", not_newline),
            ("version", "1.2\r\n0", "schema/not", not_newline),
            ("version", "1.2.0\n", "schema/not", not_newline),
            ("runtime", "python-3\n.12", "schema/not", not_newline),
            ("runtime", "python-3.12\n", "schema/not", not_newline),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            for kind, filename in (("build-record", "build-record.json"), ("verify-record", "verify-record.json")):
                original = json.loads((valid / filename).read_text(encoding="utf-8"))
                for field, value, code, message in cases:
                    with self.subTest(kind=kind, field=field, value=value):
                        doc = json.loads(json.dumps(original))
                        doc["identity"][field] = value
                        path = Path(tmp) / filename
                        path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                        exit_code, result = run([path])
                        self.assertEqual(exit_code, 1)
                        errors = {(i["code"], i["path"]): i["message"] for i in all_errors(result)}
                        self.assertIn((code, "/identity/" + field), errors, json.dumps(result, ensure_ascii=False))
                        if message:
                            self.assertEqual(errors[(code, "/identity/" + field)], message)
                with self.subTest(kind=kind, field="kind"):
                    doc = json.loads(json.dumps(original))
                    doc["kind"] += "\n"
                    path = Path(tmp) / filename
                    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                    exit_code, result = run([path])
                    self.assertEqual(exit_code, 1)
                    self.assertIn("kind/unknown", {i["code"] for i in all_errors(result)})


class TestPatternDollar(unittest.TestCase):
    """pattern 里行尾的 $ 按 ECMA-262 的语义执行：不带多行标志时，只匹配字符串的真正末尾。

    Python 的 re 里 $ 还能匹配在末尾换行符之前，"abc\n" 能通过 ^abc$ 这样的 pattern。校验工具在执行前把这样的 $ 改写成
    只匹配字符串末尾的写法（tools/validate 的 _ecma_regex），pattern 和 format 检查里的正则都是这样处理的。
    改写只针对 $；pattern 其余部分按 Python 的 re 规则理解，例如字符类的划分。"""

    @staticmethod
    def _rejected(schema, value):
        """按一个只含 pattern（或 format）的小 Schema 检查一个字符串，返回是否不通过。"""
        return bool(V.SchemaRegistry()._v(value, schema, SCHEMA_DIR, "", 0).errors)

    def test_dollar_matches_only_the_end_of_the_string(self):
        schema = {"pattern": "^a$"}
        self.assertFalse(self._rejected(schema, "a"))
        for value in ("a\n", "a\r\n", "\na", "ba", "ab"):
            with self.subTest(value=value):
                self.assertTrue(self._rejected(schema, value), repr(value))
        # pattern 仍然是不锚定的查找，部分匹配即可；这一点没有变
        self.assertFalse(self._rejected({"pattern": "a$"}, "ba"))
        self.assertTrue(self._rejected({"pattern": "a$"}, "ba\n"))

    def test_trailing_newline_in_real_fields(self):
        record = json.loads((FIXTURES / "files" / "valid" / "build-record.json").read_text(encoding="utf-8"))
        commit = record["provenance"]["commit"]
        self.assertRegex(commit, r"^[0-9a-f]{40}$")  # 一份真实格式的提交号：40 位十六进制
        self.assertEqual(record["identity"]["runtime"], "python-3.12")
        # identity.runtime 另有“不含换行符”的约束（not），所以这里用 runtime 对象的 key：它只靠 pattern 里行尾的 $
        cases = {
            "provenance.commit": ("/provenance/commit", lambda d: d["provenance"].update(commit=commit + "\n")),
            "runtime.key": ("/runtime/key", lambda d: d["runtime"].update(key="python-3.12\n")),
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "build-record.json"
            for name, (pointer, mutate) in cases.items():
                with self.subTest(field=name):
                    doc = json.loads(json.dumps(record))
                    mutate(doc)
                    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                    code, result = run([path])
                    self.assertEqual(code, 1)
                    self.assertEqual([(i["code"], i["path"]) for i in all_errors(result)], [("schema/pattern", pointer)], json.dumps(result, ensure_ascii=False))

    def test_format_checks(self):
        # format 检查里的正则同样处理
        samples = {
            "sha256": "0" * 64,
            "uri": "https://example.invalid/x",
            "email": "moonkite-maintainers@example.invalid",
            "uuid": "01234567-89ab-cdef-0123-456789abcdef",
            "time": "12:00:00Z",
        }
        for fmt, value in samples.items():
            with self.subTest(format=fmt):
                self.assertTrue(V.FORMATS[fmt][0](value))
                self.assertFalse(V.FORMATS[fmt][0](value + "\n"))

    def test_only_unescaped_dollars_outside_classes_are_rewritten(self):
        # 转义的 \$ 和字符类里的 $ 都是字面量，不动；自带多行标志的 pattern 也不动，$ 的含义由标志决定
        rewrite = V._ecma_regex
        self.assertEqual(rewrite(r"^a$"), r"^a\Z")
        self.assertEqual(rewrite(r"^\$$"), r"^\$\Z")
        self.assertEqual(rewrite(r"^[a$]$"), r"^[a$]\Z")
        # 字符类里还没有成员时，Python 的 re 把 ] 当字面量，$ 仍在字符类里，不动。这是 Python 的规则：
        # ECMA-262 里 [] 是空字符类，同一条 pattern 的含义不同，改写不处理这类差别
        self.assertEqual(rewrite(r"^[]$]$"), r"^[]$]\Z")
        self.assertEqual(rewrite(r"^[^]$]$"), r"^[^]$]\Z")  # 同上，前面有取反的 ^
        self.assertEqual(rewrite(r"^\\$"), r"^\\\Z")  # 转义的反斜杠之后，$ 仍然是行尾
        self.assertEqual(rewrite(r"(?m)^a$"), r"(?m)^a$")
        self.assertEqual(rewrite(r"(?im:^a$)"), r"(?im:^a$)")
        cases = [
            (r"^\$$", "$", "$\n"),
            (r"^[a$]$", "$", "b"),
            # 这两条的结论按 Python 的规则：[]$] 是含有 ] 和 $ 的字符类
            (r"^[]$]$", "]", "$\n"),
            (r"^[^]$]$", "a", "]"),
            (r"^\\$", "\\", "\\\n"),
            (r"(?m)^a$", "x\na\ny", "x\nb\ny"),
        ]
        for pattern, accepted, rejected in cases:
            with self.subTest(pattern=pattern):
                self.assertFalse(self._rejected({"pattern": pattern}, accepted), repr(accepted))
                self.assertTrue(self._rejected({"pattern": pattern}, rejected), repr(rejected))

    def test_rewrite_changes_nothing_else(self):
        # 对仓库里所有的 pattern：不以换行符结尾的字符串，改写前后结论相同；以换行符结尾的字符串，只可能从“匹配”变成“不匹配”
        strings = {"", "a", "\n", "a\n", "abc\n\n", "$", "]\n", "python-3.12", "python-3.12\n", "\r\n"}
        for path in list((FIXTURES / "files" / "valid").glob("*.json")) + list(EXAMPLE.rglob("*.json")):
            strings.update(strings_in(json.loads(path.read_text(encoding="utf-8"))))
        strings |= {s + "\n" for s in strings if s}
        checked = 0
        for pattern in schema_patterns():
            for value in strings:
                before = bool(re.search(pattern, value))
                after = bool(V._ecma_search(pattern, value))
                checked += 1
                if value.endswith("\n"):
                    self.assertFalse(after and not before, (pattern, value))
                else:
                    self.assertEqual(after, before, (pattern, value))
        self.assertGreater(checked, 1000)


class TestReport(unittest.TestCase):
    """报告里的每个问题只出现一次。"""

    @staticmethod
    def _errors_of(doc):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / (doc["kind"] + ".json")
            path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            code, result = run([path])
        return code, [(i["code"], i["path"], i["message"]) for i in all_errors(result)]

    def test_snapshot_problem_is_reported_once(self):
        # 通用部分和 Python 扩展各引用一次快照的定义。快照里缺少通用字段、或通用字段的类型不对时，同一个问题只报一条
        build = json.loads((FIXTURES / "files" / "valid" / "build-record.json").read_text(encoding="utf-8"))
        missing = json.loads(json.dumps(build))
        del missing["metadata_snapshot"]["license"]
        wrong_type = json.loads(json.dumps(build))
        wrong_type["metadata_snapshot"]["topics"] = "mathematics"
        for label, doc in (("missing", missing), ("wrong type", wrong_type)):
            with self.subTest(case=label):
                code, errors = self._errors_of(doc)
                self.assertEqual(code, 1)
                self.assertEqual(len(errors), 1, errors)
                # 留下的是不带条件说明的那条：这个要求对每个生态都成立，说“python 时”反而把范围说窄了
                self.assertEqual(errors[0][0], "schema/required" if label == "missing" else "schema/type")
                self.assertNotIn("条件", errors[0][2])

    def test_requirement_of_the_ecosystem_extension_keeps_its_condition(self):
        # 只在生态扩展里有的要求（backend 为 custom 时 script 必填）没有不带条件说明的对应项，照常报告并带着条件说明
        port = json.loads((FIXTURES / "files" / "invalid" / "port-custom-without-script" / "input.json").read_text(encoding="utf-8"))
        code, errors = self._errors_of(port)
        self.assertEqual(code, 1)
        self.assertEqual(errors, [("schema/required", "/ecosystem", "缺少必填字段 script（条件：backend 为 custom 时 script 必填）")])


class TestSnapshotTaxonomyVersion(unittest.TestCase):
    """构建记录的快照记下构建时的词表版本；与当前词表不同时，这份记录已经作废。"""

    def test_stale_snapshot_is_an_error(self):
        record = json.loads((FIXTURES / "files" / "valid" / "build-record.json").read_text(encoding="utf-8"))
        current = V.load_taxonomy(ROOT / "taxonomy.json").version
        self.assertEqual(record["metadata_snapshot"]["taxonomy_version"], current)
        # 用一份版本号加了一的词表模拟“词表升级之后”
        taxonomy = json.loads((ROOT / "taxonomy.json").read_text(encoding="utf-8"))
        taxonomy["taxonomy_version"] = current + 1
        with tempfile.TemporaryDirectory() as tmp:
            new_taxonomy = Path(tmp) / "taxonomy.json"
            new_taxonomy.write_text(json.dumps(taxonomy, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            path = Path(tmp) / "build-record.json"
            path.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            # 旧记录的快照版本落后于词表：报错，并且不再拿当前词表检查快照里的分类
            code, result = run([path, "--taxonomy", new_taxonomy])
            self.assertEqual(code, 1)
            errors = all_errors(result)
            self.assertEqual([i["code"] for i in errors], ["taxonomy/snapshot-version"], json.dumps(result, ensure_ascii=False))
            self.assertEqual(errors[0]["path"], "/metadata_snapshot/taxonomy_version")
            # 版本相同时，照旧检查快照里的一级分类和二级主题
            bad = json.loads(json.dumps(record))
            bad["metadata_snapshot"]["category"] = "no-such-category"
            path.write_text(json.dumps(bad, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            code, result = run([path])
            self.assertEqual([i["code"] for i in all_errors(result)], ["taxonomy/category"])


class TestRuntimeRegistry(unittest.TestCase):
    """运行时登记条目里的取值都是单行值：name、version 参与 when 表达式的求值（runtime_name、runtime_version），
    abi_tag、kernel 用来说明运行时环境。所以不能含有换行符。"""

    def test_name_and_version_reject_newlines(self):
        registry = json.loads((FIXTURES / "files" / "valid" / "runtimes.json").read_text(encoding="utf-8"))
        entry = registry["runtimes"]["python-3.12"]
        self.assertEqual((entry["name"], entry["version"]), ("python", "3.12.15"))
        cases = [
            ("name", "py\nthon"),
            ("name", "python\n"),
            ("name", "python\r\n"),
            ("name", "py\rthon"),
            ("version", "3.12\n15"),
            ("version", "3.12.15\n"),
            ("version", "3.12.15\r\n"),
            ("version", "3.12\r15"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "runtimes.json"
            for field, value in cases:
                with self.subTest(field=field, value=value):
                    doc = json.loads(json.dumps(registry))
                    doc["runtimes"]["python-3.12"][field] = value
                    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                    code, result = run([path])
                    errors = all_errors(result)
                    self.assertEqual(code, 1)
                    self.assertEqual([(i["code"], i["path"]) for i in errors], [("schema/not", "/runtimes/python-3.12/" + field)], json.dumps(result, ensure_ascii=False))
                    self.assertIn("换行符", errors[0]["message"])

    def test_abi_tag_and_kernel_reject_newlines(self):
        # 登记条目里的运行时信息用来说明运行时环境，都是单行值；abi_tag、kernel 没有时仍然可以是 null
        registry = json.loads((FIXTURES / "files" / "valid" / "runtimes.json").read_text(encoding="utf-8"))
        entry = registry["runtimes"]["python-3.12"]
        self.assertEqual((entry["abi_tag"], entry["kernel"]), ("cp312", "1.13.0"))
        cases = [
            ("abi_tag", "cp3\n12"),
            ("abi_tag", "cp312\n"),
            ("abi_tag", "cp312\r\n"),
            ("abi_tag", "cp3\r12"),
            ("kernel", "1.13\n.0"),
            ("kernel", "1.13.0\n"),
            ("kernel", "1.13.0\r\n"),
            ("kernel", "1.13\r.0"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "runtimes.json"
            for field, value in cases:
                with self.subTest(field=field, value=value):
                    doc = json.loads(json.dumps(registry))
                    doc["runtimes"]["python-3.12"][field] = value
                    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                    code, result = run([path])
                    errors = all_errors(result)
                    self.assertEqual(code, 1)
                    self.assertEqual([(i["code"], i["path"]) for i in errors], [("schema/not", "/runtimes/python-3.12/" + field)], json.dumps(result, ensure_ascii=False))
                    self.assertIn("换行符", errors[0]["message"])
            for field in ("abi_tag", "kernel"):
                with self.subTest(field=field, value=None):
                    doc = json.loads(json.dumps(registry))
                    doc["runtimes"]["python-3.12"][field] = None
                    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                    code, result = run([path])
                    self.assertEqual((code, result["error_count"], result["warning_count"]), (0, 0, 0), json.dumps(result, ensure_ascii=False, indent=1))


class TestRecordRuntimeInfo(unittest.TestCase):
    """构建记录、验证记录里 runtime 对象的 name、version、abi_tag、kernel 用来说明运行时环境，都是单行值。"""

    CASES = [
        ("name", "py\nthon"),
        ("name", "python\n"),
        ("name", "py\rthon"),
        ("version", "3.12\n15"),
        ("version", "3.12.15\n"),
        ("version", "3.12.15\r\n"),
        ("abi_tag", "cp3\n12"),
        ("abi_tag", "cp312\n"),
        ("abi_tag", "cp312\r\n"),
        ("kernel", "1.13\n.0"),
        ("kernel", "1.13.0\n"),
        ("kernel", "1.13\r.0"),
    ]

    def test_runtime_object_rejects_newlines(self):
        valid = FIXTURES / "files" / "valid"
        with tempfile.TemporaryDirectory() as tmp:
            for kind, filename in (("build-record", "build-record.json"), ("verify-record", "verify-record.json")):
                original = json.loads((valid / filename).read_text(encoding="utf-8"))
                self.assertEqual(
                    (original["runtime"]["name"], original["runtime"]["version"], original["runtime"]["abi_tag"], original["runtime"]["kernel"]),
                    ("python", "3.12.15", "cp312", "1.13.0"),
                )
                path = Path(tmp) / filename
                for field, value in self.CASES:
                    with self.subTest(kind=kind, field=field, value=value):
                        doc = json.loads(json.dumps(original))
                        doc["runtime"][field] = value
                        path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                        code, result = run([path])
                        self.assertEqual(code, 1)
                        self.assertEqual(
                            [(i["code"], i["path"], i["message"]) for i in all_errors(result)],
                            [("schema/not", "/runtime/" + field, "不允许的取值：含有换行符")],
                            json.dumps(result, ensure_ascii=False),
                        )
                # abi_tag、kernel 没有时仍然可以是 null
                for field in ("abi_tag", "kernel"):
                    with self.subTest(kind=kind, field=field, value=None):
                        doc = json.loads(json.dumps(original))
                        doc["runtime"][field] = None
                        path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                        code, result = run([path])
                        self.assertEqual((code, result["error_count"], result["warning_count"]), (0, 0, 0), json.dumps(result, ensure_ascii=False, indent=1))


class TestAddingEcosystem(unittest.TestCase):
    """照 schema/ecosystems/README.md 的步骤新增一个生态（这里用虚构的 demo）之后，这个生态的文件能通过校验；
    没有登记的生态名会被拒绝。步骤都写在 register() 里，文档里的步骤改了，这里要跟着改。"""

    ECO = "demo"
    DEMO_SCHEMA = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "demo 生态扩展（测试用）",
        "description": "测试用的最小生态 Schema。",
        "$defs": {
            "name": {"type": "string", "const": "demo", "description": "生态名。"},
            "port": {
                "type": "object",
                "additionalProperties": False,
                "required": ["name"],
                "description": "port.json 的 ecosystem 对象。",
                "properties": {
                    "name": {"$ref": "#/$defs/name"},
                    "demo_flag": {"type": "string", "description": "demo 特有的字段。"},
                },
            },
            "compat": {
                "type": "object",
                "additionalProperties": False,
                "required": ["name"],
                "description": "compat.json 的 ecosystem 对象。",
                "properties": {"name": {"$ref": "#/$defs/name"}},
            },
            "port_file": {"description": "对 port.json 通用字段的额外约束。", "properties": {}},
            "compat_file": {"description": "对 compat.json 通用字段的额外约束。", "properties": {}},
            "build_record_file": {
                "description": "对构建记录的额外约束。",
                "properties": {
                    "metadata_snapshot": {
                        "allOf": [
                            {"$ref": "../common/basics.schema.json#/$defs/metadata-snapshot"},
                            {"properties": {"demo": {"type": "object", "description": "demo 生态在 metadata_snapshot 里的扩展字段。"}}},
                        ],
                        "unevaluatedProperties": False,
                    }
                },
            },
            "verify_record_file": {"description": "对验证记录的额外约束。", "properties": {}},
            "runtime_entry": {
                "description": "demo 生态的运行时登记条目。",
                "allOf": [
                    {"$ref": "../common/basics.schema.json#/$defs/runtime-entry"},
                    {"type": "object", "properties": {"target_triple": {"type": "string", "description": "demo 特有的字段。"}}},
                ],
                "unevaluatedProperties": False,
            },
        },
    }

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.spec = self.root / "spec"
        shutil.copytree(SCHEMA_DIR, self.spec / "schema")
        shutil.copy2(ROOT / "taxonomy.json", self.spec / "taxonomy.json")

    def _write_json(self, path, doc):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def _load_schema(self, filename):
        return json.loads((self.spec / "schema" / filename).read_text(encoding="utf-8"))

    def _branch(self, name_path, def_name):
        """“生态名是 demo 时引用 demo 的定义”这一段 if/then。name_path 是生态名在文件里的位置，例如 ("identity", "ecosystem")。"""
        condition = {"const": self.ECO}
        for key in reversed(name_path[1:]):
            condition = {"required": [key], "properties": {key: condition}}
        return {
            "description": "生态扩展部分的额外约束（%s）。" % self.ECO,
            "if": {"x-condition": "生态名为 %s 时" % self.ECO, "required": [name_path[0]], "properties": {name_path[0]: condition}},
            "then": {"$ref": "ecosystems/%s.schema.json#/$defs/%s" % (self.ECO, def_name)},
        }

    def register(self, list_in_unregistered=True):
        """schema/ecosystems/README.md 的第 1、2 步。list_in_unregistered 对应“把新的生态名加进未登记生态那一段的 enum”。"""
        # 第 1 步：新建生态 Schema
        eco_file = "ecosystems/%s.schema.json" % self.ECO
        self._write_json(self.spec / "schema" / eco_file, self.DEMO_SCHEMA)
        # 第 2 步：port.json、compat.json 的 ecosystem 属性改成 oneOf，并在 allOf 里各加一段
        for filename, kind_def, file_def in (("port.schema.json", "port", "port_file"), ("compat.schema.json", "compat", "compat_file")):
            doc = self._load_schema(filename)
            ecosystem = doc["$defs"]["common"]["properties"]["ecosystem"]
            del ecosystem["$ref"]
            ecosystem["oneOf"] = [{"$ref": "ecosystems/python.schema.json#/$defs/" + kind_def}, {"$ref": eco_file + "#/$defs/" + kind_def}]
            doc["allOf"].append(self._branch(("ecosystem", "name"), file_def))
            self._write_json(self.spec / "schema" / filename, doc)
        # 第 2 步（续）：构建记录、验证记录、运行时登记文件的 allOf 里各加一段
        for filename, def_name in (("build-record.schema.json", "build_record_file"), ("verify-record.schema.json", "verify_record_file")):
            doc = self._load_schema(filename)
            doc["allOf"].append(self._branch(("identity", "ecosystem"), def_name))
            self._write_json(self.spec / "schema" / filename, doc)
        doc = self._load_schema("runtimes.schema.json")
        doc["allOf"].append(
            {
                "description": "生态扩展部分的额外约束（%s）。" % self.ECO,
                "if": {"x-condition": "ecosystem 为 %s 时" % self.ECO, "properties": {"ecosystem": {"const": self.ECO}}, "required": ["ecosystem"]},
                "then": {"properties": {"runtimes": {"additionalProperties": {"$ref": eco_file + "#/$defs/runtime_entry"}}}},
            }
        )
        self._write_json(self.spec / "schema" / "runtimes.schema.json", doc)
        if list_in_unregistered:
            # 第 2 步（续）：运行时登记文件和构建记录里“生态名不在已登记的生态里”的那一段，enum 里加上新的生态名
            for filename in ("runtimes.schema.json", "build-record.schema.json"):
                doc = self._load_schema(filename)
                branch = [s for s in doc["allOf"] if "不在已登记的生态里" in str(s.get("if", {}).get("x-condition", ""))]
                self.assertEqual(len(branch), 1, filename)
                self._find_not(branch[0]["if"])["enum"].append(self.ECO)
                self._write_json(self.spec / "schema" / filename, doc)

    @staticmethod
    def _find_not(schema):
        if isinstance(schema, dict):
            if "not" in schema:
                return schema["not"]
            for value in schema.values():
                found = TestAddingEcosystem._find_not(value)
                if found is not None:
                    return found
        return None

    def demo_files(self):
        """demo 生态的一组文件：port.json、compat.json、构建记录、验证记录、运行时登记文件。"""
        def h(text):
            return hashlib.sha256(text.encode("utf-8")).hexdigest()

        out = self.root / "files"
        runtime_info = {
            "key": "demo-1.0",
            "name": "demo",
            "version": "1.0",
            "abi_tag": None,
            "abi_generation": 1,
            "kernel": None,
            "api_level": 26,
            "arch": "aarch64",
            "artifact_sha256": h("demo runtime"),
        }
        port = {
            "schema_version": 1,
            "kind": "port",
            "name": "demo-pkg",
            "version": "1.0.0",
            "source": {"type": "sdist", "url": "https://example.invalid/files/demo_pkg-1.0.0.tar.gz", "sha256": h("demo sdist")},
            "patches": [],
            "requirements": {"build": [], "host": [], "run": []},
            "test": {
                "commands": ["demo test"],
                "known_failures": [{"test": "slow-case", "reason": "演示适用条件", "upstream_issue": None, "when": 'runtime_name == "demo"'}],
            },
            "ecosystem": {"name": self.ECO, "demo_flag": "on"},
        }
        compat = {
            "schema_version": 1,
            "kind": "compat",
            "name": "demo-pkg",
            "version": "1.0.0",
            "provides": ["demo_pkg"],
            "source": {"artifacts": [{"filename": "demo_pkg-1.0.0.tar.gz", "sha256": h("demo artifact")}]},
            "test": {"commands": ["demo test"]},
            "ecosystem": {"name": self.ECO},
        }
        valid = FIXTURES / "files" / "valid"
        build = json.loads((valid / "build-record.json").read_text(encoding="utf-8"))
        build["identity"] = {"ecosystem": self.ECO, "name": "demo-pkg", "version": "1.0.0", "runtime": "demo-1.0"}
        build["runtime"] = dict(runtime_info)
        build["artifact"] = {"url": "https://example.invalid/demo/demo_pkg-1.0.0.tar.gz", "sha256": h("demo artifact")}
        build["audit"] = {"ok": True}
        build["metadata_snapshot"].pop("ecosystem")
        build["metadata_snapshot"]["demo"] = {"note": "demo 生态的快照字段"}
        build["record_id"] = _record_id("build-record", build["identity"])
        verify = json.loads((valid / "verify-record.json").read_text(encoding="utf-8"))
        verify["identity"] = {"ecosystem": self.ECO, "name": "demo-pkg", "version": "1.0.0", "runtime": "demo-1.0"}
        verify["runtime"] = dict(runtime_info)
        verify["installed"][0]["filename"] = "demo_pkg-1.0.0.tar.gz"
        verify["installed"][0]["sha256"] = h("demo artifact")
        verify["record_id"] = _record_id("verify-record", verify["identity"])
        runtimes = {
            "schema_version": 1,
            "kind": "runtimes",
            "ecosystem": self.ECO,
            "default": ["demo-1.0"],
            "runtimes": {
                "demo-1.0": {
                    "name": "demo",
                    "version": "1.0",
                    "abi_generation": 1,
                    "api_level": 26,
                    "arch": "aarch64",
                    "artifact": {"url": "https://example.invalid/runtimes/demo-1.0.tar.zst", "sha256": h("demo runtime")},
                    "target_triple": "aarch64-unknown-linux-ohos",
                }
            },
        }
        paths = {}
        for kind, doc in (("port", port), ("compat", compat), ("build-record", build), ("verify-record", verify), ("runtimes", runtimes)):
            paths[kind] = out / ("%s.demo.json" % kind)
            self._write_json(paths[kind], doc)
        return paths

    def _issues(self, ctx, path, runtimes=None):
        """在进程内校验一个文件，返回它自己的问题列表（不包含登记文件的问题）。"""
        report = V.Report()
        V.validate_target(path, ctx, report, runtimes)
        return [i for fr in report.files if fr.path.endswith(path.name) for i in fr.issues]

    def test_unregistered_ecosystem_is_rejected(self):
        ctx = V.Context(spec_root=self.spec)
        self.assertEqual(ctx.ecosystems(), {"python"})
        paths = self.demo_files()
        for kind in ("port", "compat", "build-record", "verify-record", "runtimes"):
            with self.subTest(file=kind):
                issues = self._issues(ctx, paths[kind])
                self.assertTrue(any(i.severity == "error" for i in issues), [i.message for i in issues])
                if kind in ("build-record", "verify-record", "runtimes"):
                    pointer = "/ecosystem" if kind == "runtimes" else "/identity/ecosystem"
                    self.assertIn(("ecosystem/unknown", pointer), {(i.code, i.path) for i in issues}, [i.message for i in issues])

    def test_new_ecosystem_must_be_listed_in_the_unregistered_branch(self):
        # 只做第 1、2 步里“加一段 if/then”，忘了把新生态名加进“未登记的生态”那一段：新生态的扩展字段会被拒绝
        self.register(list_in_unregistered=False)
        ctx = V.Context(spec_root=self.spec)
        self.assertEqual(ctx.ecosystems(), {"demo", "python"})
        paths = self.demo_files()
        for kind, pointer in (("runtimes", "/runtimes/demo-1.0/target_triple"), ("build-record", "/metadata_snapshot/demo")):
            with self.subTest(file=kind):
                issues = self._issues(ctx, paths[kind])
                self.assertIn(("schema/unevaluatedProperties", pointer), {(i.code, i.path) for i in issues}, [i.message for i in issues])

    def test_files_of_a_registered_ecosystem_pass(self):
        self.register()
        ctx = V.Context(spec_root=self.spec)
        paths = self.demo_files()
        for kind in paths:
            with self.subTest(file=kind):
                runtimes = None if kind == "runtimes" else paths["runtimes"]
                issues = self._issues(ctx, paths[kind], runtimes)
                self.assertEqual([i.code for i in issues if i.severity == "error"], [], [i.message for i in issues])
                self.assertNotIn("matrix/no-registry", [i.code for i in issues])
                self.assertNotIn("when/never-true", [i.code for i in issues])  # when 里用了登记文件里 demo 运行时的名字
        # 已有的 Python 文件不受影响
        for name in ("port.json", "compat.json", "build-record.json", "verify-record.json", "runtimes.json"):
            with self.subTest(python=name):
                issues = self._issues(ctx, FIXTURES / "files" / "valid" / name)
                self.assertEqual([i.code for i in issues if i.severity == "error"], [], [i.message for i in issues])

    def test_registry_of_another_ecosystem_is_reported_accurately(self):
        self.register()
        ctx = V.Context(spec_root=self.spec)
        port = self.demo_files()["port"]
        python_registry = FIXTURES / "repo" / "ok" / "repo" / "builders" / "runtimes.json"
        codes = {i.code for i in self._issues(ctx, port, python_registry)}
        self.assertIn("matrix/ecosystem-mismatch", codes)
        self.assertNotIn("matrix/no-registry", codes)

    def test_hardcoded_paths_in_scripts_are_reported_for_every_ecosystem(self):
        # build/、tests/ 下脚本里写死的本机路径对所有生态都检查，port.json 和 compat.json 一样（docs/目录规范.md 的 script/hardcoded-path）
        self.register()
        ctx = V.Context(spec_root=self.spec)
        paths = self.demo_files()
        version_dir = self.root / "hardcoded" / "demo-pkg" / "1.0.0"
        script = version_dir / "build" / "run.sh"
        script.parent.mkdir(parents=True)
        script.write_text('#!/bin/sh\nSDK=/storage/Users/someone/work/sdk\necho "$SDK"\n', encoding="utf-8")
        for kind in ("port", "compat"):
            with self.subTest(file=kind):
                path = version_dir / (kind + ".json")
                path.write_text(paths[kind].read_text(encoding="utf-8"), encoding="utf-8")
                issues = self._issues(ctx, path)
                self.assertEqual([(i.code, i.location) for i in issues if i.code == "script/hardcoded-path"], [("script/hardcoded-path", "build/run.sh:2")], [i.message for i in issues])
                self.assertEqual([i.code for i in issues if i.severity == "error"], ["script/hardcoded-path"], [i.message for i in issues])

    def test_field_docs_follow_registered_ecosystems(self):
        self.register()
        gen = _load_module("ohos_ports_spec_gen_field_docs_demo", ROOT / "tools" / "gen-field-docs")
        gen.SCHEMA_DIR = self.spec / "schema"
        gen.SPEC_ROOT = self.spec
        gen.REG = V.SchemaRegistry(gen.SCHEMA_DIR)
        text = gen.render()
        self.assertEqual(gen.ecosystems(), ["demo", "python"])
        self.assertIn("已登记的生态：demo、python", text)
        self.assertIn("## `demo` 生态的额外约束：port.json\n", text)
        self.assertIn("## `python` 生态的额外约束：port.json\n", text)
        self.assertIn("（demo：`target_triple`；python：`linkage`、`bundled_libs`）", text)

    def test_identity_values_of_any_ecosystem_reject_newlines(self):
        # identity 四项“不含换行符”的约束都写在通用部分：没有 Python 那种写法限制的生态也一样受约束
        self.register()
        ctx = V.Context(spec_root=self.spec)
        pristine = {path.name: json.loads(path.read_text(encoding="utf-8")) for path in self.demo_files().values()}
        for kind in ("build-record", "verify-record"):
            for field, value in (("ecosystem", "de\nmo"), ("name", "demo\npkg"), ("version", "1.0\n0"), ("runtime", "demo-1\n.0")):
                with self.subTest(file=kind, field=field):
                    doc = json.loads(json.dumps(pristine["%s.demo.json" % kind]))
                    doc["identity"][field] = value
                    path = self.root / "newline" / ("%s-%s.json" % (kind, field))
                    self._write_json(path, doc)
                    # 只看 schema/not：ecosystem、runtime 的写法另有 pattern，换行符同时也不符合它
                    issues = [i for i in self._issues(ctx, path) if i.severity == "error" and i.code == "schema/not"]
                    self.assertEqual([(i.code, i.path, i.message) for i in issues], [("schema/not", "/identity/" + field, "不允许的取值：含有换行符")])


class TestEcosystemKeywords(unittest.TestCase):
    """分类器的层级分隔符和版本号后缀的比较次序按生态从生态 Schema 顶层的扩展关键字里取（x-classifier-separator、x-version-order），
    写法和没有定义时的处理见 schema/ecosystems/README.md 的“扩展关键字”。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        shutil.copytree(SCHEMA_DIR, self.root / "schema")
        shutil.copy2(ROOT / "taxonomy.json", self.root / "taxonomy.json")
        self.python_file = self.root / "schema" / "ecosystems" / "python.schema.json"

    def write_ecosystem(self, name, keywords):
        """在临时目录的 schema/ecosystems/ 下登记一个生态，顶层只写给出的扩展关键字。"""
        doc = {"$schema": "https://json-schema.org/draft/2020-12/schema", "title": name, "description": "测试用。", "$defs": {}}
        doc.update(keywords)
        path = self.root / "schema" / "ecosystems" / ("%s.schema.json" % name)
        path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def set_python_keywords(self, **keywords):
        """改临时目录里 Python 生态 Schema 顶层的扩展关键字。"""
        doc = json.loads(self.python_file.read_text(encoding="utf-8"))
        doc.update(keywords)
        self.python_file.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    @staticmethod
    def taxonomy(keywords, rules):
        """只有给定规则的词表。rules 里每项是 (ecosystem, 规则里分类器的写法)，规则都归到分类 lib。"""
        doc = {
            "taxonomy_version": 1,
            "categories": [
                {"id": "other", "name_zh": "其他", "description": "没有规则命中。", "topics": []},
                {"id": "lib", "name_zh": "库", "description": "库。", "topics": [{"id": "t", "name_zh": "主题"}]},
            ],
            "facets": {"role": {"values": [{"id": "library", "name_zh": "库"}]}},
            "rules": [
                {"id": "r%d" % i, "ecosystem": ecosystem, "priority": 100, "match": {"classifiers": [pattern]}, "result": {"category": "lib", "topics": ["t"]}}
                for i, (ecosystem, pattern) in enumerate(rules)
            ],
            "facet_rules": {
                "defaults": {},
                "rules": [
                    {"id": "f%d" % i, "ecosystem": ecosystem, "match": {"classifiers": [pattern]}, "result": {"role": ["library"]}}
                    for i, (ecosystem, pattern) in enumerate(rules)
                ],
            },
        }
        return V.Taxonomy(doc, "taxonomy.json", keywords)

    @staticmethod
    def hits(taxonomy, ecosystem, classifiers):
        return taxonomy.classify(ecosystem, classifiers, [], [])["rules"]

    def test_python_definitions_keep_the_former_behaviour(self):
        keywords = V.EcosystemKeywords()
        self.assertEqual(keywords.registered(), {"python"})
        self.assertEqual(keywords.classifier_separator("python"), " :: ")
        self.assertEqual(keywords.local_version_separator("python"), "+")
        order = keywords.version_order("python")
        ordered = ["1.0.dev1", "1.0a1", "1.0b1", "1.0rc1", "1.0", "1.0.post1"]
        for a, b in zip(ordered, ordered[1:]):
            self.assertLess(V.compare_versions(a, b, order), 0, "%s < %s" % (a, b))
        self.assertEqual(V.compare_versions("3.12", "3.12.0", order), 0)
        self.assertLess(V.compare_versions("3.12.15", "3.13", order), 0)
        self.assertGreater(V.compare_versions("1.0.0.post1", "1.0.0", order), 0)
        # 同一组里的写法次序相同，再按写法的文字比较：a1 < alpha1，c1 和 rc1 都在 b 和正式版之间；单独成一段的后缀并到前一段上
        for same in (("1.0.0.dev1", "1.0.0dev1"), ("1.0.0.post1", "1.0.0post1")):
            self.assertEqual(V.compare_versions(*same, order), 0, same)
        chain = ["1.0.0.dev1", "1.0.0a1", "1.0.0alpha1", "1.0.0b1", "1.0.0beta2", "1.0.0c1", "1.0.0pre1", "1.0.0preview1", "1.0.0rc1", "1.0.0", "1.0.0.post1"]
        for a, b in zip(chain, chain[1:]):
            self.assertLess(V.compare_versions(a, b, order), 0, "%s < %s" % (a, b))
        self.assertLess(V.compare_versions("1.0.0", "1.0.0zz", order), 0)
        self.assertLess(V.compare_versions("1.0.0zz", "1.0.0.post1", order), 0)
        # 直接调用（没有指明次序）时用的就是 Python 生态的次序
        self.assertEqual(V.version_key("1.0.0rc1"), V.version_key("1.0.0rc1", order))
        self.assertEqual(V.compare_versions("1.0.0rc1", "1.0.0"), -1)
        self.assertEqual([V.compare_versions(a, b) for a, b in zip(ordered, ordered[1:])], [-1] * (len(ordered) - 1))
        # when 表达式：例子里的结果不变
        variables = {"runtime_version": "version"}

        def holds(expr, version):
            return V.eval_when(V.parse_when(expr), {"runtime_version": version}, variables, order)

        self.assertTrue(holds('runtime_version < "3.13"', "3.12.15"))
        self.assertFalse(holds('runtime_version < "3.13"', "3.13.11"))
        self.assertTrue(holds('runtime_version < "3.13.0"', "3.13.0rc1"))
        self.assertFalse(holds('runtime_version >= "3.13.0"', "3.13.0rc1"))
        self.assertTrue(holds('runtime_version > "3.13.0"', "3.13.0.post1"))
        self.assertTrue(holds('runtime_version < "3.13.0"', "3.13.0.dev1"))

    def test_separator_is_taken_from_the_ecosystem_of_each_rule(self):
        self.write_ecosystem("demo", {"x-classifier-separator": "/"})
        keywords = V.EcosystemKeywords(self.root / "schema")
        taxonomy = self.taxonomy(keywords, [("demo", "Lib/Net"), ("python", "Topic :: Net")])
        # 同一个分类器、同一个写法，分隔符不同，命中结果不同
        self.assertTrue(V._classifier_matches("Lib/Net/HTTP", "Lib/Net", "/"))
        self.assertFalse(V._classifier_matches("Lib/Net/HTTP", "Lib/Net", " :: "))
        self.assertFalse(V._classifier_matches("Lib/Net/HTTP", "Lib/Net"))  # 没有分隔符：只按整条相等匹配
        self.assertTrue(V._classifier_matches("Lib/Net", "Lib/Net", " :: "))
        # 每条规则按自己的生态取分隔符
        self.assertEqual(self.hits(taxonomy, "demo", ["Lib/Net/HTTP"]), ["r0"])
        self.assertEqual(self.hits(taxonomy, "demo", ["Lib/Net :: HTTP"]), [])
        self.assertEqual(self.hits(taxonomy, "python", ["Topic :: Net :: HTTP"]), ["r1"])
        self.assertEqual(self.hits(taxonomy, "python", ["Topic/Net/HTTP"]), [])
        # classify(None, …) 用所有生态的规则，每条规则仍按自己的生态取分隔符
        self.assertEqual(self.hits(taxonomy, None, ["Lib/Net/HTTP"]), ["r0"])
        self.assertEqual(self.hits(taxonomy, None, ["Topic :: Net :: HTTP"]), ["r1"])
        self.assertEqual(self.hits(taxonomy, None, ["Lib/Net/HTTP", "Topic :: Net :: HTTP"]), ["r0", "r1"])
        # 维度规则相同
        self.assertEqual(taxonomy.derive_facets("demo", ["Lib/Net/HTTP"], [], [])["role"], ["library"])
        self.assertEqual(taxonomy.derive_facets("demo", ["Lib/Net :: HTTP"], [], [])["role"], [])
        self.assertEqual(taxonomy.derive_facets("python", ["Topic :: Net :: HTTP"], [], [])["role"], ["library"])
        # 把 demo 的分隔符换掉，同一条规则对同一个分类器的结果跟着变
        self.write_ecosystem("demo", {"x-classifier-separator": " :: "})
        taxonomy = self.taxonomy(V.EcosystemKeywords(self.root / "schema"), [("demo", "Lib/Net")])
        self.assertEqual(self.hits(taxonomy, "demo", ["Lib/Net/HTTP"]), [])
        self.assertEqual(self.hits(taxonomy, "demo", ["Lib/Net :: HTTP"]), ["r0"])
        # 仓库里的规则都是 Python 生态的，只用 " :: " 命中
        real = V.load_taxonomy(ROOT / "taxonomy.json")
        self.assertEqual(real.classify(None, ["Topic :: Software Development :: Testing :: Mocking"], [], [])["category"], "dev-test")
        self.assertEqual(real.classify(None, ["Topic/Software Development/Testing/Mocking"], [], [])["category"], "other")

    def test_version_order_is_taken_from_the_ecosystem(self):
        # 次序换成 rc 和 dev 都排在正式版之后（rc 在前，dev 在后）
        swapped = {"x-version-order": {"post": [["rc"], ["dev"]]}}
        self.write_ecosystem("demo", swapped)
        keywords = V.EcosystemKeywords(self.root / "schema")
        demo, python = keywords.version_order("demo"), keywords.version_order("python")
        # 同一对版本号，次序不同，结果不同
        for a, b in (("1.0rc1", "1.0"), ("1.0.dev1", "1.0"), ("1.0.dev1", "1.0rc1")):
            with self.subTest(a=a, b=b):
                self.assertLess(V.compare_versions(a, b, python), 0)
                self.assertGreater(V.compare_versions(a, b, demo), 0)
        self.assertEqual(V.compare_versions("1.0", "1.0.0", demo), 0)
        self.assertLess(V.compare_versions("3.12.15", "3.13", demo), 0)

        # 校验文件时按文件所属生态的次序求值：把临时副本里 Python 的次序换成上面的，同一个 when 表达式的结果就变了
        entry = json.loads((FIXTURES / "files" / "valid" / "runtimes.json").read_text(encoding="utf-8"))["runtimes"]["python-3.13"]
        cell = {"ecosystem": "python", "default": ["python-3.13"], "runtimes": {"python-3.13": dict(entry, version="3.13.0rc1")}}

        def codes(ctx):
            ctx.runtimes = V.RuntimesRegistry(cell, "runtimes.json")
            return [i.code for i in V._check_whens({"patches": [{"when": 'runtime_version >= "3.13.0"'}]}, "python", ctx, ["python-3.13"])]

        self.assertEqual(codes(V.Context()), ["when/never-true"])  # Python 的次序：rc1 在正式版之前
        self.set_python_keywords(**swapped)
        self.assertEqual(codes(V.Context(spec_root=self.root)), [])  # 换了次序：rc1 在正式版之后，条件成立

    def test_undefined_keywords_fall_back(self):
        # 登记了但没有写扩展关键字（demo），以及没有登记的生态（rust、None）：分隔符、次序、本地后缀的起始字符都没有定义
        self.write_ecosystem("demo", {})
        keywords = V.EcosystemKeywords(self.root / "schema")
        taxonomy = self.taxonomy(keywords, [("demo", "Lib/Net")])
        for ecosystem in ("demo", "rust", None):
            with self.subTest(ecosystem=ecosystem):
                separator, order = keywords.classifier_separator(ecosystem), keywords.version_order(ecosystem)
                self.assertEqual((separator, order.pre, order.post, order.release_rank), ("", [], [], 0))
                self.assertEqual(keywords.local_version_separator(ecosystem), "")  # 没有本地后缀，版本目录名不做这项检查
                # 分类器只按整条相等匹配
                self.assertTrue(V._classifier_matches("Lib/Net", "Lib/Net", separator))
                self.assertFalse(V._classifier_matches("Lib/Net/HTTP", "Lib/Net", separator))
                # 每段先比数字部分，再按后缀的文字和数字比较：带后缀的段排在没有后缀的段之后；单独成一段的后缀不并到前一段上
                self.assertLess(V.compare_versions("1.0", "1.0a1", order), 0)
                self.assertLess(V.compare_versions("1.0a1", "1.0a2", order), 0)
                self.assertLess(V.compare_versions("1.0a1", "1.0b1", order), 0)
                self.assertGreater(V.compare_versions("1.0rc1", "1.0", order), 0)
                self.assertGreater(V.compare_versions("1.0.dev1", "1.0", order), 0)
                self.assertLess(V.compare_versions("1.0", "1.0.post1", order), 0)
                self.assertEqual(V.compare_versions("3.12", "3.12.0", order), 0)
                self.assertLess(V.compare_versions("3.12.15", "3.13", order), 0)
        self.assertEqual(self.hits(taxonomy, "demo", ["Lib/Net"]), ["r0"])
        self.assertEqual(self.hits(taxonomy, "demo", ["Lib/Net/HTTP"]), [])
        # 校验文件时，没有定义次序的生态也按这个办法比较
        entry = json.loads((FIXTURES / "files" / "valid" / "runtimes.json").read_text(encoding="utf-8"))["runtimes"]["python-3.13"]
        ctx = V.Context()
        ctx.runtimes = V.RuntimesRegistry({"ecosystem": "python", "default": ["python-3.13"], "runtimes": {"python-3.13": dict(entry, version="1.0rc1")}}, "runtimes.json")
        doc = {"patches": [{"when": 'runtime_version >= "1.0"'}]}

        def codes(ecosystem):
            return [i.code for i in V._check_whens(doc, ecosystem, ctx, ["python-3.13"])]

        self.assertEqual(codes("python"), ["when/never-true"])  # Python 的次序：rc1 在正式版之前
        self.assertEqual(codes("demo"), [])  # 没有定义次序：按文字比较，rc1 排在正式版之后
        self.assertEqual(codes(None), [])

    def test_broken_keywords_are_spec_errors(self):
        cases = {
            "分隔符不是字符串": ({"x-classifier-separator": [" :: "]}, "x-classifier-separator"),
            "分隔符是空字符串": ({"x-classifier-separator": ""}, "x-classifier-separator"),
            "次序不是对象": ({"x-version-order": [["dev"]]}, "x-version-order"),
            "次序里有别的键": ({"x-version-order": {"pre": [["dev"]], "rc": [["rc"]]}}, "x-version-order"),
            "pre 不是数组的数组": ({"x-version-order": {"pre": ["dev"]}}, "x-version-order"),
            "组里有不是字符串的项": ({"x-version-order": {"pre": [["dev", 1]]}}, "x-version-order"),
            "组是空的": ({"x-version-order": {"pre": [[]]}}, "x-version-order"),
            "写法里有不是字母的字符": ({"x-version-order": {"post": [["post-1"]]}}, "x-version-order"),
            "本地后缀的起始字符不是字符串": ({"x-local-version-separator": ["+"]}, "x-local-version-separator"),
            "本地后缀的起始字符不止一个字符": ({"x-local-version-separator": "+-"}, "x-local-version-separator"),
        }
        for label, (keywords, bad) in cases.items():
            with self.subTest(case=label):
                self.write_ecosystem("demo", keywords)
                with self.assertRaises(V.SpecError) as caught:
                    V.EcosystemKeywords(self.root / "schema").definitions("demo")
                message = str(caught.exception)
                self.assertIn("schema/ecosystems/demo.schema.json", message)
                self.assertIn(bad, message)
                # 校验工具在开始校验之前读取所有已登记生态的定义：demo 的关键字写错，整个工具都无法继续
                with self.assertRaises(V.SpecError):
                    V.Context(spec_root=self.root)
        self.write_ecosystem("demo", {"x-classifier-separator": " :: ", "x-version-order": {"pre": [["dev"]]}, "x-local-version-separator": "-"})
        definitions = V.EcosystemKeywords(self.root / "schema").definitions("demo")
        self.assertEqual((definitions[0], definitions[1].pre, definitions[2]), (" :: ", [("dev",)], "-"))
        V.Context(spec_root=self.root)  # 写对了就能继续

    def test_tools_exit_with_2_when_a_keyword_is_broken(self):
        self.set_python_keywords(**{"x-classifier-separator": 5})
        tools = self.root / "tools"
        tools.mkdir()
        for name in ("validate", "classify"):
            shutil.copy2(ROOT / "tools" / name, tools / name)
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        proc = subprocess.run([sys.executable, str(tools / "validate"), str(FIXTURES / "files" / "valid" / "port.json"), "--json"], capture_output=True, text=True, env=env)
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("错误：", proc.stderr)
        self.assertIn("x-classifier-separator", proc.stderr)
        body = json.loads(proc.stdout)
        self.assertEqual((body["ok"], body["error"]["kind"]), (False, "spec"))
        self.assertIn("schema/ecosystems/python.schema.json", body["error"]["message"])
        proc = subprocess.run([sys.executable, str(tools / "classify"), "--ecosystem", "python", str(EXAMPLE / "package.json"), "--json"], capture_output=True, text=True, env=env)
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("错误：生态 Schema 有问题：", proc.stderr)
        body = json.loads(proc.stdout)
        self.assertEqual((body["ok"], body["error"]["kind"]), (False, "spec"))
        self.assertIn("x-classifier-separator", body["error"]["message"])
        # 另一个生态的关键字写错：校验工具读取所有已登记生态的定义，无法继续；分类工具只读取 --ecosystem 指定的生态，照常工作
        self.set_python_keywords(**{"x-classifier-separator": " :: "})
        self.write_ecosystem("demo", {"x-classifier-separator": ""})
        package = json.loads((EXAMPLE / "package.json").read_text(encoding="utf-8"))
        package["upstream"]["classifiers"] = ["Topic :: Software Development :: Testing :: Mocking"]
        path = self.root / "package.json"
        path.write_text(json.dumps(package, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        proc = subprocess.run([sys.executable, str(tools / "validate"), str(path), "--json"], capture_output=True, text=True, env=env)
        self.assertEqual((proc.returncode, json.loads(proc.stdout)["error"]["kind"]), (2, "spec"), proc.stdout + proc.stderr)
        proc = subprocess.run([sys.executable, str(tools / "classify"), "--ecosystem", "python", str(path), "--json"], capture_output=True, text=True, env=env)
        self.assertEqual((proc.returncode, json.loads(proc.stdout)["packages"][0]["category"]), (0, "dev-test"), proc.stdout + proc.stderr)
        # 词表有问题时分类工具的说明不变
        broken = self.root / "taxonomy.json"
        broken.write_text("{", encoding="utf-8")
        proc = subprocess.run([sys.executable, str(tools / "classify"), "--taxonomy", str(broken), "--ecosystem", "python", str(EXAMPLE / "package.json")], capture_output=True, text=True, env=env)
        self.assertEqual((proc.returncode, "分类词表有问题" in proc.stderr), (2, True), proc.stdout + proc.stderr)


class TestLocalVersionSuffix(unittest.TestCase):
    """版本目录名里是上游版本号，不带本地后缀（docs/目录规范.md 的“版本目录”）：目录名含有生态定义的本地后缀起始字符
    （生态 Schema 的 x-local-version-separator，Python 是 +）时报告 version/local-suffix。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = self.root / "repo"
        shutil.copytree(FIXTURES / "repo" / "ok" / "repo", self.repo)
        self.package = self.repo / "packages" / "m" / "moonkite-fib"

    def set_version(self, directory, filename, version):
        path = self.package / directory / filename
        doc = json.loads(path.read_text(encoding="utf-8"))
        doc["version"] = version
        path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    @staticmethod
    def codes(result):
        return sorted({i["code"] for i in all_errors(result)})

    def test_directory_name_with_local_suffix_is_rejected_in_every_directory_mode(self):
        (self.package / "1.2.0").rename(self.package / "1.2.0+ohos1")
        self.set_version("1.2.0+ohos1", "port.json", "1.2.0+ohos1")  # 文件里的版本与目录名一致：只有目录名本身有问题
        for args in (["--repo", self.repo], [self.package], [self.package / "1.2.0+ohos1"]):
            with self.subTest(args=args):
                code, result = run(args)
                self.assertEqual((code, self.codes(result)), (1, ["version/local-suffix"]), json.dumps(result, ensure_ascii=False, indent=1))
                found = [(f["path"], i["path"], i["message"]) for f in result["files"] for i in f["issues"] if i["code"] == "version/local-suffix"]
                self.assertEqual(len(found), 1, found)
                self.assertTrue(found[0][0].replace(os.sep, "/").endswith("packages/m/moonkite-fib/1.2.0+ohos1/port.json"), found[0][0])
                self.assertEqual(found[0][1], "/version")
                # 说明里指明目录名和违反的规定
                for text in ("1.2.0+ohos1", "+", "本地后缀", "《目录规范》", "上游版本号"):
                    self.assertIn(text, found[0][2])
        self.assertTrue((self.package / "1.1.0" / "compat.json").is_file())  # 其余的版本目录照常校验
        # 只校验单个文件时不检查目录名，与 version/mismatch 相同
        code, result = run([self.package / "1.2.0+ohos1" / "port.json"])
        self.assertEqual((code, self.codes(result)), (0, []), json.dumps(result, ensure_ascii=False, indent=1))

    def test_file_version_and_directory_name(self):
        # 目录名带本地后缀、文件里的版本不带：两条都报
        (self.package / "1.2.0").rename(self.package / "1.2.0+ohos1")
        code, result = run([self.package / "1.2.0+ohos1"])
        self.assertEqual(self.codes(result), ["version/local-suffix", "version/mismatch"])
        # 只针对版本目录名：文件里的 version 带本地后缀而目录名不带时，只有 version/mismatch
        self.set_version("1.1.0", "compat.json", "1.1.0+ohos1")
        code, result = run([self.package / "1.1.0"])
        self.assertEqual([i["code"] for i in issues_by_file(result, "1.1.0/compat.json")], ["version/mismatch"])

    def test_ecosystem_without_the_keyword_is_not_checked(self):
        # 生态 Schema 里没有写 x-local-version-separator 时没有本地后缀，不检查
        schema = self.root / "spec" / "schema"
        shutil.copytree(SCHEMA_DIR, schema)
        path = schema / "ecosystems" / "python.schema.json"
        doc = json.loads(path.read_text(encoding="utf-8"))
        del doc["x-local-version-separator"]
        path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        shutil.copy2(ROOT / "taxonomy.json", self.root / "spec" / "taxonomy.json")
        port = {"name": "moonkite-fib", "version": "1.2.0+ohos1", "ecosystem": {"name": "python"}}
        where = V.Where(package="moonkite-fib", version_dir="1.2.0+ohos1")
        without = V.Context(spec_root=self.root / "spec")
        self.assertEqual(without.ecosystem_keywords.local_version_separator("python"), "")
        self.assertEqual([i.code for i in V._check_identity(port, where, without)], [])
        self.assertEqual([i.code for i in V._check_identity(port, where, V.Context())], ["version/local-suffix"])
        self.assertEqual([i.code for i in V._check_identity(dict(port, ecosystem={"name": "demo"}), where, V.Context())], [])  # 没有登记的生态
        # 不带本地后缀的目录名不受影响：纪元的写法照旧只是 version/mismatch 的问题
        self.assertEqual([i.code for i in V._check_identity(dict(port, version="1!2.0.0"), V.Where(version_dir="1_2.0.0"), V.Context())], [])


class TestExampleAndTemplates(unittest.TestCase):
    def test_example_package(self):
        code, result = run([EXAMPLE])
        self.assertEqual(code, 0, json.dumps(result, ensure_ascii=False, indent=1))
        self.assertEqual(result["error_count"], 0)
        self.assertEqual({w["code"] for w in all_warnings(result)}, {"matrix/no-registry"})

    def test_example_package_with_registry_is_clean(self):
        code, result = run([EXAMPLE, "--runtimes", FIXTURES / "repo" / "ok" / "repo" / "builders" / "runtimes.json"])
        self.assertEqual((code, result["error_count"], result["warning_count"]), (0, 0, 0), json.dumps(result, ensure_ascii=False, indent=1))

    def test_raw_templates_have_placeholders(self):
        for name in ("package.json", "port.json", "compat.json"):
            with self.subTest(name=name):
                _, result = run([ROOT / "templates" / name])
                self.assertIn("template/placeholder", {i["code"] for i in all_errors(result)})

    def test_templates_pass_after_substitution(self):
        values = {
            "__NAME__": "samplepkg",
            "__CATEGORY__": "other",
            "__NOTES__": "示例：说明为什么人工分类。",
            "__REGISTRY_URL__": "https://example.invalid/pypi/samplepkg/",
            "__SOURCE_REPO__": "https://example.invalid/git/samplepkg.git",
            "__SUMMARY__": "示例包。",
            "__LICENSE__": "MIT",
            "__TIMESTAMP__": "2026-12-26T00:00:00Z",
            "__VERSION__": "1.0.0",
            "__SDIST_URL__": "https://example.invalid/files/samplepkg-1.0.0.tar.gz",
            "__SHA256__": hashlib.sha256(b"sample").hexdigest(),
            "__MODULE__": "samplepkg",
            "__WHEEL_FILENAME__": "samplepkg-1.0.0-py3-none-any.whl",
        }
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("package.json", "port.json", "compat.json"):
                with self.subTest(name=name):
                    text = (ROOT / "templates" / name).read_text(encoding="utf-8")
                    for key, value in values.items():
                        text = text.replace(key, value)
                    self.assertIsNone(re.search(V.PLACEHOLDER_RE, text))
                    target = Path(tmp) / name
                    target.write_text(text, encoding="utf-8")
                    code, result = run([target])
                    self.assertEqual((code, result["error_count"], result["warning_count"]), (0, 0, 0), json.dumps(result, ensure_ascii=False, indent=1))


class TestCommandLine(unittest.TestCase):
    def test_exit_codes_and_json_output(self):
        proc = subprocess.run([sys.executable, str(ROOT / "tools" / "validate"), "--json", str(EXAMPLE / "package.json")], capture_output=True, text=True, cwd=str(ROOT))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        body = json.loads(proc.stdout)
        self.assertEqual(sorted(body), sorted(["error_count", "files", "items_checked", "ok", "runtimes_file", "tool_version", "warning_count"]))
        self.assertTrue(body["ok"])
        self.assertNotIn("error", body)  # 正常完成的输出里没有 error，它只出现在退出码 2 的时候
        proc = subprocess.run([sys.executable, str(ROOT / "tools" / "validate"), str(ROOT / "templates" / "port.json")], capture_output=True, text=True, cwd=str(ROOT))
        self.assertEqual(proc.returncode, 1)
        self.assertIn("错误", proc.stdout)

    def test_strict_treats_warnings_as_failures(self):
        code, result = run([EXAMPLE])
        self.assertEqual((code, result["ok"]), (0, True))  # 有警告但没有错误：退出码 0，ok 是 true
        code, result = run([EXAMPLE, "--strict"])
        self.assertEqual((code, result["ok"]), (1, False))  # --json 的 ok 与退出码同口径
        code, result = run([FIXTURES / "repo" / "ok" / "repo"])
        self.assertEqual((code, result["ok"]), (0, True))

    def test_lenient_ignores_unknown_fields(self):
        doc = json.loads((FIXTURES / "files" / "valid" / "port.json").read_text(encoding="utf-8"))
        doc["revision_note"] = "x"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "port.json"
            path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            _, strict = run([path])
            self.assertIn("schema/additionalProperties", {i["code"] for i in all_errors(strict)})
            code, lenient = run([path, "--lenient"])
            self.assertEqual((code, lenient["error_count"]), (0, 0), json.dumps(lenient, ensure_ascii=False, indent=1))

    def test_lenient_only_covers_added_fields(self):
        # --lenient 只让旧标签的校验工具忽略它不认识的新增字段；字段改名或删除使 schema_version 加 1 之后，要用新标签的
        # 校验工具。README“版本”一节按这个行为承诺，这里把它固定下来
        added = json.loads((FIXTURES / "files" / "valid" / "port.json").read_text(encoding="utf-8"))
        added["revision_note"] = "x"
        renamed = json.loads(json.dumps(added))
        renamed["depends_on"] = renamed.pop("requirements")
        cases = [
            ("只新增字段", added, 0, []),
            ("新增字段，schema_version 是 2", dict(added, schema_version=2), 1, [("schema/const", "/schema_version")]),
            ("必填字段改名，schema_version 是 2", dict(renamed, schema_version=2), 1, [("schema/const", "/schema_version"), ("schema/required", "")]),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "port.json"
            for label, doc, exit_code, errors in cases:
                with self.subTest(case=label):
                    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                    code, result = run([path, "--lenient"])
                    self.assertEqual(code, exit_code, json.dumps(result, ensure_ascii=False, indent=1))
                    self.assertEqual(sorted({(i["code"], i["path"]) for i in all_errors(result)}), sorted(errors), json.dumps(result, ensure_ascii=False, indent=1))

    def test_forbid_path_option(self):
        repo = FIXTURES / "repo" / "ok" / "repo"
        code, _ = run([repo])
        self.assertEqual(code, 0)
        code, result = run([repo, "--forbid-path", "TEST_DIR"])
        self.assertEqual(code, 1)
        hits = [i for i in all_errors(result) if i["code"] == "script/hardcoded-path"]
        self.assertEqual(len(hits), 1)
        self.assertTrue(hits[0]["location"].startswith("tests/run_tests.sh:"))

    def test_missing_kind_and_usage_errors(self):
        doc = json.loads((FIXTURES / "files" / "valid" / "build-record.json").read_text(encoding="utf-8"))
        del doc["kind"]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "record.txt"
            path.write_text(json.dumps(doc), encoding="utf-8")
            code, result = run([path])
            self.assertEqual(code, 1)
            self.assertIn("kind/unknown", {i["code"] for i in all_errors(result)})
            message = [i["message"] for i in all_errors(result) if i["code"] == "kind/unknown"][0]
            self.assertNotIn("--kind", message)  # 工具没有这个选项，提示里不能让用户去用它
        # 用法错误：退出码 2，用法和原因写在标准错误，标准输出是空的
        for arguments in (["--repo", ".", "x"], ["--strict", "--lenient", str(ROOT)], ["--bogus"], ["--repo"]):
            with self.subTest(args=arguments):
                code, out, err = usage_error(arguments)
                self.assertEqual((code, out), (2, ""))
                self.assertIn("usage:", err)
                self.assertIn("error:", err)
        code, _ = run([ROOT / "no-such-file.json"])
        self.assertEqual(code, 1)

    def test_kind_codes(self):
        """“文件种类不对”只有两种代码：kind/mismatch（与文件名或用途不符）和 kind/unknown（缺失或不认识）。"""
        port = json.loads((FIXTURES / "files" / "valid" / "port.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as tmp:
            # 名为 package.json 的文件，kind 却是 port
            (Path(tmp) / "package.json").write_text(json.dumps(port), encoding="utf-8")
            code, result = run([tmp])
            self.assertEqual({i["code"] for i in all_errors(result)}, {"kind/mismatch"})
            # 被指定为运行时登记文件的文件，kind 不是 runtimes
            code, result = run([Path(tmp) / "package.json", "--runtimes", Path(tmp) / "package.json"])
            self.assertIn("kind/mismatch", {i["code"] for i in all_errors(result)}, json.dumps(result, ensure_ascii=False))
            self.assertTrue(any(i["message"].startswith("用作运行时登记文件的文件") for i in all_errors(result)), json.dumps(result, ensure_ascii=False))

    def test_tool_error_exits_2(self):
        """工具自身出错时退出码是 2，并说明这不是被校验文件的问题；不加 --json 时标准输出是空的。"""
        original = V.validate_target

        def broken(*args, **kwargs):
            raise PermissionError("Permission denied: 'packages/x/y/1.0'")

        V.validate_target = broken
        try:
            code, out, err = main_output([ROOT])
        finally:
            V.validate_target = original
        self.assertEqual((code, out), (2, ""))
        self.assertIn("校验工具自身出错", err)
        self.assertIn("PermissionError", err)
        self.assertIn("不是文件有问题", err)

    def test_json_output_when_the_tool_cannot_finish(self):
        """退出码 2 的三种情况，加了 --json 时标准输出都是一个对象：tool_version、ok（false）和 error（kind、message）。
        没有检查结果，所以没有 files 等字段；说明错误的文字同时写在标准错误里。"""
        with tempfile.TemporaryDirectory() as tmp:
            broken_taxonomy = Path(tmp) / "taxonomy.json"
            broken_taxonomy.write_text("{", encoding="utf-8")
            original = V.validate_target

            def crash(*args, **kwargs):
                raise PermissionError("Permission denied: 'packages/x/y/1.0'")

            V.validate_target = crash
            try:
                cases = [
                    (["--json", "--bogus"], "usage", "--bogus"),
                    (["--repo", ".", "--json", "x"], "usage", "不能同时给出"),
                    (["--bogus", "--json"], "usage", "--bogus"),  # --json 写在出错的参数后面也一样
                    (["--json", str(ROOT)], "tool", "PermissionError"),
                    (["--json", str(ROOT), "--taxonomy", broken_taxonomy], "spec", "分类词表"),
                ]
                for arguments, kind, text in cases:
                    with self.subTest(args=arguments):
                        code, out, err = main_output(arguments)
                        self.assertEqual(code, 2)
                        body = json.loads(out)
                        self.assertEqual(sorted(body), ["error", "ok", "tool_version"])
                        self.assertEqual((body["tool_version"], body["ok"]), (V.__version__, False))
                        self.assertEqual(sorted(body["error"]), ["kind", "message"])
                        self.assertEqual(body["error"]["kind"], kind)
                        self.assertIn(text, body["error"]["message"])
                        self.assertTrue(err, "标准错误里应有说明错误的文字")
            finally:
                V.validate_target = original

    def test_json_option_is_recognized_the_way_argparse_recognizes_it(self):
        """--json 写成 argparse 认得的写法时，用法错误的标准输出也是 JSON 对象：缩写（例如 --js）和 --json=1。"""
        cases = [
            (["--js", "--bogus"], "--bogus"),
            (["--bogus", "--jso"], "--bogus"),
            (["--repo", ".", "--j", "x"], "不能同时给出"),
            (["--json=1", str(ROOT)], "--json"),  # --json 不带值，argparse 不接受给它赋值，按用法错误报告
            (["--r", "--json"], "--repo"),  # --r 有歧义，argparse 先报它；后面的 --json 照样算
        ]
        for arguments, text in cases:
            with self.subTest(args=arguments):
                code, out, err = main_output(arguments)
                self.assertEqual(code, 2)
                body = json.loads(out)
                self.assertEqual(sorted(body), ["error", "ok", "tool_version"])
                self.assertEqual((body["ok"], body["error"]["kind"]), (False, "usage"))
                self.assertIn(text, body["error"]["message"])
                self.assertTrue(err, "标准错误里应有说明错误的文字")
        # 正常运行时缩写本来就输出 JSON
        code, out, err = main_output(["--js", str(EXAMPLE / "package.json")])
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(out)["ok"], True)
        # “--”之后都是路径，不算要求输出 JSON
        code, out, err = main_output(["--repo", ".", "--", "--json"])
        self.assertEqual((code, out), (2, ""))
        # 在真实的进程里也一样
        tool = str(ROOT / "tools" / "validate")
        for arguments in (["--js", "--bogus"], ["--json=1"]):
            with self.subTest(process_args=arguments):
                proc = subprocess.run([sys.executable, tool] + arguments, capture_output=True, text=True)
                self.assertEqual(proc.returncode, 2)
                self.assertEqual(json.loads(proc.stdout)["error"]["kind"], "usage")
                self.assertIn("error:", proc.stderr)

    def test_which_spellings_count_as_the_json_option(self):
        """命令行里有没有 --json，按 argparse 识别选项的规则判断（tools/validate 的 _requests_json）。"""
        parser = V.build_parser()
        for arguments in (["--json"], ["--j"], ["--js"], ["--jso"], ["--json=1"], ["--repo", ".", "--jso=1"], ["x", "--json", "--bogus"], ["--r", "--json"]):
            with self.subTest(args=arguments):
                self.assertTrue(V._requests_json(parser, arguments))
        for arguments in ([], ["--"], ["--repo", "."], ["--bogus"], ["--r"], ["--", "--json"], ["--repo=--json"], ["--jsonx"], ["-json"], ["runtimes", "--json.json"]):
            with self.subTest(args=arguments):
                self.assertFalse(V._requests_json(parser, arguments))

        # 没有 _parse_optional 这个方法时，退回只认完整的 --json
        class WithoutParseOptional:
            def __getattr__(self, name):
                raise AttributeError(name)

        self.assertFalse(V._requests_json(WithoutParseOptional(), ["--js"]))
        self.assertTrue(V._requests_json(WithoutParseOptional(), ["--js", "--json"]))

    def test_exit_code_2_is_what_the_process_returns(self):
        """在真实的进程里，用法错误时进程的退出码是 2，--json 的输出能解析；--help 和 --version 仍然以 0 退出。"""
        tool = str(ROOT / "tools" / "validate")
        proc = subprocess.run([sys.executable, tool, "--json", "--bogus"], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(json.loads(proc.stdout)["error"]["kind"], "usage")
        self.assertIn("error:", proc.stderr)
        proc = subprocess.run([sys.executable, tool, "--bogus"], capture_output=True, text=True)
        self.assertEqual((proc.returncode, proc.stdout), (2, ""))
        for flag in ("--help", "--version"):
            with self.subTest(flag=flag):
                proc = subprocess.run([sys.executable, tool, flag], capture_output=True, text=True)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertIn("validate", proc.stdout)

    def test_output_survives_non_utf8_terminal(self):
        """输出环境编码不了中文时，用替换字符代替，报告照常输出。"""
        raw = io.BytesIO()
        stream = io.TextIOWrapper(raw, encoding="latin-1", errors="strict")
        with contextlib.redirect_stdout(stream):
            code = V.main([str(EXAMPLE)])
            stream.flush()
        text = raw.getvalue().decode("latin-1")
        self.assertEqual(code, 0)
        self.assertIn("package.json", text)
        self.assertNotIn("\ufffd", text)  # 已经被替换成 latin-1 能表示的字符

    def test_single_file_finds_runtimes_file_of_its_repo(self):
        port = FIXTURES / "repo" / "ok" / "repo" / "packages" / "m" / "moonkite-fib" / "1.2.0" / "port.json"
        code, result = run([port])
        self.assertTrue(result["runtimes_file"].endswith("builders/runtimes.json"), result["runtimes_file"])
        self.assertNotIn("matrix/no-registry", {i["code"] for i in all_warnings(result)})
        with tempfile.TemporaryDirectory() as tmp:
            outside = Path(tmp) / "port.json"  # 不在任何仓库里的单个文件：找不到登记文件
            outside.write_text(port.read_text(encoding="utf-8"), encoding="utf-8")
            code, result = run([outside])
            self.assertEqual(result["runtimes_file"], "")
            self.assertIn("matrix/no-registry", {i["code"] for i in all_warnings(result)})
        registry = FIXTURES / "repo" / "ok" / "repo" / "builders" / "runtimes.json"
        code, result = run([registry])  # 登记文件本身按单个文件校验时只报告一次
        self.assertEqual((code, result["items_checked"]), (0, 1))

    def test_matrix_note_required_whenever_a_default_runtime_is_missing(self):
        runtimes = json.loads((FIXTURES / "files" / "valid" / "runtimes.json").read_text(encoding="utf-8"))
        # 在登记文件里、但不在默认矩阵里的运行时
        runtimes["runtimes"]["python-3.11"] = dict(runtimes["runtimes"]["python-3.12"], version="3.11.9", abi_tag="cp311")
        port = json.loads((FIXTURES / "files" / "valid" / "port.json").read_text(encoding="utf-8"))
        compat = json.loads((FIXTURES / "files" / "valid" / "compat.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as tmp:
            registry = Path(tmp) / "runtimes.json"
            registry.write_text(json.dumps(runtimes, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            for kind, doc in (("port", port), ("compat", compat)):
                with self.subTest(file=kind):
                    # 矩阵带上了默认矩阵之外的运行时，同时缺少默认矩阵里的运行时：仍然要用 matrix_note 写明原因
                    narrower = dict(doc, matrix={"runtimes": ["python-3.12", "python-3.11"]})
                    path = Path(tmp) / ("%s.json" % kind)
                    path.write_text(json.dumps(narrower, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                    _, result = run([path, "--runtimes", registry])
                    self.assertIn("matrix/note-required", {i["code"] for i in all_errors(result)})
                    self.assertIn("matrix/outside-default", {i["code"] for i in all_warnings(result)})
                    narrower["matrix_note"] = "只有 3.12 和 3.11 上需要。"
                    path.write_text(json.dumps(narrower, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                    _, result = run([path, "--runtimes", registry])
                    self.assertEqual(result["error_count"], 0, json.dumps(result, ensure_ascii=False, indent=1))

    def test_unknown_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, result = run([tmp])
            self.assertEqual(code, 1)
            self.assertIn("target/unknown", {i["code"] for i in all_errors(result)})

    def test_version_matches_changelog(self):
        changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertIn("## [%s]" % V.__version__, changelog)

    def test_changelog_counts_match(self):
        # CHANGELOG 当前版本的条目里写了测试数和样例数时，写的数量与实际一致。数量是可选的：修正版本的条目不列数量，
        # 没有写时不约束。版本发布之后新增的测试和样例记在 Unreleased 一节里，已发布条目里的数字不再修改，所以 Unreleased 里
        # 有改动时不检查。判断不看 git 标签：持续集成是浅克隆，取不到标签。
        changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        if not unreleased_is_empty(changelog):
            return
        entry = changelog.split("## [%s]" % V.__version__, 1)[1].split("\n## [", 1)[0]
        counts = re.search(
            r"(\d+) 个测试；(\d+) 个合法的单个文件、(\d+) 个不合法的单个文件样例、(\d+) 个小仓库样例", entry
        )
        if counts is None:  # 条目里没有写数量
            return
        actual = (
            unittest.TestLoader().loadTestsFromModule(sys.modules[__name__]).countTestCases(),
            len(list((FIXTURES / "files" / "valid").glob("*.json"))),
            sum(1 for p in (FIXTURES / "files" / "invalid").iterdir() if p.is_dir()),
            sum(1 for p in (FIXTURES / "repo").iterdir() if p.is_dir()),
        )
        self.assertEqual(
            tuple(int(c) for c in counts.groups()),
            actual,
            "CHANGELOG 的 %s 条目里写的数量与实际不一致。版本发布之后新增或删除了测试、样例时，"
            "要在 Unreleased 一节记下改动" % V.__version__,
        )


class TestDocumentedCodes(unittest.TestCase):
    """校验工具能报告的每一个问题代码，都在 README、目录规范或流程规则里有说明。"""

    @staticmethod
    def _codes_in_tool():
        tree = ast.parse((ROOT / "tools" / "validate").read_text(encoding="utf-8"))
        codes = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("error", "warning"):
                if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                    codes.add(node.args[0].value)
        return codes

    def test_every_code_is_documented(self):
        documented = set()
        for name in ("README.md", "docs/目录规范.md", "docs/流程规则.md"):
            documented |= set(re.findall(r"`([a-z]+/[a-z-]+)`", (ROOT / name).read_text(encoding="utf-8")))
        missing = sorted(self._codes_in_tool() - documented)
        self.assertEqual(missing, [], "这些问题代码没有出现在 README、docs/目录规范.md、docs/流程规则.md 里")
        self.assertGreaterEqual(len(self._codes_in_tool()), 55)


class TestGeneratedFieldDocs(unittest.TestCase):
    """docs/字段说明.md 由 Schema 生成，必须与 Schema 保持一致。"""

    def test_field_docs_are_up_to_date(self):
        gen = _load_module("ohos_ports_spec_gen_field_docs", ROOT / "tools" / "gen-field-docs")
        target = ROOT / "docs" / "字段说明.md"
        self.assertTrue(target.is_file(), "缺少 docs/字段说明.md")
        self.assertEqual(target.read_text(encoding="utf-8"), gen.render(), "docs/字段说明.md 已经过期，运行 python3 tools/gen-field-docs --output docs/字段说明.md 重新生成")
        self.assertEqual(gen.main(["--check", str(target)]), 0)

    def test_field_docs_cover_every_top_level_field(self):
        gen = _load_module("ohos_ports_spec_gen_field_docs", ROOT / "tools" / "gen-field-docs")
        for schema_file in V.KIND_SCHEMA.values():
            doc = json.loads((SCHEMA_DIR / schema_file).read_text(encoding="utf-8"))
            root = doc["$defs"].get("common", doc)
            _, rows = gen.document_rows(schema_file)
            documented = {row[0] for row in rows}
            for name in root.get("properties", {}):
                self.assertTrue(name in documented or any(p.startswith(name + ".") or p.startswith(name + "[]") for p in documented), "%s 的字段 %s 没有出现在字段说明里" % (schema_file, name))
            self.assertTrue(all(row[3] for row in rows if not row[0].endswith("[]")), "有字段的说明是空的：%s" % [row[0] for row in rows if not row[3]])


class TestGeneratedFiles(unittest.TestCase):
    """taxonomy.json 和 tools/fixtures/files/、repo/ 由 tools/gen-taxonomy 和 tools/gen-fixtures 生成，
    必须与生成结果逐字节一致（连同可执行位）。"""

    @staticmethod
    def _tool(name):
        return _load_module("ohos_ports_spec_" + name.replace("-", "_"), ROOT / "tools" / name)

    def test_taxonomy_is_up_to_date(self):
        gen = self._tool("gen-taxonomy")
        self.assertEqual(
            (ROOT / "taxonomy.json").read_bytes(),
            gen.render().encode("utf-8"),
            "taxonomy.json 与 tools/gen-taxonomy 的生成结果不一致，运行 python3 tools/gen-taxonomy 重新生成",
        )
        self.assertEqual(gen.main(["--check"]), 0)

    def test_taxonomy_check_notices_a_difference(self):
        gen = self._tool("gen-taxonomy")
        original = (ROOT / "taxonomy.json").read_bytes()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "taxonomy.json"
            path.write_bytes(original + b"\n")  # 只多一个换行符也算不同
            self.assertFalse(gen.check(path))
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(gen.main(["--check", "--output", str(path)]), 1)
            path.write_bytes(original)
            self.assertTrue(gen.check(path))

    def test_fixtures_are_up_to_date(self):
        gen = self._tool("gen-fixtures")
        self.assertEqual(
            gen.differences(FIXTURES, EXAMPLE),
            [],
            "tools/fixtures 下的样例与 tools/gen-fixtures 的生成结果不一致，运行 python3 tools/gen-fixtures 重新生成",
        )
        self.assertEqual(gen.main(["--check"]), 0)

    def test_fixture_check_names_every_differing_file(self):
        # 多出的、缺少的、内容不同的、可执行位不同的文件都要指出来，路径相对 tools/fixtures/
        gen = self._tool("gen-fixtures")
        with tempfile.TemporaryDirectory() as tmp:
            copied = Path(tmp) / "fixtures"
            shutil.copytree(FIXTURES, copied)
            (copied / "files" / "valid" / "extra.json").write_text("{}\n", encoding="utf-8")
            (copied / "repo" / "ok" / "expect.json").write_text("{}\n", encoding="utf-8")
            (copied / "repo" / "ok" / "repo" / "builders" / "runtimes.json").unlink()
            script = copied / "repo" / "ok" / "repo" / "packages" / "m" / "moonkite-fib" / "1.2.0" / "tests" / "run_tests.sh"
            self.assertTrue(script.stat().st_mode & 0o111)
            script.chmod(script.stat().st_mode & ~0o111)
            found = gen.differences(copied, EXAMPLE)
        self.assertEqual(
            found,
            [
                "files/valid/extra.json：仓库里多出这个文件，生成结果里没有它",
                "repo/ok/expect.json：内容不同",
                "repo/ok/repo/builders/runtimes.json：仓库里缺少这个文件",
                "repo/ok/repo/packages/m/moonkite-fib/1.2.0/tests/run_tests.sh：可执行位不同",
            ],
        )

    def test_regenerate_replaces_only_the_generated_directories(self):
        # 重新生成时只删除 files/ 和 repo/：手写的 README.md 和别的文件不动，这两个目录里多出来的文件被清掉
        gen = self._tool("gen-fixtures")
        with tempfile.TemporaryDirectory() as tmp:
            copied = Path(tmp) / "fixtures"
            shutil.copytree(FIXTURES, copied)
            readme = (copied / "README.md").read_bytes()
            (copied / "files" / "stale.txt").write_text("stale\n", encoding="utf-8")
            (copied / "keep.txt").write_text("keep\n", encoding="utf-8")
            count = gen.regenerate(copied, EXAMPLE)
            self.assertEqual((copied / "README.md").read_bytes(), readme)
            self.assertTrue((copied / "keep.txt").is_file())
            self.assertFalse((copied / "files" / "stale.txt").exists())
            self.assertEqual(count, sum(1 for part in gen.PARTS for p in (FIXTURES / part).rglob("*") if p.is_file()))
            self.assertEqual(gen.differences(copied, EXAMPLE), [])

    def test_failed_generation_leaves_the_fixtures_untouched(self):
        # 生成过程出错（例如改用例时写错了字段）时，仓库里现有的样例不能被改动：先在临时目录里生成，成功之后才替换。
        # 在最后一个阶段出错也一样：这时 files/ 已经生成好了，仓库里的 files/、repo/ 仍然都不动
        gen = self._tool("gen-fixtures")

        def snapshot(root):
            return {p.relative_to(root).as_posix(): (p.read_bytes(), bool(p.stat().st_mode & 0o111)) for p in root.rglob("*") if p.is_file()}

        def broken(fix, base):
            raise KeyError("no-such-field")

        for stage in ("invalid_cases", "repo_cases"):
            with self.subTest(failing=stage):
                with tempfile.TemporaryDirectory() as tmp:
                    copied = Path(tmp) / "fixtures"
                    shutil.copytree(FIXTURES, copied)
                    before = snapshot(copied)
                    working = getattr(gen, stage)
                    setattr(gen, stage, broken)
                    gen.FIXTURES = copied
                    out, err = io.StringIO(), io.StringIO()
                    try:
                        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                            code = gen.main([])
                    finally:
                        setattr(gen, stage, working)
                    self.assertEqual(snapshot(copied), before)
                    self.assertEqual((code, out.getvalue()), (1, ""))
                    self.assertIn("KeyError: 'no-such-field'", err.getvalue())  # 回溯指明出错的位置
                    self.assertIn("没有改动", err.getvalue())
                    # 排除原因之后照常生成
                    self.assertEqual(gen.differences(copied, EXAMPLE), [])


class TestClassificationRules(unittest.TestCase):
    """校验工具按分类词表的 rules 重现一级分类和二级主题，语义见 docs/分类词表.md 的“自动分类规则”。"""

    def setUp(self):
        self.taxonomy = V.load_taxonomy(ROOT / "taxonomy.json")

    def classify(self, classifiers=(), keywords=(), requires=(), ecosystem=None):
        result = self.taxonomy.classify(ecosystem, list(classifiers), list(keywords), list(requires))
        return result["category"], result["topics"]

    def test_classifiers_match_by_prefix(self):
        # 等于规则里的写法，或者以“规则里的写法 + ` :: `”开头
        self.assertEqual(self.classify(["Topic :: Software Development :: Testing :: Mocking"]), ("dev-test", ["testing"]))
        self.assertEqual(self.classify(["Topic :: Scientific/Engineering :: GIS"]), ("science-engineering", ["geospatial"]))
        # 以规则的写法开头、但后面不是 " :: " 的分类器不算命中这条规则
        self.assertEqual(self.classify(["Topic :: Scientific/Engineering :: GISX"]), ("data-science", ["numerical-computing"]))

    def test_keywords_match_whole_words_case_insensitively(self):
        # 整词匹配、不区分大小写；词组要求连续出现；连续的非字母数字字符换成一个空格
        self.assertEqual(self.classify(keywords=["Machine-Learning"]), ("ai-ml", ["machine-learning"]))
        self.assertEqual(self.classify(keywords=["COMPUTER USE"]), ("ai-ml", ["computer-use"]))
        self.assertEqual(self.classify(keywords=["computer usage"]), ("other", []))
        self.assertEqual(self.classify(keywords=["xmlparser"]), ("other", []))
        self.assertEqual(self.classify(keywords=["markdown", "XML"]), ("text-language", ["markup"]))
        # 多个关键词里任意一个命中即可
        self.assertEqual(self.classify(keywords=["unrelated", "time-series"]), ("data-science", ["time-series"]))

    def test_requires_are_normalized_before_comparing(self):
        # 小写，连续的 -、_、. 换成 -
        self.assertEqual(self.classify(requires=["Psycopg2_Binary"]), ("database", ["database-driver"]))
        self.assertEqual(self.classify(requires=["numpy"]), ("data-science", ["numerical-computing"]))

    def test_category_follows_priority_and_ties_go_to_the_earlier_rule(self):
        # 分类器（100）优先于关键词（40）；依赖（50）优先于关键词（40）
        self.assertEqual(self.classify(["Topic :: Software Development :: Testing"], ["machine learning"]), ("dev-test", ["testing"]))
        self.assertEqual(self.classify([], ["machine learning"], ["pytest"]), ("dev-test", ["testing"]))
        # 同为 100 时，数组里靠前的规则决定一级分类
        self.assertEqual(
            self.classify(["Topic :: Scientific/Engineering :: Visualization", "Topic :: Multimedia :: Graphics :: 3D Rendering"]),
            ("data-science", ["data-visualization"]),
        )

    def test_topics_are_the_union_over_rules_with_the_final_category(self):
        self.assertEqual(self.classify(["Topic :: Software Development :: Testing"], ["async"]), ("dev-test", ["testing", "concurrency-async"]))
        self.assertEqual(self.classify([], ["machine learning"], ["torch"]), ("ai-ml", ["deep-learning", "machine-learning"]))

    def test_fallback_rules_are_dropped_when_a_specific_rule_hits(self):
        # 优先级不超过 30 的规则是兜底规则：有更具体的规则命中时不参与合并
        self.assertEqual(self.classify(["Topic :: Database"]), ("database", ["database-engine"]))
        self.assertEqual(self.classify(["Topic :: Database :: Front-Ends"]), ("database", ["orm"]))
        self.assertEqual(self.classify(["Topic :: Database"], ["orm"]), ("database", ["orm"]))
        self.assertEqual(self.classify(["Topic :: Scientific/Engineering"], ["machine learning"]), ("ai-ml", ["machine-learning"]))
        # 只有兜底规则命中时，它们之间仍按优先级决定
        self.assertEqual(self.classify(["Topic :: Utilities", "Topic :: Scientific/Engineering"]), ("data-science", ["numerical-computing"]))

    def test_no_hit_is_other(self):
        self.assertEqual(self.classify(), ("other", []))
        self.assertEqual(self.classify(["Development Status :: 4 - Beta"], ["fibonacci"]), ("other", []))

    def test_rules_are_filtered_by_ecosystem(self):
        self.assertEqual(self.classify(["Topic :: Database"], ecosystem="python"), ("database", ["database-engine"]))
        self.assertEqual(self.classify(["Topic :: Database"], ecosystem="demo"), ("other", []))

    def test_example_package_is_reproduced(self):
        upstream = json.loads((EXAMPLE / "package.json").read_text(encoding="utf-8"))["upstream"]
        self.assertEqual(self.classify(upstream["classifiers"], upstream["keywords"], upstream["requires"]), ("science-engineering", ["mathematics"]))


class TestFacetRules(unittest.TestCase):
    """四个维度按 taxonomy.json 的 facet_rules 推导（校验工具的 derive_facets），语义见 docs/分类词表.md 的“维度的推导规则”。"""

    def setUp(self):
        self.taxonomy = V.load_taxonomy(ROOT / "taxonomy.json")

    def facets(self, classifiers=(), keywords=(), requires=()):
        return self.taxonomy.derive_facets("python", list(classifiers), list(keywords), list(requires))

    def test_audience_follows_the_intended_audience_classifiers(self):
        got = self.facets(["Intended Audience :: Developers", "Intended Audience :: Science/Research", "Intended Audience :: Religion"])
        self.assertEqual(got["audience"], ["Developers", "Science/Research"])  # Religion 不在词表里，忽略
        self.assertEqual(self.facets()["audience"], [])  # 这个维度没有默认值，没有命中就不写

    def test_languages_follow_the_programming_language_classifiers(self):
        cases = [
            (["Programming Language :: Python :: 3.12"], ["python"]),  # 下级分类器按前缀命中
            (["Programming Language :: C++", "Programming Language :: C"], ["c", "c++"]),
            (["Programming Language :: PL/SQL"], ["plsql"]),
            (["Programming Language :: Unix Shell"], ["shell"]),
            (["Programming Language :: Objective C"], ["objective-c"]),
            (["Programming Language :: SQL"], ["other"]),  # 词表里没有对应的语言时归为 other
            (["Programming Language :: Python", "Programming Language :: SQL"], ["python", "other"]),
        ]
        for classifiers, expected in cases:
            with self.subTest(classifiers=classifiers):
                self.assertEqual(self.facets(classifiers)["languages"], expected)
        self.assertEqual(self.facets()["languages"], ["python"])  # 没有语言分类器时用默认值

    def test_role_follows_explicit_phrases(self):
        cases = [
            (["web framework"], ["framework"]),
            (["browser extension"], ["plugin"]),
            (["cli tool"], ["tool"]),
            (["desktop app"], ["application"]),
            (["Command-Line Tool"], ["tool"]),  # 规范化之后比较：连字符当作空格，不区分大小写
            (["cli tool", "web framework"], ["framework", "tool"]),  # 命中的规则都生效，顺序按规则在数组里的顺序
            # 单个的词一律不是依据，用默认值
            (["framework", "frameworks", "plugin", "runtime", "tool", "toolkit", "application", "library"], ["library"]),
        ]
        for keywords, expected in cases:
            with self.subTest(keywords=keywords):
                self.assertEqual(self.facets([], keywords)["role"], expected)

    def test_interface_follows_explicit_phrases(self):
        cases = [
            (["cli tool"], ["cli"]),
            (["cli application"], ["cli"]),
            (["command line interface"], ["cli", "library"]),  # 提供命令行界面的包同时仍是库
            (["gui application"], ["gui"]),
            (["graphical user interface"], ["gui", "library"]),
            (["web service"], ["web-service"]),
            (["Web Services"], ["web-service"]),
            (["api server"], ["web-service"]),
            (["background daemon"], ["daemon"]),
            # 单个的词一律不是依据，用默认值
            (["cli", "gui", "daemon", "web", "server", "interface"], ["library"]),
        ]
        for keywords, expected in cases:
            with self.subTest(keywords=keywords):
                self.assertEqual(self.facets([], keywords)["interface"], expected)
        self.assertEqual(self.facets()["interface"], ["library"])

    def test_one_phrase_decides_both_role_and_interface(self):
        got = self.facets([], ["gui application"])
        self.assertEqual((got["role"], got["interface"]), (["application"], ["gui"]))
        got = self.facets([], ["command line interface"])
        self.assertEqual((got["role"], got["interface"]), (["library"], ["cli", "library"]))

    def test_runtime_role_has_no_rule(self):
        self.assertEqual(self.facets([], ["runtime", "python runtime"])["role"], ["library"])

    def test_example_package_matches_the_derived_facets(self):
        package = json.loads((EXAMPLE / "package.json").read_text(encoding="utf-8"))
        upstream = package["upstream"]
        got = self.taxonomy.derive_facets("python", upstream["classifiers"], upstream["keywords"], upstream["requires"])
        # 示例包的四个维度就是推导的结果：command line interface 得出 [cli, library]
        self.assertEqual(got, {name: package[name] for name in ("role", "interface", "audience", "languages")})

    def test_taxonomy_loader_rejects_bad_rules(self):
        doc = json.loads((ROOT / "taxonomy.json").read_text(encoding="utf-8"))

        def broken(mutate):
            copy = json.loads(json.dumps(doc))
            mutate(copy)
            return copy

        cases = {
            "结果里有未知的维度": lambda d: d["facet_rules"]["rules"][0]["result"].update(cost=["x"]),
            "取值不在词表里": lambda d: d["facet_rules"]["rules"][0]["result"].update(audience=["Kids"]),
            "match 写了两种信号": lambda d: d["facet_rules"]["rules"][0]["match"].update(keywords=["x"]),
            "缺少 result": lambda d: d["facet_rules"]["rules"][0].pop("result"),
            "id 与分类规则重复": lambda d: d["facet_rules"]["rules"][0].update(id=d["rules"][0]["id"]),
            "默认值不在词表里": lambda d: d["facet_rules"]["defaults"]["python"].update(role=["kernel"]),
            "没有 other 分类": lambda d: [c for c in d["categories"] if c["id"] == "other"][0].update(id="misc"),
            "priority 不是整数": lambda d: d["rules"][0].update(priority="100"),
        }
        for label, mutate in cases.items():
            with self.subTest(case=label):
                with self.assertRaises(V.SpecError):
                    V.Taxonomy(broken(mutate), "taxonomy.json")
        V.Taxonomy(broken(lambda d: d.pop("facet_rules")), "taxonomy.json")  # 没有这一节的词表照常可用


class TestTaxonomyMatchChecks(unittest.TestCase):
    """分类规则和维度规则的匹配条件只能写 classifiers、keywords、requires 中的信号，写法必须是字符串的数组、
    每项去掉首尾空白后不为空：读词表的自检和 gen-taxonomy 的自检都检查。"""

    RULE = "py-kw-machine-learning"  # 只按关键词判断的规则
    FACET_RULE = "py-facet-keyword-framework"

    def test_loader_rejects_bad_matches_in_classification_rules(self):
        doc = json.loads((ROOT / "taxonomy.json").read_text(encoding="utf-8"))
        self.assertEqual(list(next(r for r in doc["rules"] if r["id"] == self.RULE)["match"]), ["keywords"])

        def broken(mutate):
            copy = json.loads(json.dumps(doc))
            mutate(next(r for r in copy["rules"] if r["id"] == self.RULE))
            return copy

        cases = {
            "信号名未知": lambda r: r["match"].update(keyword=r["match"].pop("keywords")),
            "没有 match": lambda r: r.pop("match"),
            "match 是空的": lambda r: r.update(match={}),
            "信号下没有写法": lambda r: r["match"].update(keywords=[]),
            "写法是空字符串": lambda r: r["match"].update(keywords=[""]),
            "写法只有空白": lambda r: r["match"].update(keywords=[" ", "\t"]),
            "写法里有非字符串": lambda r: r["match"].update(keywords=["machine learning", 1]),
            "写法不是数组": lambda r: r["match"].update(keywords="machine learning"),
        }
        for label, mutate in cases.items():
            with self.subTest(case=label):
                with self.assertRaises(V.SpecError):
                    V.Taxonomy(broken(mutate), "taxonomy.json")
        # 写几种信号是可以的；写法两端的空白不算问题
        V.Taxonomy(broken(lambda r: r["match"].update(classifiers=["Topic :: Scientific/Engineering :: Mathematics"])), "taxonomy.json")
        V.Taxonomy(broken(lambda r: r["match"].update(keywords=[" machine learning "])), "taxonomy.json")

    def test_loader_rejects_bad_matches_in_facet_rules(self):
        doc = json.loads((ROOT / "taxonomy.json").read_text(encoding="utf-8"))

        def broken(patterns):
            copy = json.loads(json.dumps(doc))
            next(r for r in copy["facet_rules"]["rules"] if r["id"] == self.FACET_RULE)["match"].update(keywords=patterns)
            return copy

        for patterns in ([], [""], [" "], ["web framework", 1], "web framework"):
            with self.subTest(patterns=patterns):
                with self.assertRaises(V.SpecError):
                    V.Taxonomy(broken(patterns), "taxonomy.json")
        V.Taxonomy(broken([" web framework "]), "taxonomy.json")  # 写法两端的空白不算问题

    def test_gen_taxonomy_self_check_rejects_bad_matches(self):
        def rule(gen):
            return next(r for r in gen.RULES if r[0] == self.RULE)

        def replace_match(gen, match):
            for i, r in enumerate(gen.RULES):
                if r[0] == self.RULE:
                    gen.RULES[i] = r[:3] + (match,) + r[4:]

        def facet_rule(gen):
            return next(r for r in gen.FACET_RULES if r[0] == self.FACET_RULE)

        cases = {
            "分类规则的信号名未知": lambda gen: rule(gen)[3].update(keyword=rule(gen)[3].pop("keywords")),
            "分类规则的信号下没有写法": lambda gen: rule(gen)[3].update(keywords=[]),
            "分类规则的写法是空字符串": lambda gen: rule(gen)[3].update(keywords=[""]),
            "分类规则的写法只有空白": lambda gen: rule(gen)[3].update(keywords=[" "]),
            "分类规则的写法里有非字符串": lambda gen: rule(gen)[3].update(keywords=["machine learning", 1]),
            "分类规则的 match 是空的": lambda gen: replace_match(gen, {}),
            "维度规则写了两种信号": lambda gen: facet_rule(gen)[3].update(requires=["x"]),
            "维度规则的信号名未知": lambda gen: facet_rule(gen)[3].update(keyword=facet_rule(gen)[3].pop("keywords")),
            "维度规则的信号下没有写法": lambda gen: facet_rule(gen)[3].update(keywords=[]),
            "维度规则的写法里有空字符串": lambda gen: facet_rule(gen)[3].update(keywords=["x", ""]),
            "维度规则的写法只有空白": lambda gen: facet_rule(gen)[3].update(keywords=[" "]),
            "维度规则的写法里有非字符串": lambda gen: facet_rule(gen)[3].update(keywords=["x", 1]),
            "维度规则的写法不是数组": lambda gen: facet_rule(gen)[3].update(keywords="web framework"),
        }
        for label, mutate in cases.items():
            gen = _load_module("ohos_ports_spec_gen_taxonomy", ROOT / "tools" / "gen-taxonomy")
            mutate(gen)
            with self.subTest(case=label), self.assertRaises(ValueError):
                gen._check_consistent()
        gen = _load_module("ohos_ports_spec_gen_taxonomy", ROOT / "tools" / "gen-taxonomy")
        gen._check_consistent()  # 仓库里的数据通过自检


class TestAutoClassificationCheck(unittest.TestCase):
    """category_source 是 auto 时，校验工具按规则重现分类并与文件比较，不一致报告 taxonomy/auto-mismatch。"""

    def setUp(self):
        self.package = json.loads((EXAMPLE / "package.json").read_text(encoding="utf-8"))
        self.ctx = V.Context()

    def check(self, base, mutate):
        doc = json.loads(json.dumps(base))
        mutate(doc)
        return V.check_package(doc, self.ctx, V.Where())

    def codes(self, base, mutate):
        return [(i.code, i.path) for i in self.check(base, mutate)]

    def test_reproduced_classification_passes(self):
        self.assertEqual(self.codes(self.package, lambda d: None), [])
        # 二级主题按集合比较，顺序不同不算不一致
        auto = json.loads((FIXTURES / "files" / "valid" / "package.auto-keywords.json").read_text(encoding="utf-8"))
        self.assertEqual(auto["topics"], ["deep-learning", "machine-learning"])
        self.assertEqual(self.codes(auto, lambda d: d.update(topics=list(reversed(d["topics"])))), [])

    def test_mismatches_are_reported_with_a_hint(self):
        self.assertEqual(
            self.codes(self.package, lambda d: d.update(category="data-science", topics=["statistics"])),
            [("taxonomy/auto-mismatch", "/category"), ("taxonomy/auto-mismatch", "/topics")],
        )
        issues = self.check(self.package, lambda d: d.update(category="data-science", topics=["statistics"]))
        self.assertIn("science-engineering", issues[0].message)
        self.assertIn("manual", issues[0].message)
        self.assertEqual(self.codes(self.package, lambda d: d.update(topics=[])), [("taxonomy/auto-mismatch", "/topics")])

    def test_skipped_when_the_recorded_values_are_not_in_the_taxonomy(self):
        self.assertEqual(self.codes(self.package, lambda d: d.update(category="ml")), [("taxonomy/category", "/category")])
        self.assertEqual(self.codes(self.package, lambda d: d.update(topics=["testing"])), [("taxonomy/topic", "/topics/0")])

    def test_skipped_for_manual_entries_and_other_taxonomy_versions(self):
        self.assertEqual(
            self.codes(self.package, lambda d: d.update(category_source="manual", category="data-science", topics=["statistics"], notes="人工归类。")),
            [],
        )
        self.assertEqual(
            self.codes(self.package, lambda d: d.update(taxonomy_version=99, category="data-science", topics=["statistics"])),
            [("taxonomy/version", "/taxonomy_version")],
        )

    def test_missing_basis_is_reported_for_auto_entries(self):
        # upstream 里缺 keywords 或 requires 时无法重现：缺哪个报哪个，不再核对分类是否一致
        self.assertEqual(self.codes(self.package, lambda d: d["upstream"].pop("keywords")), [("taxonomy/basis-missing", "/upstream/keywords")])
        self.assertEqual(self.codes(self.package, lambda d: d["upstream"].pop("requires")), [("taxonomy/basis-missing", "/upstream/requires")])
        issues = self.check(self.package, lambda d: d.update(category="data-science", topics=["statistics"], upstream={"classifiers": []}))
        self.assertEqual(
            [(i.code, i.path) for i in issues],
            [("taxonomy/basis-missing", "/upstream/keywords"), ("taxonomy/basis-missing", "/upstream/requires")],
        )
        self.assertIn("tools/classify", issues[0].message)
        # manual 的条目不要求这两项；词表版本不是当前版本时只有 taxonomy/version 警告
        self.assertEqual(
            self.codes(self.package, lambda d: (d["upstream"].pop("keywords"), d.update(category_source="manual", notes="人工归类。"))),
            [],
        )
        self.assertEqual(
            self.codes(self.package, lambda d: (d["upstream"].pop("requires"), d.update(taxonomy_version=99))),
            [("taxonomy/version", "/taxonomy_version")],
        )


class TestClassifyTool(unittest.TestCase):
    """tools/classify：按规则重现分类并推导四个维度；默认只显示，--write 才写入。"""

    LABELS = ("category", "topics", "role", "interface", "audience", "languages")

    def setUp(self):
        self.gen = _load_module("ohos_ports_spec_classify", ROOT / "tools" / "classify")
        self.example = json.loads((EXAMPLE / "package.json").read_text(encoding="utf-8"))

    def run_tool(self, args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = self.gen.main(["--ecosystem", "python"] + [str(a) for a in args])
        return code, out.getvalue(), err.getvalue()

    @staticmethod
    def write(root, name, doc):
        path = Path(root) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return path

    def draft(self, name, classifiers, keywords, requires):
        """新包的草稿：只有骨架，分类字段和四个维度都没有。"""
        return {
            "schema_version": 1,
            "kind": "package",
            "name": name,
            "keywords": ["search-term"],
            "upstream": {
                "registry_url": "https://example.invalid/pypi/%s/" % name,
                "homepage": None,
                "source_repo": "https://example.invalid/git/%s.git" % name,
                "summary": None,
                "license": None,
                "classifiers": classifiers,
                "keywords": keywords,
                "requires": requires,
                "harvested_at": "2026-12-28T00:00:00Z",
            },
        }

    def test_show_mode_reports_without_writing(self):
        wrong = json.loads(json.dumps(self.example))
        wrong.update(category="data-science", topics=["statistics"], role=["tool"])
        with tempfile.TemporaryDirectory() as tmp:
            path = self.write(tmp, "package.json", wrong)
            before = path.read_bytes()
            code, out, err = self.run_tool([path])
            self.assertEqual((code, err), (0, ""))
            self.assertIn("science-engineering；二级主题  mathematics", out)
            self.assertIn("--write 会改动：category、topics", out)
            self.assertIn("已有值不覆盖：role（文件 tool；推导 library）", out)
            self.assertEqual(path.read_bytes(), before)

    def test_json_output(self):
        code, out, err = self.run_tool(["--json", EXAMPLE / "package.json"])
        self.assertEqual((code, err), (0, ""))
        body = json.loads(out)
        self.assertEqual(sorted(body), ["ecosystem", "ok", "packages", "taxonomy_version", "tool_version"])
        self.assertEqual((body["ok"], body["ecosystem"], body["taxonomy_version"]), (True, "python", V.load_taxonomy(ROOT / "taxonomy.json").version))
        entry = body["packages"][0]
        self.assertEqual(
            (entry["category"], entry["topics"], entry["role"], entry["interface"], entry["audience"], entry["languages"]),
            ("science-engineering", ["mathematics"], ["library"], ["cli", "library"], ["Developers", "Education"], ["c", "python"]),
        )
        self.assertEqual((entry["written"], entry["changes"], entry["issues"]), (False, {}, []))

    def test_write_corrects_auto_entries(self):
        wrong = json.loads(json.dumps(self.example))
        wrong.update(category="data-science", topics=["statistics"], taxonomy_version=1)
        with tempfile.TemporaryDirectory() as tmp:
            path = self.write(tmp, "package.json", wrong)
            code, out, err = self.run_tool([path, "--write"])
            self.assertEqual(code, 0, out + err)
            self.assertIn("已写入：category、topics", out)
            text = path.read_text(encoding="utf-8")
            after = json.loads(text)
            self.assertEqual((after["category"], after["topics"], after["category_source"]), ("science-engineering", ["mathematics"], "auto"))
            # 排版：两个空格缩进、非 ASCII 字符不转义、文件末尾一个换行；字段顺序不变
            self.assertEqual(text, json.dumps(after, ensure_ascii=False, indent=2) + "\n")
            self.assertIn("计算斐波那契数列的小库", text)
            self.assertEqual(list(after), list(wrong))
            # 四个维度已有值，不动
            self.assertEqual(after["interface"], wrong["interface"])

    def test_manual_entries_keep_their_classification(self):
        manual = json.loads(json.dumps(self.example))
        manual.update(category_source="manual", category="data-science", topics=["statistics"], notes="按用途人工归类。")
        with tempfile.TemporaryDirectory() as tmp:
            path = self.write(tmp, "package.json", manual)
            before = path.read_bytes()
            code, out, err = self.run_tool([path, "--write"])
            self.assertEqual(code, 0, out + err)
            self.assertIn("category_source 是 manual，分类字段不动", out)
            self.assertEqual(path.read_bytes(), before)
            # manual 的包也填空的维度
            del manual["audience"]
            path = self.write(tmp, "package.json", manual)
            self.run_tool([path, "--write"])
            after = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual((after["category"], after["audience"]), ("data-science", ["Developers", "Education"]))

    def test_write_fills_a_draft_in_schema_order(self):
        doc = self.draft("torch-vision-demo", ["Topic :: Scientific/Engineering :: Image Processing", "Programming Language :: Python :: 3"], ["Computer-Vision"], ["torch"])
        with tempfile.TemporaryDirectory() as tmp:
            path = self.write(tmp, "package.json", doc)
            code, out, err = self.run_tool([path, "--write"])
            self.assertEqual(code, 0, out + err)
            after = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual((after["category"], after["topics"], after["category_source"]), ("graphics-media", ["image-processing"], "auto"))
            self.assertNotIn("audience", after)  # 没有 Intended Audience 分类器，这个维度不填
            # 顶层字段按 package.schema.json 里 properties 的顺序排列
            self.assertEqual([f for f in after if f in self.gen.property_order()], [f for f in self.gen.property_order() if f in after])
            self.assertEqual(list(after)[-1], "upstream")
            # 写过之后再运行：不再改动
            self.assertIn("--write 不改动任何字段", self.run_tool([path])[1])

    def test_facets_are_filled_only_when_empty_unless_overwrite(self):
        doc = self.draft("starlamp-fft", ["Topic :: Scientific/Engineering"], ["web framework"], [])
        doc["role"] = ["tool"]
        with tempfile.TemporaryDirectory() as tmp:
            path = self.write(tmp, "package.json", doc)
            self.run_tool([path, "--write"])
            after = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual((after["role"], after["interface"], after["languages"]), (["tool"], ["library"], ["python"]))  # 已有值不动，空的填上
            self.run_tool([path, "--write", "--overwrite-facets"])
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["role"], ["framework"])

    def test_exit_codes(self):
        with tempfile.TemporaryDirectory() as tmp:
            no_basis = json.loads(json.dumps(self.example))
            del no_basis["upstream"]["requires"]
            missing = self.write(tmp, "missing/package.json", no_basis)
            code, out, err = self.run_tool([missing])
            self.assertEqual((code, "classify/basis-missing" in out), (1, True))  # 依据不全：处理不了
            code, out, err = self.run_tool([EXAMPLE / "1.2.0" / "port.json"])
            self.assertEqual((code, "classify/not-package" in out), (1, True))
            broken = Path(tmp) / "taxonomy.json"
            broken.write_text("{", encoding="utf-8")
            code, out, err = self.run_tool(["--taxonomy", broken, EXAMPLE / "package.json"])
            self.assertEqual((code, "分类词表有问题" in err), (2, True))
        # 用法错误：退出码 2（没有给 --ecosystem；词表里没有这个生态的规则）
        self.assertEqual(self.main_output([str(EXAMPLE / "package.json")])[0], 2)
        self.assertEqual(self.main_output(["--ecosystem", "rust", str(EXAMPLE / "package.json")])[0], 2)

    def main_output(self, args):
        """在进程内原样运行分类工具的 main()（不自动加 --ecosystem python，与 run_tool 不同），返回 (退出码, 标准输出, 标准错误)。"""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = self.gen.main([str(a) for a in args])
        return code, out.getvalue(), err.getvalue()

    def test_usage_errors_output_json(self):
        """用法错误以退出码 2 结束；加了 --json 时标准输出是一个对象（tool_version、ok、error），与校验工具相同。
        说明错误的文字同时写在标准错误里；没有 --json 时标准输出是空的。"""
        with tempfile.TemporaryDirectory() as tmp:
            package = self.write(tmp, "package.json", self.example)
            cases = [
                (["--ecosystem", "python", "--json", "--bogus"], "--bogus"),
                (["--ecosystem", "python", "--repo", tmp, "--json", package], "不能同时给出"),
                (["--ecosystem", "python", "--bogus", "--json"], "--bogus"),  # --json 写在出错的参数后面也一样
                (["--ecosystem", "python", "--json"], "请给出"),  # 没有指定目标
                (["--ecosystem", "rust", "--json", package], "rust"),  # 词表里没有这个生态的规则
                (["--json", package], "--ecosystem"),  # 没有给 --ecosystem
            ]
            for args, text in cases:
                with self.subTest(args=args):
                    code, out, err = self.main_output(args)
                    self.assertEqual(code, 2)
                    body = json.loads(out)
                    self.assertEqual(sorted(body), ["error", "ok", "tool_version"])
                    self.assertEqual((body["tool_version"], body["ok"]), (V.__version__, False))
                    self.assertEqual(sorted(body["error"]), ["kind", "message"])
                    self.assertEqual(body["error"]["kind"], "usage")
                    self.assertIn(text, body["error"]["message"])
                    self.assertIn("error:", err)
        code, out, err = self.main_output(["--ecosystem", "rust", str(EXAMPLE / "package.json")])  # 不加 --json
        self.assertEqual((code, out), (2, ""))
        self.assertIn("error:", err)
        # 在真实的进程里也一样
        tool = str(ROOT / "tools" / "classify")
        for args in (["--ecosystem", "python", "--js", "--bogus"], ["--ecosystem", "rust", "--json=1", str(EXAMPLE / "package.json")]):
            with self.subTest(process_args=args):
                proc = subprocess.run([sys.executable, tool] + args, capture_output=True, text=True)
                self.assertEqual(proc.returncode, 2)
                self.assertEqual(json.loads(proc.stdout)["error"]["kind"], "usage")
                self.assertIn("error:", proc.stderr)

    def test_ok_fixture_repo_is_fully_processed(self):
        # 三个包都有 keywords 和 requires（manual 的 starlamp-fft 也由采集工具写入），没有处理不了的
        code, out, err = self.run_tool(["--repo", FIXTURES / "repo" / "ok" / "repo"])
        self.assertEqual((code, "classify/basis-missing" in out, "处理了 3 个包" in out), (0, False, True), out + err)

    def test_repo_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.write(tmp, "packages/a/alpha-util/package.json", self.draft("alpha-util", [], [], []))
            self.write(tmp, "packages/b/beta-lib/package.json", self.draft("beta-lib", [], [], []))
            self.write(tmp, "packages/b/beta-lib/1.0.0/port.json", {"kind": "port"})  # 版本目录里的文件不是目标
            code, out, err = self.run_tool(["--repo", tmp, "--write"])
            self.assertEqual(code, 0, out + err)
            self.assertEqual(out.count("已写入："), 2)
            self.assertEqual(json.loads((Path(tmp) / "packages" / "a" / "alpha-util" / "package.json").read_text(encoding="utf-8"))["category"], "other")
            # 没有 packages/<首字符>/<包名>/package.json 的目录：用法错误，退出码 2
            code, out, err = self.main_output(["--ecosystem", "python", "--repo", str(EXAMPLE)])
            self.assertEqual((code, "没有 packages/<首字符>/<包名>/package.json" in err), (2, True))


class TestRepoJsonConvention(unittest.TestCase):
    """仓库里的 JSON 文件都遵守通用约定：UTF-8、两个空格缩进、文件末尾一个换行、没有重复键。"""

    EXCLUDED_DIRS = {FIXTURES / "files" / "invalid", FIXTURES / "repo" / "duplicate-key", FIXTURES / "repo" / "syntax-error"}

    @staticmethod
    def json_files():
        """仓库里的 JSON 文件。仓库目录是 git 工作区时只取已跟踪的文件，未跟踪的临时文件不参与检查；
        不是 git 工作区（例如 git archive 的导出副本），或者取不到已跟踪文件列表时，扫描目录下的全部文件。"""
        tracked = tracked_json_files()
        if tracked is not None:
            return tracked
        return sorted(ROOT.rglob("*.json"))

    def test_all_json_files_follow_convention(self):
        checked = 0

        def under(path, directory):
            try:
                path.relative_to(directory)
                return True
            except ValueError:
                return False

        for path in self.json_files():
            if any(under(path, d) for d in self.EXCLUDED_DIRS) or ".git" in path.parts:
                continue
            checked += 1
            with self.subTest(path=path.relative_to(ROOT).as_posix()):
                raw = path.read_bytes()
                self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), "有 BOM")
                text = raw.decode("utf-8")
                doc, issues = V.load_json_file(path)
                self.assertIsNotNone(doc)
                self.assertEqual([i.code for i in issues], [], text[:80])
        self.assertGreater(checked, 200)


def _escape_pointer(token):
    return str(token).replace("~", "~0").replace("/", "~1")


def _refs_under(node):
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "$ref" and isinstance(value, str):
                yield value
            else:
                yield from _refs_under(value)
    elif isinstance(node, list):
        for value in node:
            yield from _refs_under(value)


def ecosystem_entries(doc):
    """Schema 根对象 allOf 里登记生态的 if/then 条目：then 里引用了 ecosystems/ 下文件的那些元素。"""
    entries = []
    for item in doc.get("allOf", []):
        if isinstance(item, dict) and any(ref.startswith("ecosystems/") for ref in _refs_under(item.get("then"))):
            entries.append(item)
    return entries


def descriptions_outside(node, skipped):
    """(JSON pointer, 文本) 的序列：node 里所有是字符串的 description，skipped 里的对象及其子树除外。"""
    skipped = tuple(skipped)

    def walk(obj, pointer, inside_skipped):
        if isinstance(obj, dict):
            inside_skipped = inside_skipped or any(obj is entry for entry in skipped)
            if not inside_skipped and isinstance(obj.get("description"), str):
                yield pointer + "/description", obj["description"]
            for key, value in obj.items():
                yield from walk(value, pointer + "/" + _escape_pointer(key), inside_skipped)
        elif isinstance(obj, list):
            for index, value in enumerate(obj):
                yield from walk(value, "%s/%d" % (pointer, index), inside_skipped)

    yield from walk(node, "", False)


def taxonomy_descriptions(doc):
    """(JSON pointer, 文本) 的序列：taxonomy.json 里各生态共用的说明，即各分类、各二级主题、各维度和维度推导规则（facet_rules）的 description。
    规则（rules[] 和 facet_rules.rules[]）都标明了生态，各维度的取值（facets.<维度>.values[]）里有实现语言的名字，各生态的维度默认值
    （facet_rules.defaults）按生态分键、没有 description，都不在其中。"""
    for index, category in enumerate(doc["categories"]):
        base = "/categories/%d" % index
        yield base + "/description", category["description"]
        for n, topic in enumerate(category["topics"]):
            if isinstance(topic.get("description"), str):
                yield "%s/topics/%d/description" % (base, n), topic["description"]
    for name, facet in doc["facets"].items():
        yield "/facets/%s/description" % _escape_pointer(name), facet["description"]
    yield "/facet_rules/description", doc["facet_rules"]["description"]


class TestSharedSchemaDescriptions(unittest.TestCase):
    """各生态共用的说明里，description 不出现只属于某一个生态的写法；这些写法只放在 schema/ecosystems/ 下或标明生态的规则里。
    检查 schema/ 下除 ecosystems/ 以外的 *.schema.json（登记生态的 if/then 条目不检查，见 ecosystem_entries）和 taxonomy.json 里
    各分类、各二级主题、各维度和维度推导规则的说明（见 taxonomy_descriptions）。英文词不区分大小写，只按 ASCII 字母比较，按整词匹配；
    wheel 平台标签按形状匹配，区分大小写。"""

    TERMS = (
        ("Python", re.compile(r"(?<![A-Za-z0-9_])Python(?![A-Za-z0-9_])", re.IGNORECASE | re.ASCII)),
        ("PyPI", re.compile(r"(?<![A-Za-z0-9_])PyPI(?![A-Za-z0-9_])", re.IGNORECASE | re.ASCII)),
        ("PEP <数字>", re.compile(r"(?<![A-Za-z0-9_])PEP\s+\d+", re.IGNORECASE | re.ASCII)),
        ("trove", re.compile(r"(?<![A-Za-z0-9_])trove(?![A-Za-z0-9_])", re.IGNORECASE | re.ASCII)),
        ("wheel", re.compile(r"(?<![A-Za-z0-9_])wheel(?![A-Za-z0-9_])", re.IGNORECASE | re.ASCII)),
        ("abi3", re.compile(r"(?<![A-Za-z0-9_])abi3(?![A-Za-z0-9_])", re.IGNORECASE | re.ASCII)),
        ("cp<三位数字>", re.compile(r"(?<![A-Za-z0-9_])cp\d{3}(?![A-Za-z0-9_])", re.IGNORECASE | re.ASCII)),
        (".whl", re.compile(r"\.whl", re.IGNORECASE | re.ASCII)),
        (" :: ", re.compile(r" :: ")),
        ("wheel 平台标签（例如 linux_aarch64）", re.compile(r"(?<![A-Za-z0-9_])(?:(?:many|musl)?linux\d*|ohos)_[a-z0-9_]+")),
    )

    def term_hits(self, name, located):
        """located 是 (JSON pointer, 文本) 的序列；返回其中含有词表里写法的位置的说明。"""
        hits = []
        for pointer, text in located:
            for term, pattern in self.TERMS:
                if pattern.search(text):
                    hits.append("%s 的 %s 含有 %s" % (name, pointer, term))
        return hits

    def test_descriptions_do_not_contain_ecosystem_specific_terms(self):
        """schema/ 下各生态共用的 Schema 文件里的 description。"""
        checked = skipped = 0
        hits = []
        for path in sorted(SCHEMA_DIR.rglob("*.schema.json")):
            if V.ECOSYSTEMS_DIRNAME in path.relative_to(SCHEMA_DIR).parts:
                continue
            doc = json.loads(path.read_text(encoding="utf-8"))
            entries = ecosystem_entries(doc)
            name = path.relative_to(ROOT).as_posix()
            for entry in entries:
                skipped += sum(1 for _ in descriptions_outside(entry, []))
            located = list(descriptions_outside(doc, entries))
            checked += len(located)
            hits += self.term_hits(name, located)
        self.assertGreater(skipped, 0, "没有找到登记生态的 if/then 条目，跳过规则失效")
        self.assertGreater(checked, 200)
        self.assertEqual(hits, [], "\n".join(hits))

    def test_taxonomy_descriptions_do_not_contain_ecosystem_specific_terms(self):
        """taxonomy.json 里各生态共用的说明，范围见 taxonomy_descriptions。"""
        doc = json.loads((ROOT / "taxonomy.json").read_text(encoding="utf-8"))
        located = list(taxonomy_descriptions(doc))
        self.assertGreater(len(located), 10)
        hits = self.term_hits("taxonomy.json", located)
        self.assertEqual(hits, [], "\n".join(hits))

    def test_terms_match_whole_words_only(self):
        cases = {
            "Python 是 wheel 的平台标签": True,
            "identity.ecosystem 是python时": True,
            "identity.ecosystem 是 PYTHON 时": True,
            "Wheel 是平台标签": True,
            "PyPI 的分类器": True,
            "按 pep 503 规范化": True,
            "Trove 分类器": True,
            "例如 cp312、abi3": True,
            "例如 CP312、ABI3": True,
            "按 PEP 503 规范化": True,
            "Topic :: Software Development": True,
            "文件名以 .whl 结尾": True,
            "文件名以 .WHL 结尾": True,
            "例如 linux_aarch64": True,
            "例如 manylinux_2_28_aarch64": True,
            "manylinux2014_aarch64": True,
            "musllinux_1_1_x86_64": True,
            "平台标识是 ohos_aarch64": True,
            "ſPython 是生态名": True,
            "pythonic": False,
            "python3": False,
            "wheels": False,
            "cp31": False,
            "cp3121": False,
            "whl": False,
            "在 linux 上": False,
            "aarch64": False,
            "foolinux_aarch64": False,
            "foomanylinux2014_aarch64": False,
            "aarch64-unknown-linux-ohos": False,
            "sdist 是源码包": False,
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(any(pattern.search(text) for _, pattern in self.TERMS), expected)


@unittest.skipIf(jsonschema is None, "没有安装第三方的 jsonschema")
class TestReferenceAgreement(unittest.TestCase):
    """自带的 Schema 校验与 jsonschema（参照实现）对每个样例的通过与否一致。

    已知的唯一一类分歧是字符串末尾的一个换行符：pattern 以 $ 结尾时，本工具按 ECMA-262 的语义不通过，jsonschema 通过
    （它用 Python 的 re，$ 还能匹配在末尾换行符之前）。除了这一类，结论必须一致；属于这一类时，去掉末尾的换行符之后
    两边都必须通过，也就是分歧只来自这个换行符。"""

    def setUp(self):
        # 以 schema/ 下的相对路径为键：有的文件种类（例如 inputs）的 Schema 在 common/ 子目录下，与 KIND_SCHEMA 的写法一致
        contents = {
            path.relative_to(SCHEMA_DIR).as_posix(): json.loads(path.read_text(encoding="utf-8"))
            for path in sorted(SCHEMA_DIR.rglob("*.json"))
        }
        registry = Registry()
        for path in sorted(SCHEMA_DIR.rglob("*.json")):
            rel = path.relative_to(SCHEMA_DIR).as_posix()
            resource = Resource.from_contents(contents[rel])
            registry = registry.with_resource(rel, resource)
            if rel != path.name:
                # common/ 子目录下的文件作为根 Schema 校验时，它引用同目录文件写的是文件名，再按文件名登记一次
                registry = registry.with_resource(path.name, resource)
        self.validators = {name: jsonschema.Draft202012Validator(schema, registry=registry) for name, schema in contents.items()}
        self.mine = V.SchemaRegistry(SCHEMA_DIR)

    def conclusions(self, doc, schema_file):
        """(本工具是否不通过, jsonschema 是否不通过)。本工具的 format 错误不计入：jsonschema 默认不检查 format。"""
        my_errors = [e for e in self.mine.validate(doc, schema_file) if e[1] != "format"]
        theirs = list(self.validators[schema_file].iter_errors(doc))
        return bool(my_errors), bool(theirs)

    def test_agree_with_jsonschema(self):
        checked = 0
        for path, doc in reference_documents():
            checked += 1
            schema_file = V.KIND_SCHEMA[doc["kind"]]
            mine_failed, theirs_failed = self.conclusions(doc, schema_file)
            if mine_failed == theirs_failed:
                continue
            with self.subTest(path=path.relative_to(ROOT).as_posix()):
                self.assertTrue(mine_failed and not theirs_failed, "本工具通过而 jsonschema 不通过：%s" % path.name)
                self.assertTrue(ends_with_newline(doc), "结论不同，但文件里没有以换行符结尾的字符串：%s" % path.name)
                stripped = self.conclusions(without_trailing_newline(doc), schema_file)
                self.assertEqual(stripped, (False, False), "去掉末尾的换行符之后结论仍然不同：%s" % path.name)
        self.assertGreater(checked, 300)

    def test_known_difference_about_trailing_newline(self):
        # ^a$ 对 "a\n"：本工具不通过，jsonschema 通过，这就是上面允许的那一类分歧；对 "a" 两边都通过
        schema = {"type": "string", "pattern": "^a$"}
        theirs = jsonschema.Draft202012Validator(schema)
        self.assertEqual(list(theirs.iter_errors("a\n")), [])
        self.assertEqual(list(theirs.iter_errors("a")), [])
        self.assertTrue(self.mine._v("a\n", schema, SCHEMA_DIR, "", 0).errors)
        self.assertFalse(self.mine._v("a", schema, SCHEMA_DIR, "", 0).errors)

    def test_identity_items_reject_trailing_newline_in_both_implementations(self):
        # record_id 的五项里，identity 四项“不含换行符”的约束写成 not 加 pattern，不靠 $ 的含义：
        # 末尾的换行符在 jsonschema（Python 的 re）下也拦得住，与本工具的结论相同
        for filename in ("build-record.json", "verify-record.json"):
            original = json.loads((FIXTURES / "files" / "valid" / filename).read_text(encoding="utf-8"))
            schema_file = V.KIND_SCHEMA[original["kind"]]
            with self.subTest(file=filename):
                self.assertEqual(self.conclusions(original, schema_file), (False, False))
            for field in ("ecosystem", "name", "version", "runtime"):
                with self.subTest(file=filename, field=field):
                    doc = json.loads(json.dumps(original))
                    doc["identity"][field] += "\n"
                    self.assertEqual(self.conclusions(doc, schema_file), (True, True))


if __name__ == "__main__":
    unittest.main()
