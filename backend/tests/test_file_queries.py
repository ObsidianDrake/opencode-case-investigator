import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from unittest.mock import Mock

from investigator.workspace import file_queries
from investigator.workspace.evidence import file_query_workspace
from investigator.workspace.gitea_agent import CaseQueries


class FileQueryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = Path(temp.name)
        self.run_dir = home / "run"
        self.source = self.run_dir / ".opencode-tmp" / "case-1" / "source"
        self.source.mkdir(parents=True)
        self.program = home / "installed"
        self.program.mkdir()
        self.scope = dict(directory=str(self.run_dir), source=str(self.source), roots=list(map(str, (
            self.run_dir, self.source.parent, self.program))))
        self.home = str(home)
        self.key = "a" * 32
        self.query = CaseQueries()
        self.query.configure_files(self.key, self.scope, self.prepare)
        (self.program / "demo.pl").write_text("old\n")
        (self.source / "demo file.pl").write_text("new\n")

    def prepare(self, scope):
        with patch.dict(os.environ, HOME=self.home):
            root = Path(file_queries.__file__).parent
            file_query_workspace(self.key, scope, (root / "file_queries.py").read_text(),
                                 {p: (root / p).read_text() for p in ("shell_queries.py", "git_queries.py", "query_sandbox.py")})

    def permits(self, command):
        part = dict(tool="bash", callID="call", state=dict(input=dict(command=command)))
        message = dict(info=dict(parentID="turn"), parts=[part])
        item = dict(permission="bash", tool=dict(callID="call"))
        return self.query.permits(item, message, "turn", str(self.run_dir), str(self.source.parent))

    def test_flag_path_and_shell_limits(self):
        for tail in ("cat ../outside", "diff --to-file a b", "tail -f changes", "grep -f patterns a",
                     "cat .hidden", "head /etc/passwd", "cat .opencode-tmp/other/source/a",
                     "cat a > b", "cat a | wc", "cat a\ncat b", "cat *.pl", "cat $HOME",
                     "curl a", "rm a"):
            with self.subTest(tail=tail):
                self.assertFalse(self.permits(self.query.file_prefix + tail))
        self.assertFalse(self.query.files_ready)

    def test_natural_commands_in_permission_request_and_runner(self):
        history = Path(self.home, ".case-investigator-history-" + self.key)
        self.scope["history"] = self.key
        history.mkdir()
        (history / "lib").mkdir()
        tracked = history / "lib" / "demo.pl"
        tracked.write_text("sub lookup {}\nneedle\nend\n")
        for args in (["init", "-q"], ["add", "."],
                     ["-c", "user.name=test", "-c", "user.email=test@example.invalid", "commit", "-qm", "add lookup"]):
            subprocess.run(["git", *args], cwd=history, check=True)
        self.query.git = Mock()
        for folder, value in (("Central", "old"), ("UAT", "new")):
            d = self.run_dir / folder
            d.mkdir()
            (d / "a").write_text(value + "\n")
        alias = '/usr/bin/git --no-pager -C "$HOME/.case-investigator-history-' + self.key + '" '
        examples = [
            (alias + 'grep -rn -e "sub lookup" HEAD -- lib/', "sub lookup"),
            (alias + 'log -S "lookup" --oneline -- lib/demo.pl', "add lookup"),
            (alias + "show HEAD:lib/demo.pl | sed -n '2,2p'", "needle"),
            (alias + 'grep -n "needle" HEAD -- lib/demo.pl', "2:needle"),
            (alias + r'grep -n -e "sub\slookup" HEAD -- lib/demo.pl', "sub lookup"),
            (alias + "ls-tree -r HEAD --name-only | grep -i demo", "lib/demo.pl"),
            (alias + "show -L 1,2:HEAD:lib/demo.pl", "needle"),
            (alias + "show HEAD:lib/demo.pl | grep -n -B1 -A1 needle", "end"),
            ("cd " + str(self.source) + " && /usr/bin/git --no-pager log --oneline -5", "add lookup"),
            ("diff -ru Central UAT | head -n 200", "+new"),
            ("diff Central/a UAT/a | head -n 100", "> new"),
            ("diff " + str(self.program / "demo.pl") + " UAT/a | head -n 50", "> new"),
            ("grep -n old " + str(self.program / "demo.pl"), "1:old"),
            ("grep -n new Central/a UAT/a", "1:new"),
            ("head -n 20 " + str(self.program / "demo.pl"), "old"),
            ('ls -la "$HOME/.case-investigator-history-' + self.key + '" 2>/dev/null || echo "Directory not found"', ".git"),
            ("wc -l Central/a UAT/a", "total"),
        ]
        item = dict(permission="bash", tool=dict(callID="c"))
        for raw, expected in examples:
            with self.subTest(raw=raw):
                encoded = raw.encode().hex()
                wrapped = self.query.file_prefix + "request " + encoded
                part = dict(tool="bash", callID="c", state=dict(input=dict(command=raw)))
                message = dict(info=dict(parentID="turn"), parts=[part])
                self.assertTrue(self.query.permits(dict(item, patterns=[wrapped]), message, "turn",
                                                   str(self.run_dir), str(self.source.parent)))
                run = subprocess.run([str(Path(self.home, ".case-investigator-read-" + self.key, "query")),
                                      "request", encoded], env=dict(os.environ, HOME=self.home),
                                     cwd=self.run_dir, capture_output=True, text=True, timeout=5)
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertIn(expected, run.stdout)
        for raw in ("diff Central/a UAT/a | head -n 1 /etc/passwd", "git -C /tmp status",
                    "head -n 3 /etc/passwd", "git log > outfile", "cat Central/a && echo more",
                    "git grep -e word HEAD -- ../outside", "diff Central UAT | sed -n '1w bad'",
                    "git grep word HEAD | grep -f /etc/private word", "cat $(pwd)"):
            with self.subTest(raw=raw):
                self.assertFalse(self.permits(self.query.file_prefix + "request " + raw.encode().hex()))

    def test_scoped_discovery_and_external_tcsh_startup_file(self):
        setup = Path(self.home, "tools", "init", "cshrc.demo")
        setup.parent.mkdir(parents=True)
        setup.write_text("setenv TOOL_HOME /opt/tool\nsetenv PATH /opt/tool/bin\nsource local.csh\n")
        program = self.program / "demo.pl"
        program.write_text("#!/usr/bin/perl\nprint 1;\n")
        link = self.run_dir / "current"
        link.symlink_to(program)
        (self.program / ".private.pl").touch()
        (self.program / "external").symlink_to(setup.parent, target_is_directory=True)
        examples = [
            ("file -- current", "symbolic link"),
            ("/usr/bin/file -L -- current", "Perl script"),
            ("find . -type l -print", "./current\n"),
            ("/usr/bin/find " + str(self.program) + " -maxdepth 2 -type f -name '*.pl' | head -n 50",
             str(program) + "\n"),
            ("find '" + str(self.program) + "' -name 'cshrc*'", ""),
            ("grep -n 'TOOL_HOME|setenv PATH|source ' " + str(setup) + " | head -n 50", ""),
            ("/usr/bin/grep -En 'TOOL_HOME|setenv PATH|source ' " + str(setup) + " | head -n 50",
             "1:setenv TOOL_HOME /opt/tool\n2:setenv PATH /opt/tool/bin\n3:source local.csh\n"),
        ]
        helper = str(Path(self.home, ".case-investigator-read-" + self.key, "query"))
        for raw, expected in examples:
            with self.subTest(raw=raw):
                encoded = raw.encode().hex()
                self.assertTrue(self.permits(self.query.file_prefix + "request " + encoded))
                result = subprocess.run([helper, "request", encoded], cwd=self.run_dir, timeout=5,
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                if raw.startswith(("file", "/usr/bin/file")):
                    self.assertIn(expected, result.stdout)
                else:
                    self.assertEqual(result.stdout, expected)
        for raw in ("file -C current", "find . -delete", "find . -exec tool", "find . -execdir tool",
                    "find . -fprint output", "find /etc -name x", "grep -n x /etc/shadow",
                    "grep -n x " + str(setup) + " | cat /etc/shadow"):
            with self.subTest(raw=raw):
                self.assertFalse(self.permits(self.query.file_prefix + "request " + raw.encode().hex()))
        private = setup.with_name("private")
        private.write_text("private-data")
        setup.unlink()
        setup.symlink_to(private)
        link.unlink()
        link.symlink_to(private)
        for raw in ("grep -n private " + str(setup), "file -L current"):
            result = subprocess.run([helper, "request", raw.encode().hex()], cwd=self.run_dir,
                                    capture_output=True, timeout=5)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn(b"private-data", result.stdout)

    @unittest.skipUnless(os.access("/usr/bin/bwrap", os.X_OK), "bubblewrap is required for isolated queries")
    def test_option_rich_queries_on_real_case_runner(self):
        self.scope["history"] = self.key
        self.query.git = Mock()
        history = Path(self.home, ".case-investigator-history-" + self.key)
        history.mkdir()
        for args in (["init", "-q"], ["-c", "user.name=test", "-c", "user.email=test@example.invalid",
                                     "commit", "--allow-empty", "-qm", "Fix seal handling"]):
            subprocess.run(["git"] + args, cwd=history, check=True)
        (self.run_dir / "job.log").write_text("first\nseal123\nlast\n")
        examples = (
            ("git -C " + str(self.source) + " --no-pager log --regexp-ignore-case --grep fix "
             "--pretty='format:%h | %s' --date=iso-strict", "Fix seal handling"),
            ("grep -En -A 1 'seal[0-9]+' job.log | tail -n 2", "3-last"),
            ("cat --show-ends job.log | wc --lines", "3"),
            ("wc --max-line-length job.log", "7"),
            ("ls -lh job.log", "job.log"),
        )
        for raw, expected in examples:
            encoded = raw.encode().hex()
            with self.subTest(raw=raw):
                self.assertTrue(self.permits(self.query.file_prefix + "request " + encoded))
                result = subprocess.run([str(Path(self.home, ".case-investigator-read-" + self.key, "query")),
                                         "request", encoded], cwd=self.run_dir, env=dict(os.environ, HOME=self.home),
                                        capture_output=True, text=True, timeout=8)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(expected, result.stdout)
        for raw in ("git log --out=bad", "git log --ext-diff", "git push origin HEAD", "tail -F job.log",
                    "git -C /tmp log --all", "cat -A /etc/passwd", "cat -A job.log | head >out"):
            with self.subTest(raw=raw):
                self.assertFalse(self.permits(self.query.file_prefix + "request " + raw.encode().hex()))

    def test_helper_rejects_non_regular_files_and_links(self):
        self.prepare(self.scope)
        helper = str(Path(self.home, ".case-investigator-read-" + self.key, "query"))
        outside = Path(self.home, "private")
        outside.write_text("outside-data")
        (self.run_dir / "link").symlink_to(outside)
        os.link(outside, self.run_dir / "hardlink")
        os.mkfifo(self.run_dir / "pipe")
        for name in ["link", "hardlink", "pipe", str(outside)]:
            with self.subTest(name=name):
                result = subprocess.run([helper, "cat", name], capture_output=True, timeout=4, cwd=self.run_dir)
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn(b"outside-data", result.stdout)

    @unittest.skipUnless(shutil.which("tcsh"), "tcsh is required for shell integration")
    def test_tcsh_queries_with_snapshot_and_installed_program(self):
        left = str(self.program / "demo.pl")
        right = "'.opencode-tmp/case-1/source/demo file.pl'"
        (self.run_dir / "deployed.pl").symlink_to(left)
        for tail, status, evidence in [
                ("diff -u deployed.pl " + right, 1, "+new"),
                ("diff -u " + left + " " + right, 1, "+new"),
                ("diff -q " + left + " " + left, 0, ""),
                ("cmp -s " + left + " " + right, 1, ""),
                ("grep -n new " + right, 0, "1:new"),
                ("head -n 1 " + right, 0, "new"),
                ("tail -n 1 " + right, 0, "new"),
                ("cat -n " + right, 0, "new"),
                ("wc -l " + right, 0, "1"),
                ("sha256sum " + right, 0, "7aa7a535")]:
            with self.subTest(tail=tail):
                command = self.query.file_prefix + tail
                self.assertTrue(self.permits(command))
                run = subprocess.run(["tcsh", "-fc", command], cwd=self.run_dir,
                                     env=dict(os.environ, HOME=self.home), text=True, capture_output=True)
                self.assertEqual(run.returncode, status, run.stderr)
                self.assertIn(evidence, run.stdout)
        with patch.dict(os.environ, HOME=self.home):
            file_query_workspace(self.key)
        self.assertFalse(Path(self.home, ".case-investigator-read-" + self.key).exists())
