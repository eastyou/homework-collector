"""第81-90轮优化测试：代码质量与 Windows 打包准备。"""
import ast
import os
import re
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import core

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(name):
    with open(os.path.join(ROOT, name), encoding="utf-8") as f:
        return f.read()


class R81VersionSingleSource(unittest.TestCase):
    def test_version_single_source(self):
        self.assertRegex(core.__version__, r"^\d+\.\d+\.\d+$")
        self.assertEqual(core.app_title(), f"{core.APP_NAME} v{core.__version__}")
        app = read("app.py")
        self.assertNotIn(f'"{core.__version__}"', app)  # app 不再写死版本号
        self.assertIn("core.__version__", app)
        self.assertIn("core.app_title()", app)
        # README 标题版本与单源一致（防文档漂移）
        self.assertIn(f"v{core.__version__}", read("README.md").splitlines()[0])


class R82SelfTest(unittest.TestCase):
    def test_run_self_test_all_pass(self):
        ok, lines = core.run_self_test()
        self.assertTrue(ok, lines)
        self.assertIn(core.__version__, lines[0])
        self.assertTrue(all("[PASS]" in ln for ln in lines[1:-1]))

    def test_cli_self_test_and_version_exit_codes(self):
        for args, needle in [(["--self-test"], "全部通过"),
                             (["--version"], core.__version__)]:
            r = subprocess.run([sys.executable, "app.py", *args], cwd=ROOT,
                               capture_output=True, text=True, encoding="utf-8", timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn(needle, r.stdout)
        # 自检报告文件落在程序目录（windowed exe 无控制台时靠它看结果）
        report = os.path.join(ROOT, "selftest-result.txt")
        self.assertTrue(os.path.exists(report))
        os.remove(report)


class R83TypeAnnotations(unittest.TestCase):
    def test_all_functions_have_return_annotation(self):
        for name in ("core.py", "tts.py", "app.py"):
            tree = ast.parse(read(name))
            missing = [n.name for n in ast.walk(tree)
                       if isinstance(n, ast.FunctionDef) and n.returns is None]
            self.assertEqual(missing, [], f"{name} 缺返回值标注: {missing}")

    def test_core_annotations_resolvable(self):
        import typing
        for fn in (core.switch_class, core.parse_window_geometry,
                   core.compute_stats, core.run_self_test):
            hints = typing.get_type_hints(fn)
            self.assertIn("return", hints, fn.__name__)


class R84NarrowExcept(unittest.TestCase):
    def test_no_bare_except_and_broad_ones_justified(self):
        total_broad = 0
        for name in ("core.py", "tts.py", "app.py"):
            for ln in read(name).splitlines():
                self.assertNotRegex(ln, r"except\s*:", f"{name} 裸 except: {ln}")
                if "except Exception" in ln:
                    total_broad += 1
                    # 保留的宽捕获必须同行注明理由（容错/第三方/回调）
                    self.assertIn("#", ln, f"{name} 宽捕获未注明理由: {ln}")
        # 第84轮前 core 有10处宽捕获，现全项目仅剩7处有意保留
        self.assertLessEqual(total_broad, 7)

    def test_narrowed_paths_still_tolerate_bad_data(self):
        with tempfile.TemporaryDirectory() as td:
            bad = os.path.join(td, "data.json")
            with open(bad, "w", encoding="utf-8") as f:
                f.write("{不是JSON")
            self.assertEqual(core.load_history(bad), [])
            self.assertEqual(core.load_profiles(bad)[1], core.DEFAULT_CLASS)
            self.assertIsNone(core._read_lock(bad))
        students, _session, _hist = core.restore_profile({"students": "坏数据"})
        self.assertEqual(len(students), 50)  # 坏班级档回示例名单


class R85CompletionRateDedup(unittest.TestCase):
    def test_completion_rate_semantics(self):
        self.assertEqual(core.completion_rate(0, 0), 1.0)
        self.assertEqual(core.completion_rate(3, 4), 0.75)
        self.assertEqual(core.completion_rate(0, 5), 0.0)

    def test_all_callers_equivalent_to_old_formula(self):
        # 等价性护航：四处调用方结果与旧内联公式逐项一致
        mk = lambda i, st, g="第1组": core.Student(f"{i:02d}", f"生{i}", g, status=st)
        students = [mk(1, core.STATUS_SUBMITTED), mk(2, core.STATUS_LATE),
                    mk(3, core.STATUS_PENDING), mk(4, core.STATUS_EXCUSED),
                    mk(5, core.STATUS_PENDING, "第2组")]
        old = ((1 + 1) / 4)  # submitted+late=2, due=5-1=4
        self.assertEqual(core.compute_stats(students)["rate"], old)
        self.assertEqual(core.dashboard_stats(students)["stats"]["rate"], old)
        rows = {r["group"]: r for r in core.group_progress(students)}
        self.assertEqual(rows["第1组"]["rate"], 2 / 3)
        self.assertEqual(rows["第2组"]["rate"], 0.0)
        # 源码不再有内联重复公式（docstring 里提旧公式不算）
        code = [ln for ln in read("core.py").splitlines()
                if "rate =" in ln and "/ due" in ln]
        self.assertEqual(code, [])


class R86FilenameConstants(unittest.TestCase):
    def test_constants_values_and_no_scattered_literals(self):
        self.assertEqual(core.DATA_FILENAME, "data.json")
        self.assertEqual(core.BACKUP_DIRNAME, "backups")
        self.assertEqual(core.LOG_FILENAME, "app.log")
        self.assertEqual(core.TTS_CACHE_DIRNAME, "tts_cache")
        for name in ("app.py", "tts.py"):
            src = read(name)
            for lit in ('"data.json"', '"backups"', '"app.log"', '"tts_cache"'):
                self.assertNotIn(lit, src, f"{name} 仍有写死 {lit}")
        # core 里字面量只出现在常量定义处（各1次）
        src = read("core.py")
        for lit in ('"backups"', '"app.log"', '"tts_cache"'):
            self.assertEqual(src.count(lit), 1, lit)

    def test_paths_built_from_constants(self):
        p = os.path.join("x", core.DATA_FILENAME)
        self.assertTrue(core.backup_dir_for(p).endswith(core.BACKUP_DIRNAME))
        self.assertTrue(core.log_path_for(p).endswith(core.LOG_FILENAME))
        self.assertTrue(core.lock_path_for(p).endswith(core.LOCK_SUFFIX))


class R87SplitParseRoster(unittest.TestCase):
    def test_parse_equivalence_cases(self):
        cases = [
            ("张三\n李四\n", [("01", "张三", ""), ("02", "李四", "")]),
            ("学号,姓名,组别,组长\n01,张三,第1组,是\n02,李四,第1组,\n",
             [("01", "张三", "第1组"), ("02", "李四", "第1组")]),
            ("张三,第2组\n李四,第2组\n", [("01", "张三", "第2组"), ("02", "李四", "第2组")]),
            ("01 张三 第1组\n02 李四 第1组\n",
             [("01", "张三", "第1组"), ("02", "李四", "第1组")]),
        ]
        for text, expected in cases:
            students, _w = core.parse_roster_text(text)
            got = [(s.student_id, s.name, s.group) for s in students]
            self.assertEqual(got, expected, text)
        students, _ = core.parse_roster_text("学号,姓名,组别,组长\n01,张三,第1组,是\n")
        self.assertTrue(students[0].is_leader)
        # 重复学号换号、空文件、只有表头等旧行为不变
        students, warnings = core.parse_roster_text("01,张三\n01,李四\n")
        self.assertNotEqual(students[0].student_id, students[1].student_id)
        self.assertTrue(any("学号重复" in w for w in warnings))
        self.assertEqual(core.parse_roster_text("")[0], [])
        self.assertEqual(core.parse_roster_text("学号,姓名\n")[0], [])

    def test_split_helpers_directly(self):
        self.assertEqual(core._roster_rows(["a,b", "c,d"]), [["a", "b"], ["c", "d"]])
        self.assertEqual(core._roster_row_fields(["张三"], None), ("", "张三", "", ""))
        many = [core.Student(f"{i:03d}", f"生{i}") for i in range(core.MAX_ROSTER + 5)]
        capped, warnings = core._cap_roster_result(list(many), [])
        self.assertEqual(len(capped), core.MAX_ROSTER)
        self.assertTrue(any("超过单班上限" in w for w in warnings))


class R88BuildBat(unittest.TestCase):
    def test_bat_robustness_checks(self):
        bat = read("build_windows.bat")
        for needle in ("py -3", "version_info >= (3, 10)",
                       "core.__version__", "app.py --self-test",
                       "科代表收作业助手.exe\" --self-test",
                       "if not exist", "goto :pipfail", "%%~zF"):
            self.assertIn(needle, bat)
        # pip 两步都查 errorlevel（此前 pip 升级失败不查、带病继续）
        self.assertGreaterEqual(bat.count("if errorlevel 1"), 6)
        # bat 必须是 CRLF 行尾（Windows cmd 对 LF-only 偶发解析问题）
        raw = open(os.path.join(ROOT, "build_windows.bat"), "rb").read()
        self.assertIn(b"\r\n", raw)
        self.assertNotIn(b"\n", raw.replace(b"\r\n", b""))


class R89Spec(unittest.TestCase):
    def test_version_info_text_from_single_source(self):
        text = core.windows_version_info_text()
        self.assertIn("VSVersionInfo", text)
        self.assertIn(core.__version__, text)
        self.assertIn(core.APP_NAME, text)
        compile(text, "version_info.txt", "exec")  # 语法合法（PyInstaller 按 Python 解析）

    def test_spec_content(self):
        spec = read("homework_collector.spec")
        ast.parse(spec)  # spec 本身语法合法
        for needle in ('"edge_tts"', '"openpyxl"', '"PIL.ImageDraw"',
                       "sample_roster.csv", "icon.ico", "windows_version_info_text",
                       "console=False", "version=_version_file"):
            self.assertIn(needle, spec)


class R90RequirementsAndReleaseFiles(unittest.TestCase):
    def test_requirements_grouped_and_complete(self):
        req = read("requirements.txt")
        for pkg in ("edge-tts>=", "openpyxl>=", "Pillow>="):
            self.assertIn(pkg, req)
        build = read("requirements-build.txt")
        self.assertIn("PyInstaller>=", build)
        self.assertIn("-r requirements.txt", build)
        # 每条依赖行都有版本下限（防装到太旧版本行为不一致）
        for ln in req.splitlines():
            ln = ln.strip()
            if ln and not ln.startswith("#"):
                self.assertIn(">=", ln.split("#")[0], ln)

    def test_gitignore_and_release_checklist(self):
        gi = read(".gitignore")
        for needle in ("data.json", "backups/", "tts_cache/", "dist/", "__pycache__/"):
            self.assertIn(needle, gi)
        checklist = read("RELEASE-CHECKLIST.md")
        for needle in ("build_windows.bat", "--self-test", "F5", "F6", "data.json"):
            self.assertIn(needle, checklist)
