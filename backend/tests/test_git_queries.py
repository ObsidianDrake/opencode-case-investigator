import os
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from investigator.workspace.evidence import workspace_operation
from investigator.workspace.git_queries import GitQueries
from investigator.workspace.gitea_agent import CaseQueries


class GitQueryTests(unittest.TestCase):
    def test_argument_policy(self):
        query = GitQueries("a" * 32, None, None)
        for tail in ("log --oneline -n 5 HEAD", "show --format='%H%n%B' HEAD",
                     "blame -L 2,3 HEAD -- 'a file.pl'", "log -L2,3:src/demo.pl HEAD",
                     "diff --stat HEAD~1 HEAD -- src", "rev-parse --short HEAD",
                     "grep -n -F -e word HEAD -- src", "cat-file -p HEAD:src/demo.pl",
                     "ls-tree -r --name-only HEAD", "branch --contains HEAD", "tag --list"):
            with self.subTest(tail=tail):
                self.assertTrue(query.permits(query.prefix + tail))
        for tail in ("push", "config user.name test", "fetch", "tag new", "branch new",
                     "diff --no-index /a /b", "log --output=/tmp/file", "log -- ../other",
                     "log -- /etc", "show HEAD:.git/config", "-C /tmp log", "tag --delete old",
                     "cat-file --filters HEAD:test", "log --oneline && echo other",
                     "show HEAD > out", "grep -e '$HOME'", "blame -L 1,3 --contents file test",
                     "log -L 1,2:../external", "status\nanything", "log | head"):
            with self.subTest(tail=tail):
                self.assertFalse(query.permits(query.prefix + tail))

    def test_approved_line_queries_on_pinned_private_snapshot(self):
        def git(cwd, *args):
            return subprocess.check_output(["git", *args], cwd=cwd, text=True).strip()

        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, HOME=temp):
            base = Path(temp) / "repos"
            upstream = base / "Team" / "Demo.git"
            upstream.mkdir(parents=True)
            git(upstream, "init", "-q")
            git(upstream, "config", "user.name", "test")
            git(upstream, "config", "user.email", "test@example.invalid")
            f = upstream / "demo.pl"
            for content, message in (("a\nb\nc\n", "initial"), ("a\nchanged\nc\n", "adjust line (#27)"),
                                     ("elsewhere\nchanged\nc\n", "unrelated line")):
                f.write_text(content)
                git(upstream, "add", "demo.pl")
                git(upstream, "commit", "-qm", message)
            revision = git(upstream, "rev-parse", "HEAD")
            origin = git(upstream, "rev-parse", "HEAD~1")
            f.write_text("new upstream version\n")
            git(upstream, "commit", "-qam", "after case creation")
            key = "a" * 32
            args = dict(key=key, base=base.as_uri(), repo="Team/Demo", revision=revision)
            query = CaseQueries("https://code.example", "Team/Demo")
            prepare = Mock(side_effect=lambda: workspace_operation("history_workspace", args))
            query.git = GitQueries(key, prepare, lambda: workspace_operation("history_workspace", {"key": key}))
            work = Path(temp, "shared", "source")
            work.mkdir(parents=True)
            row = dict(sid="s", site="remote", workspace=str(work.parent), session_directory=str(work.parent))
            event = dict(id="p", sessionID="s", permission="bash", tool=dict(callID="c", messageID="m"))
            active = dict(lock=threading.Lock(), sending=True, stopped=threading.Event(), message_id="u")
            try:
                for tail, expected in (("log -L 2,2:demo.pl HEAD", "adjust line (#27)"),
                                       ("blame -L 2,2 HEAD -- demo.pl", origin[:7]),
                                       ("rev-parse HEAD", revision)):
                    command = query.git.prefix + tail
                    part = dict(tool="bash", callID="c", state={"input": dict(command=command, workdir=str(work))})
                    oc = Mock(side_effect=[[event], dict(info={"parentID": "u"}, parts=[part]), True])
                    query.respond(oc, row, "u", active)
                    self.assertEqual(oc.call_args.args[2], {"reply": "once"})
                    output = subprocess.check_output(["/bin/sh", "-c", command], cwd=work, text=True)
                    self.assertIn(expected, output)
                    self.assertNotIn("unrelated line", output)
                prepare.assert_called_once()
            finally:
                query.git.cleanup()
            self.assertFalse(Path(temp, ".case-investigator-history-" + key).exists())
