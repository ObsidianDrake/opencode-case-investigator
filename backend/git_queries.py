"""Validate the complete shell invocation before approving a case Git query."""

import re
import shlex

REV = r"(?:HEAD|[0-9a-fA-F]{4,64})(?:[~^][0-9]{0,3})*"
RANGE = rf"{REV}(?:\.\.\.?{REV})?"
LINES = r"[1-9][0-9]{0,6},[1-9][0-9]{0,6}"
COUNT = r"[1-9][0-9]{0,2}"
HISTORY_OPS = {"log", "rev-list"}
REVISION_OPS = {"log", "diff", "rev-list", "show", "ls-tree", "rev-parse", "describe",
                "merge-base", "grep", "cat-file", "shortlog"}
PATH_OPS = {"log", "show", "blame", "diff", "ls-files", "ls-tree", "grep", "status", "rev-list"}
LOG_FLAGS = {"--oneline", "--decorate", "--graph", "--first-parent", "--merges",
             "--no-merges", "--fixed-strings", "--reverse", "--no-decorate", "--follow", "--date=short"}
DIFF_FLAGS = {"--stat", "--shortstat", "--name-only", "--name-status", "--no-patch",
              "-s", "-p", "--patch", "--numstat", "--no-color"}
FLAGS = {
    "log": LOG_FLAGS | DIFF_FLAGS, "show": DIFF_FLAGS | {"--oneline"},
    "blame": {"-w", "-l", "-s", "--line-porcelain", "--porcelain"},
    "diff": DIFF_FLAGS | {"--cached", "--staged"},
    "status": {"-s", "-b", "-sb", "--short", "--branch", "--porcelain", "--porcelain=v1"},
    "ls-files": {"--stage", "-s", "--cached", "--modified", "--deleted"},
    "ls-tree": {"-r", "-l", "--name-only", "--long"},
    "rev-list": {"--count", "--parents", "--first-parent", "--merges", "--no-merges"},
    "rev-parse": {"--short", "--verify", "--abbrev-ref", "--show-toplevel", "--is-shallow-repository"},
    "grep": {"-n", "-i", "-F", "--fixed-strings", "--line-number", "-l"},
    "branch": {"--list", "--show-current"}, "tag": {"--list"},
    "describe": {"--tags", "--always", "--long"},
    "merge-base": {"--is-ancestor"},
    "cat-file": {"-p", "-s", "-t"},
    "shortlog": {"-s", "-n", "-e", "-sn", "-sne", "--summary", "--numbered"},
    "show-ref": {"--heads", "--tags", "--head", "--hash"},
}


def repo_path(value):
    value = value[:-1] if value.endswith("/") else value
    return (bool(re.fullmatch(r"[\w.,+@ /-]+", value)) and not value.startswith(("/", "-"))
            and all(p and p.lower() not in (".", "..", ".git") for p in value.split("/")))


def grep_args(args):
    args = list(args)
    while args and (re.fullmatch(r"-[rinFl]+", args[0]) or args[0] in FLAGS["grep"]):
        args.pop(0)
    if args[:1] == ["-e"]:
        args.pop(0)
    if not args or not re.fullmatch(r"[\w ./:'\\-]{1,256}", args[0]) or args[0].startswith("-"):
        return False
    args.pop(0)
    if args and re.fullmatch(REV, args[0]):
        args.pop(0)
    return not args or (args[0] == "--" and all(repo_path(p) for p in args[1:]))


class GitQueries:
    def __init__(self, turn_key, prepare, cleanup):
        self.prefix = '/usr/bin/git --no-pager -C "$HOME/.case-investigator-history-' + turn_key + '" '
        self.prepare = prepare
        self.cleanup = cleanup
        self.ready = False

    def ensure_ready(self):
        if not self.ready:
            self.prepare()
            self.ready = True

    def permits(self, command):
        if not command.startswith(self.prefix):
            return False
        tail = command[len(self.prefix):]
        # Reject shell expansion, redirection, chaining and substitutions before tokenization.
        if len(tail) > 4000 or not re.fullmatch(r"""[\w.,:/=%+@^~ '"-]+""", tail):
            return False
        try:
            args = shlex.split(tail)
        except ValueError:
            return False
        return self.permits_args(args)

    @staticmethod
    def permits_args(args):
        if not args or args[0] not in FLAGS:
            return False
        if args[0] == "grep":
            return grep_args(args[1:])
        op, args = args[0], iter(args[1:])
        for arg in args:
            if arg in FLAGS[op]:
                continue
            if arg == "--":
                return op in PATH_OPS and all(repo_path(p) for p in args)
            if op in HISTORY_OPS:
                if arg == "-n":
                    if not re.fullmatch(COUNT, next(args, "")):
                        return False
                    continue
                if re.fullmatch(r"(?:-n?|--max-count=)" + COUNT, arg):
                    continue
                if op == "log" and (arg == "--grep" or arg.startswith("--grep=")):
                    pattern = next(args, "") if arg == "--grep" else arg[7:]
                    if not re.fullmatch(r"[a-zA-Z0-9_ ./:-]+", pattern):
                        return False
                    continue
            if op in ("log", "show") and re.fullmatch(r"--(?:pretty|format)=(?:oneline|short|medium|full|fuller|(?:format:)?(?:%[HhPpsbBn]|%a[ndte]|[ ,.-])+)", arg):
                continue
            if op in ("log", "blame") and arg.startswith("-L"):
                lines = arg[2:] or next(args, "")
                numbers, sep, path = lines.partition(":")
                if not re.fullmatch(LINES, numbers) or (op == "log" and not repo_path(path)) or (op == "blame" and sep):
                    return False
                continue
            if op == "log" and arg.startswith("-S"):
                if not re.fullmatch(r"[\w .:/-]{1,256}", arg[2:] or next(args, "")):
                    return False
                continue
            if op == "blame" and repo_path(arg):
                continue
            if op in ("branch", "tag") and arg in ("--contains", "--merged") and re.fullmatch(REV, next(args, "")):
                continue
            if op in ("show", "cat-file") and ":" in arg:
                revision, path = arg.split(":", 1)
                if re.fullmatch(REV, revision) and repo_path(path):
                    continue
            if op == "log" and "/" in arg and repo_path(arg):
                continue
            if op in REVISION_OPS and re.fullmatch(RANGE, arg):
                continue
            return False
        return True
