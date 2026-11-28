#!/usr/bin/env python3
"""Unit tests for tools/scrub_paths.py and tools/repo_root.py.

    python -B tools/test_scrub_paths.py            (or: python -B -m unittest tools/test_scrub_paths.py)

All private values used here are synthetic and are injected through the Scrubber constructor; the
test reads no private rules file.  The samples are assembled at run time so that
`scrub_paths.py --check` passes on this file itself.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True

import scrub_paths as sp  # noqa: E402
import repo_root as rr  # noqa: E402

def drive(letter: str, *parts: str, sep: str = "\\") -> str:
    return letter + ":" + sep + sep.join(parts)


def em(user: str, dom: str) -> str:
    return user + chr(64) + dom


# synthetic private values (no real name, host, cable or directory)
SERIAL = "000000" + "ZZTEST"
HOST = "ExampleHost_QQ1"
USER = "zq" + "tester"
WS_DIR = "Example_Workspace_Dir"
PROJ_DIR = "EXAMPLE_PARENT_DIR"
_LIT = {"serial": SERIAL, "host": HOST, "host_short": "QQHZ", "user": USER, "ws_dir": WS_DIR, "proj_dir": PROJ_DIR}
_Q, _R, _C = "q:", "r:", "c:"      # drive letters split off so that this file passes --check
RULES = {
    "<WS>": _Q + "/" + PROJ_DIR.lower() + "/" + WS_DIR.lower(),
    "<PYTHON>": _R + "/apps/conda/envs/torch/python.exe",
    "<PYTHON_ENV>": _R + "/apps/conda/envs/torch",
    "<VIVADO_ROOT>": _Q + "/apps/amdtools/2025.2/vivado",
    "<AMD_TOOLS>": _Q + "/apps/amdtools",
    "<MATLAB_ROOT>": _Q + "/apps/mathworks",
    "<USER>": _C + "/users/" + USER,
}
PRIVATE = sp.parse_private_rules({"literals": _LIT, "path_rules": [[pre, ph] for ph, pre in RULES.items()]}, "test")
NONE = sp.PrivateRules()


def win(prefix: str, *rest: str, sep: str = "\\", upper: bool = False) -> str:
    """Windows-style path from a normalised rule prefix, e.g. win(RULES['<WS>'], 'results', 'x')."""
    head = prefix.replace("/", sep)
    if upper:
        head = head.upper()
    return sep.join([head] + list(rest))


WS = win(RULES["<WS>"])
S = sp.Scrubber(private=PRIVATE)


def scrub(text: str, json_mode: bool = False, scrubber: sp.Scrubber = S):
    return scrubber.scrub_text(text, json_mode=json_mode)[0]


@contextlib.contextmanager
def rules_env():
    """$RGBRN_PRIVATE_RULES -> a temporary file with the synthetic rules."""
    old = os.environ.get(sp.RULES_ENV)
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "rules.json"
        f.write_text(json.dumps({"literals": _LIT, "path_rules": [[pre, ph] for ph, pre in RULES.items()]}), encoding="utf-8")
        os.environ[sp.RULES_ENV] = str(f)
        try:
            yield f
        finally:
            if old is None:
                os.environ.pop(sp.RULES_ENV, None)
            else:
                os.environ[sp.RULES_ENV] = old


def run_main(*argv: str):
    out, err = io.StringIO(), io.StringIO()
    with rules_env(), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = sp.main(list(argv))
    return code, out.getvalue(), err.getvalue()


class TextRules(unittest.TestCase):
    def test_workspace_backslash_and_slash(self):
        self.assertEqual(scrub(win(RULES["<WS>"], "results", "a_1", "b.json")), "<WS>/results/a_1/b.json")
        self.assertEqual(scrub(win(RULES["<WS>"], "results", "a", sep="/")), "<WS>/results/a")
        self.assertEqual(scrub(win(RULES["<WS>"], "results", upper=True) + "\\"), "<WS>/results/")
        self.assertEqual(scrub(WS), "<WS>")

    def test_double_backslash_in_python_source(self):
        src = 'p = "%s"' % win(RULES["<WS>"], "scripts", "x.py").replace("\\", "\\\\")
        self.assertEqual(scrub(src), 'p = "<WS>/scripts/x.py"')

    def test_map_to_repo_relative(self):
        sc = sp.Scrubber(maps=[("results/tgn_run", "6_experiments/tgn_af")], private=PRIVATE)
        self.assertEqual(scrub(win(RULES["<WS>"], "results", "tgn_run", "eval", "m.csv"), scrubber=sc),
                         "6_experiments/tgn_af/eval/m.csv")
        # a different sub path is still a <WS> path
        self.assertEqual(scrub(win(RULES["<WS>"], "scripts", "x.py"), scrubber=sc), "<WS>/scripts/x.py")

    def test_python_vivado_matlab(self):
        self.assertEqual(scrub(win(RULES["<PYTHON>"])), "<PYTHON>")
        self.assertEqual(scrub(win(RULES["<PYTHON>"], sep="/")), "<PYTHON>")
        self.assertEqual(scrub(win(RULES["<PYTHON_ENV>"], "Scripts", "pip.exe")), "<PYTHON_ENV>/Scripts/pip.exe")
        self.assertEqual(scrub(win(RULES["<VIVADO_ROOT>"], "bin", "vivado.bat")), "<VIVADO_ROOT>/bin/vivado.bat")
        self.assertEqual(scrub(win(RULES["<MATLAB_ROOT>"], "bin", "matlab.exe")), "<MATLAB_ROOT>/bin/matlab.exe")
        other = win(RULES["<AMD_TOOLS>"], "2025.2", "Vitis", "bin", "xsct.bat")
        self.assertEqual(scrub(other), "<AMD_TOOLS>/2025.2/Vitis/bin/xsct.bat")

    def test_user_serial_host(self):
        home = win(RULES["<USER>"], "AppData", "Local", "x")
        self.assertEqual(scrub(home), "<USER>/AppData/Local/x")
        self.assertEqual(scrub("user %s logged in" % USER), "user <USER> logged in")
        self.assertEqual(scrub("-cable %s" % SERIAL), "-cable <JTAG_SERIAL>")
        self.assertEqual(scrub("hw_target localhost:3121/xilinx_tcf/Digilent/%s" % SERIAL.lower()),
                         "hw_target localhost:3121/xilinx_tcf/Digilent/<JTAG_SERIAL>")
        self.assertEqual(scrub("| Host : %s" % HOST), "| Host : <HOST>")
        self.assertEqual(scrub("%s %s" % (HOST.upper(), HOST.lower())), "<HOST> <HOST>")
        self.assertEqual(scrub(WS_DIR + " workspace"), "<WS> workspace")
        self.assertEqual(scrub("..\\%s\\x" % PROJ_DIR), "..\\<WS_PARENT>\\x")

    def test_user_word_boundaries(self):
        self.assertEqual(scrub("%s_files" % USER), "<USER>_files")
        self.assertEqual(scrub("%sville" % USER), "%sville" % USER)  # part of a longer word: untouched

    def test_other_drive_paths(self):
        self.assertEqual(scrub(drive("D", "data", "run", "x.json")), "<ABS>/x.json")
        self.assertEqual(scrub(drive("E", "scratch", "out", sep="/") + "/"), "<ABS>/out/")
        self.assertEqual(scrub(drive("F", "a") + ", and " + drive("G", "b", "c.txt")), "<ABS>/a, and <ABS>/c.txt")
        self.assertEqual(scrub("see " + drive("D", "x", "y") + "."), "see <ABS>/y.")
        self.assertEqual(scrub("(" + drive("D", "x", "y") + ")"), "(<ABS>/y)")
        self.assertEqual(scrub("copy to " + drive("H", sep="\\")), "copy to <ABS>/")

    def test_generic_examples_kept(self):
        for p in (drive("C", "Xilinx", "Vivado", "2025.2", "bin", "vivado.bat"),
                  drive("C", "Program Files", "MATLAB", "R2026a", "bin", "matlab.exe"),
                  drive("C", "Program Files (x86)", "Tool", "x.exe"),
                  drive("C", "Python312", "python.exe"),
                  drive("C", "Windows", "System32")):
            self.assertEqual(scrub(p), p, p)
        sc = sp.Scrubber(keep_generic=False, private=PRIVATE)
        self.assertEqual(scrub(drive("C", "Python312", "python.exe"), scrubber=sc), "<ABS>/python.exe")

    def test_not_a_drive(self):
        for s in ("http://localhost:3121/x", "https://example.com/a/b", "file:///x/y", "a=b:c/d",
                  "[A-Z]:[\\\\/]", "Note:/ nothing", "t:3121/xilinx_tcf"):
            self.assertEqual(scrub(s), s, s)

    def test_emails(self):
        keep = "xianjun.jiao@imec.be putaoshu@msn.com kenneth.wilke@gmail.com j@w1.fi"
        self.assertEqual(scrub(keep), keep)
        self.assertEqual(scrub("mail me: " + em("someone", "lab.edu.cn") + " now"), "mail me: <EMAIL> now")
        self.assertEqual(scrub("models@v6.py and a@example.com"), "models@v6.py and a@example.com")
        addr = em("someone", "lab.edu.cn")
        sc = sp.Scrubber(allow_emails=[addr], private=PRIVATE)
        self.assertEqual(scrub(addr, scrubber=sc), addr)

    def test_idempotent(self):
        corpus = "\n".join([
            win(RULES["<WS>"], "results", "a", "b.json"),
            '"%s"' % win(RULES["<PYTHON>"]),
            win(RULES["<VIVADO_ROOT>"], "bin", "vivado.bat"),
            win(RULES["<USER>"], "x"),
            drive("D", "q", "r.txt"),
            "-cable " + SERIAL, HOST, USER, em("a", "b.org"),
            drive("C", "Xilinx", "Vivado"),
        ])
        once = scrub(corpus)
        self.assertEqual(scrub(once), once)
        self.assertEqual(S.find_violations(once), [])

    def test_line_numbers(self):
        text = "ok\nok\n%s\nok\n-cable %s\n" % (win(RULES["<WS>"], "a"), SERIAL)
        _new, subs = S.scrub_text(text)
        self.assertEqual([(s.line, s.rule) for s in subs], [(3, "WS"), (5, "JTAG_SERIAL")])

    def test_newlines_and_length_preserved(self):
        text = "a\r\n%s\r\nb\r\n" % win(RULES["<WS>"], "x")
        self.assertEqual(scrub(text), "a\r\n<WS>/x\r\nb\r\n")


class JsonSafety(unittest.TestCase):
    def test_json_escaped_paths(self):
        obj = {"p": win(RULES["<WS>"], "results", "a", "m.csv"), "q": [win(RULES["<PYTHON>"])],
               "n": 3, "serial": SERIAL, "cmd": "run " + win(RULES["<VIVADO_ROOT>"], "bin", "vivado.bat") + " -x\n"}
        text = json.dumps(obj, indent=1)
        self.assertIn("\\\\", text)
        new = scrub(text, json_mode=True)
        back = json.loads(new)
        self.assertEqual(back["p"], "<WS>/results/a/m.csv")
        self.assertEqual(back["q"], ["<PYTHON>"])
        self.assertEqual(back["serial"], "<JTAG_SERIAL>")
        self.assertEqual(back["cmd"], "run <VIVADO_ROOT>/bin/vivado.bat -x\n")
        self.assertEqual(scrub(new, json_mode=True), new)

    def test_json_escape_sequence_not_swallowed(self):
        # "...\\x\n" : the \n after the path is a JSON escape, not a directory separator
        text = json.dumps({"p": win(RULES["<WS>"], "dir") + "\n next"})
        back = json.loads(scrub(text, json_mode=True))
        self.assertEqual(back["p"], "<WS>/dir\n next")

    def test_file_level_json_and_jsonl(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "a.json").write_text(json.dumps({"k": win(RULES["<WS>"], "z")}), encoding="utf-8")
            (d / "b.jsonl").write_text("\n".join(json.dumps({"i": i, "k": win(RULES["<PYTHON>"])}) for i in range(3)) + "\n",
                                       encoding="utf-8")
            code, _o, _e = run_main("--write", str(d))
            self.assertEqual(code, 0)
            self.assertEqual(json.loads((d / "a.json").read_text(encoding="utf-8")), {"k": "<WS>/z"})
            rows = [json.loads(x) for x in (d / "b.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual([r["k"] for r in rows], ["<PYTHON>"] * 3)


class FileHandling(unittest.TestCase):
    def test_encodings_and_newlines_preserved(self):
        body = "x = '%s'\r\ny = 2\r\n" % win(RULES["<WS>"], "a")
        want = "x = '<WS>/a'\r\ny = 2\r\n"
        cases = {
            "utf8.py": body.encode("utf-8"),
            "bom.ps1": b"\xef\xbb\xbf" + body.encode("utf-8"),
            "utf16.txt": b"\xff\xfe" + body.encode("utf-16-le"),
            "latin.md": (body + "caf\xe9\r\n").encode("latin-1"),
        }
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            for n, raw in cases.items():
                (d / n).write_bytes(raw)
            code, _o, _e = run_main("--write", str(d))
            self.assertEqual(code, 0)
            self.assertEqual((d / "utf8.py").read_bytes(), want.encode("utf-8"))
            self.assertEqual((d / "bom.ps1").read_bytes(), b"\xef\xbb\xbf" + want.encode("utf-8"))
            self.assertEqual((d / "utf16.txt").read_bytes(), b"\xff\xfe" + want.encode("utf-16-le"))
            self.assertEqual((d / "latin.md").read_bytes(), (want + "caf\xe9\r\n").encode("latin-1"))

    def test_report_does_not_write(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "a.py"
            f.write_text("p = %r\n" % win(RULES["<WS>"], "x"), encoding="utf-8")
            before = f.read_bytes()
            code, out, _e = run_main("--report", str(d))
            self.assertEqual(code, 0)
            self.assertIn("<WS>/x", out)
            self.assertEqual(f.read_bytes(), before)

    def test_binary_untouched_by_write(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "blob.pt"
            raw = b"\x00\x01" + win(RULES["<WS>"], "x").encode() + b"\x00"
            f.write_bytes(raw)
            run_main("--write", str(d))
            self.assertEqual(f.read_bytes(), raw)

    def test_protected_roots_refused(self):
        with tempfile.TemporaryDirectory() as d:
            prot = Path(d) / "protected"
            prot.mkdir()
            f = prot / "a.py"
            f.write_text("p = " + win(RULES["<WS>"], "x") + "\n", encoding="utf-8")
            os.environ["RGBRN_SCRUB_PROTECT"] = str(prot)
            try:
                code, _o, err = run_main("--write", str(f))
                self.assertEqual(code, 2)
                self.assertIn("protected", err)
                self.assertIn(win(RULES["<WS>"], "x"), f.read_text(encoding="utf-8"))
                code, _o, err = run_main("--copy", str(f), "--to", str(Path(d) / "out"))
                self.assertEqual(code, 0)  # reading from a protected root is allowed
                self.assertEqual((Path(d) / "out" / "a.py").read_text(encoding="utf-8"), "p = <WS>/x\n")
                code, _o, err = run_main("--copy", str(f), "--to", str(prot / "sub"), "--overwrite")
                self.assertEqual(code, 2)  # writing into one is not
            finally:
                os.environ.pop("RGBRN_SCRUB_PROTECT", None)

class CheckMode(unittest.TestCase):
    def test_check_pass_and_fail_without_echo(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "clean.py").write_text("p = '<WS>/x'\n# upstream: xianjun.jiao@imec.be\n", encoding="utf-8")
            code, out, _e = run_main("--check", str(d))
            self.assertEqual(code, 0, out)
            (d / "bad.tcl").write_text("set c %s\nset p %s\n" % (SERIAL, drive("D", "x", "y")), encoding="utf-8")
            (d / "bin.dat").write_bytes(b"\x00\x00" + HOST.encode() + b"\x00")
            (d / "ok.json").write_text(json.dumps({"p": "<WS>/z"}), encoding="utf-8")
            code, out, _e = run_main("--check", str(d))
            self.assertEqual(code, 1)
            self.assertIn("bad.tcl:1: [JTAG_SERIAL]", out)
            self.assertIn("bad.tcl:2: [ABS_PATH]", out)
            self.assertIn("bin.dat: binary file contains [HOST]", out)
            self.assertNotIn(SERIAL, out)
            self.assertNotIn(HOST, out)
            self.assertNotIn("ok.json", out)

    def test_check_detects_unknown_email_only(self):
        v = S.find_violations("a " + em("x", "y.edu") + " b xianjun.jiao@imec.be")
        self.assertEqual([x.rule for x in v], ["EMAIL"])

    def test_repo_tools_are_clean(self):
        # with the rules of this machine, if a private rules file is configured; otherwise the generic rules
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = sp.main(["--check", str(HERE)])
        self.assertEqual(code, 0, out.getvalue())


class PrivateRulesLoading(unittest.TestCase):
    def test_without_rules_only_generic_rules_apply(self):
        sc = sp.Scrubber(private=NONE)
        self.assertEqual(scrub(win(RULES["<WS>"], "a", "b.json"), scrubber=sc), "<ABS>/b.json")
        self.assertEqual(scrub("user %s on %s" % (USER, HOST), scrubber=sc), "user %s on %s" % (USER, HOST))
        self.assertEqual([v.rule for v in sc.find_violations(drive("D", "x", "y"))], ["ABS_PATH"])

    def test_load_order_and_errors(self):
        missing = Path(tempfile.gettempdir()) / "no_such_rules_file_for_test.json"
        self.assertFalse(sp.load_private_rules(env={}, local=missing).loaded)
        with self.assertRaises(sp.ScrubError):
            sp.load_private_rules(env={sp.RULES_ENV: str(missing)})
        with rules_env() as f:
            loaded = sp.load_private_rules(env={sp.RULES_ENV: str(f)})
            self.assertTrue(loaded.loaded)
            self.assertEqual(dict(loaded.literals), _LIT)
            self.assertTrue(sp.load_private_rules(env={}, local=f).loaded)

    def test_require_private_rules_and_files_from(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "a.txt").write_text("-cable %s\n" % SERIAL, encoding="utf-8")
            (d / "list.txt").write_text(str(d / "a.txt") + "\n", encoding="utf-8")
            code, out, _e = run_main("--check", "--require-private-rules", "--files-from", str(d / "list.txt"))
            self.assertEqual(code, 1, out)
            self.assertIn("[JTAG_SERIAL]", out)
            self.assertNotIn(SERIAL, out)

    def test_rules_file_is_never_scanned(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / sp.LOCAL_RULES_NAME).write_text(drive("D", "x", "y"), encoding="utf-8")
            code, out, _e = run_main("--check", d)
            self.assertEqual(code, 0, out)

    def test_second_literal_not_echoed(self):
        v = S.find_violations("%s %s" % (HOST, SERIAL))
        self.assertTrue(v)
        for item in v:
            self.assertNotIn(SERIAL, item.snippet)
            self.assertNotIn(HOST, item.snippet)


class CopyMode(unittest.TestCase):
    def test_copy_scrubs_refuses_and_keeps_existing(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            src, dst = d / "src", d / "dst"
            (src / "sub").mkdir(parents=True)
            (src / "a.py").write_text("p = %r\n" % win(RULES["<WS>"], "x"), encoding="utf-8")
            (src / "sub" / "r.csv").write_text("a,b\n1,%s\n" % drive("D", "q", "z.bin"), encoding="utf-8")
            (src / "m.bit").write_bytes(b"\x00bit")
            (src / "run.log").write_text("log", encoding="utf-8")
            (src / "hw_server_x.txt").write_text("x", encoding="utf-8")
            (src / "rep.rpt").write_text("| Host : %s\n" % HOST, encoding="utf-8")
            (src / "dirty.pt").write_bytes(b"\x00" + SERIAL.encode() + b"\x00")
            (src / "big.csv").write_text("x" * 50, encoding="utf-8")
            (dst).mkdir()
            (dst / "a.py").write_text("sanitised\n", encoding="utf-8")
            code, out, _e = run_main("--copy", str(src), "--to", str(dst), "--max-bytes", "40")
            self.assertEqual(code, 0, out)
            self.assertEqual((dst / "a.py").read_text(encoding="utf-8"), "sanitised\n")  # kept
            self.assertEqual((dst / "sub" / "r.csv").read_text(encoding="utf-8"), "a,b\n1,<ABS>/z.bin\n")
            for name in ("m.bit", "run.log", "hw_server_x.txt", "rep.rpt", "dirty.pt", "big.csv"):
                self.assertFalse((dst / name).exists(), name)
                self.assertIn("REFUSED " + str(src / name), out)
            code, out, _e = run_main("--copy", str(src / "rep.rpt"), "--to", str(dst / "rep.rpt"),
                                     "--allow-suffix", ".rpt")
            self.assertEqual((dst / "rep.rpt").read_text(encoding="utf-8"), "| Host : <HOST>\n")
            code, out, _e = run_main("--copy", str(src / "a.py"), "--to", str(dst), "--overwrite", "--dry-run")
            self.assertEqual((dst / "a.py").read_text(encoding="utf-8"), "sanitised\n")  # dry run
            run_main("--copy", str(src / "a.py"), "--to", str(dst), "--overwrite")
            self.assertEqual((dst / "a.py").read_text(encoding="utf-8"), "p = '<WS>/x'\n")


class RepoRoot(unittest.TestCase):
    def setUp(self):
        self._env = dict(os.environ)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)

    def test_root_found_from_any_start(self):
        root = rr.repo_root()
        self.assertTrue((root / "tools" / "repo_root.py").is_file())
        self.assertEqual(rr.repo_root(start=root / "tools" / "x.py"), root)
        self.assertEqual(rr.repo_path("tools"), root / "tools")

    def test_root_env_override_validated(self):
        os.environ["RGBRN_ROOT"] = tempfile.gettempdir()
        with self.assertRaises(rr.ToolNotFound):
            rr.repo_root()

    def test_python_env_priority(self):
        for k in rr.ENV_PYTHON:
            os.environ.pop(k, None)
        self.assertEqual(rr.python_exe(), sys.executable)
        os.environ["CF_PYTHON"] = sys.executable
        self.assertEqual(rr.python_exe(), sys.executable)
        os.environ["RGBRN_PYTHON"] = str(Path(sys.executable).with_name("no_such_python.exe"))
        with self.assertRaises(rr.ToolNotFound) as cm:
            rr.python_exe()
        self.assertIn("RGBRN_PYTHON", str(cm.exception))

    def test_vivado_and_matlab_resolution(self):
        with tempfile.TemporaryDirectory() as d:
            bindir = Path(d) / "Vivado" / "2025.2" / "bin"
            bindir.mkdir(parents=True)
            (bindir / "vivado.bat").write_text("@echo off\n")
            for k in rr.ENV_VIVADO:
                os.environ.pop(k, None)
            os.environ["PATH"] = ""
            with self.assertRaises(rr.ToolNotFound) as cm:
                rr.vivado_root()
            self.assertIn("VIVADO", str(cm.exception))
            os.environ["CF_VIVADO"] = str(bindir.parent)
            self.assertEqual(rr.vivado_root(), bindir.parent)
            os.environ["VIVADO"] = str(bindir / "vivado.bat")
            self.assertEqual(rr.vivado_root(), bindir.parent)
            self.assertEqual(rr.vivado_bat(), bindir / "vivado.bat")
            mb = Path(d) / "MATLAB" / "bin"
            mb.mkdir(parents=True)
            (mb / "matlab.exe").write_text("")
            for k in rr.ENV_MATLAB:
                os.environ.pop(k, None)
            with self.assertRaises(rr.ToolNotFound):
                rr.matlab_exe()
            os.environ["MATLAB"] = str(mb.parent)
            self.assertEqual(rr.matlab_exe(), mb / "matlab.exe")
            # command-line values: directory, launcher or bin folder; one that does not resolve is an error even
            # when the environment names another installation
            for value in (bindir.parent, bindir / "vivado.bat", bindir, '"%s"' % bindir.parent):
                self.assertEqual(rr.resolve_vivado(value), bindir.parent)
            self.assertEqual(rr.resolve_vivado(None), bindir.parent)
            self.assertEqual(rr.vivado_bat(bindir.parent), bindir / "vivado.bat")
            for value in (mb.parent, mb / "matlab.exe"):
                self.assertEqual(rr.resolve_matlab(value), mb / "matlab.exe")
            with self.assertRaises(rr.ToolNotFound):
                rr.resolve_vivado(Path(d) / "no_such_dir")
            with self.assertRaises(rr.ToolNotFound):
                rr.resolve_matlab(Path(d) / "no_such_dir")

    def test_jtag_serial_and_expand(self):
        os.environ.pop("RGBRN_JTAG_SERIAL", None)
        self.assertEqual(rr.jtag_serial(), "")
        with self.assertRaises(rr.ToolNotFound):
            rr.jtag_serial(required=True)
        os.environ["RGBRN_JTAG_SERIAL"] = "ABC123"
        self.assertEqual(rr.expand("-cable <JTAG_SERIAL>"), "-cable ABC123")
        with self.assertRaises(ValueError):
            rr.expand("<ABS>/x")
        os.environ.pop("RGBRN_WS", None)
        with self.assertRaises(rr.ToolNotFound):
            rr.expand("<WS>/x")
        os.environ["RGBRN_WS"] = tempfile.gettempdir()
        self.assertTrue(rr.expand("<WS>/x").endswith("/x"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
