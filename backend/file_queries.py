"""Case-scoped file queries. This module also runs standalone on the OpenCode host."""
import json
import os
import re
import resource
import shlex
import signal
import stat
import tempfile
import time
import subprocess
import sys
from contextlib import ExitStack
from pathlib import Path

FLAGS = {
    "diff": "ruqbBwi", "cmp": "s", "cat": "n", "grep": "Finc",
    "head": "", "tail": "", "wc": "lwcm", "sha256sum": "",
}
ASK_RULE = {"permission": "bash", "pattern": "/usr/bin/env *case-investigator-read-*/query*", "action": "ask"}
MAX_INPUT = 32 * 1024 * 1024
MAX_OUTPUT = 256 * 1024


def arguments(args, fixed_grep=True):
    if not args or args[0] not in FLAGS:
        raise ValueError("此指令不在唯讀檔案查詢範圍。")
    name, rest = args[0], list(args[1:])
    long_flags = {
        "diff": {"--recursive": "-r", "--unified": "-u", "--brief": "-q",
                 "--ignore-case": "-i", "--ignore-all-space": "-w"},
        "grep": {"--fixed-strings": "-F", "--line-number": "-n", "--ignore-case": "-i"},
        "wc": {"--lines": "-l", "--words": "-w", "--bytes": "-c"},
    }
    options = []
    while rest and rest[0].startswith("-"):
        flag = rest.pop(0)
        if flag == "--":
            break
        flag = long_flags.get(name, {}).get(flag, flag)
        if name in ("head", "tail") and re.fullmatch(r"-(?:n)?[0-9]{1,4}|--lines=[0-9]{1,4}", flag):
            options.extend(("-n", re.search(r"[0-9]+$", flag).group()))
            continue
        if name == "grep" and flag == "-e":
            break
        if ((name in ("head", "tail") and flag == "-n") or
                (name == "diff" and flag == "-U")) and rest and re.fullmatch(r"[0-9]{1,4}", rest[0]):
            options.extend((flag, rest.pop(0)))
        elif flag.startswith("-") and len(flag) > 1 and all(c in FLAGS[name] for c in flag[1:]):
            options.append(flag)
        else:
            raise ValueError("此參數不在唯讀檔案查詢範圍。")
    if name == "grep":
        if len(rest) < 2:
            raise ValueError("grep 需要固定字串和一個檔案。")
        if fixed_grep:
            options.append("-F")
        options.extend(("-e", rest.pop(0)))
    count = 2 if name in ("diff", "cmp") else 1
    maximum = 16 if name in ("grep", "wc") else count
    if not count <= len(rest) <= maximum or any(not p or p == "-" for p in rest):
        raise ValueError("檔案數量或路徑無效。")
    return name, options, rest


def shell_arguments(tail):
    if len(tail) > 4096 or not re.fullmatch(r"""[\w.,:/=+@% '"-]+""", tail):
        raise ValueError("請使用單一指令與明確的檔名。")
    return arguments(shlex.split(tail))


def scoped_path(name, scope):
    path = Path(scope["directory"]) / name
    if ".." in path.parts or not path.is_absolute() or path.anchor != "/":
        raise ValueError("檔案路徑超出案件範圍。")
    if path.parts[1:2] in (("dev",), ("proc",), ("sys",)):
        raise ValueError("只允許一般案件檔案。")
    for root in scope["roots"]:
        root = Path(root)
        if root != Path("/") and root in path.parents:
            relative = path.relative_to(root)
            if all(not part.startswith(".") for part in relative.parts):
                return path
    raise ValueError("只允許案件範圍內的非隱藏檔案。")


def open_input(path, stack):
    # Pin each path component before use, including ancestors of the granted root.
    fd = os.open("/", os.O_PATH | os.O_DIRECTORY)
    try:
        for component in path.parts[1:]:
            child = os.open(component, os.O_PATH | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
            if stat.S_ISLNK(os.fstat(fd).st_mode):
                raise ValueError("請使用已授權的實體路徑。")
        if os.readlink("/proc/self/fd/%d" % fd) != str(path):
            raise ValueError("檔案路徑已變更，請重新查詢。")
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_INPUT:
            raise ValueError("僅支援 32 MiB 以內、無硬連結的一般檔案。")
        return stack.enter_context(open("/proc/self/fd/%d" % fd, "rb"))
    finally:
        os.close(fd)


def copy_tree(path, dest, scope, budget, visible_only=False):
    # Scan via pinned descriptors and never hand a mutable shared tree to recursive diff.
    fd = os.open(path, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        if Path(os.readlink("/proc/self/fd/%d" % fd)) != path:
            raise ValueError("目錄已變更")
        dest.mkdir()
        with os.scandir("/proc/self/fd/%d" % fd) as entries:
            for entry in entries:
                budget[0] -= 1
                if budget[0] < 0 or time.monotonic() > budget[2]:
                    raise ValueError("目錄比對超過範圍，請指定較小的子目錄")
                if visible_only and entry.name.startswith("."):
                    continue
                child = scoped_path(path / entry.name, scope)
                if entry.is_dir(follow_symlinks=False):
                    copy_tree(child, dest / entry.name, scope, budget, visible_only)
                else:
                    with ExitStack() as stack:
                        stream = open_input(child, stack)
                        size = os.fstat(stream.fileno()).st_size
                        if size > budget[1]:
                            raise ValueError("目錄比對超過資料量限制")
                        data = stream.read(size + 1)
                        if len(data) != size:
                            raise ValueError("檔案在比對期間改變")
                        budget[1] -= size
                        target = dest / entry.name
                        target.write_bytes(data)
                        if visible_only:
                            info = os.fstat(stream.fileno())
                            os.chmod(target, info.st_mode & 0o777)
                            os.utime(target, ns=(info.st_atime_ns, info.st_mtime_ns))
    finally:
        os.close(fd)


def execute_pipeline(cmd, filters, stdin=None, fds=(), cwd="/", stage_fds=None):
    with ExitStack() as stack:
        processes = []
        try:
            for index, stage in enumerate([cmd] + filters):
                proc = subprocess.Popen(stage, stdin=stdin if stdin is not None else subprocess.DEVNULL,
                                        stdout=subprocess.PIPE, stderr=None, cwd=cwd, pass_fds=stage_fds[index] if stage_fds else fds,
                                        env={"LC_ALL": "C", "HOME": "/", "PATH": "/usr/bin:/bin",
                                             "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0"})
                processes.append(proc)
                if stdin and len(processes) > 1:
                    stdin.close()
                stdin = stack.enter_context(proc.stdout)
                fds = ()
            data = stdin.read(MAX_OUTPUT + 1)
            sys.stdout.buffer.write(data[:MAX_OUTPUT])
            if len(data) > MAX_OUTPUT:
                sys.stdout.buffer.write("\n[輸出已截短，請縮小查詢範圍]\n".encode())
                return 2
            codes = [proc.wait() for proc in processes]
            return next((c for c in codes if c > 1), codes[-1])
        finally:
            for proc in processes:
                if proc.poll() is None:
                    proc.kill()
                proc.wait()


def run(args, scope, filters=(), fixed_grep=True):
    name, options, names = arguments(args, fixed_grep)
    scope = dict(scope, directory=os.getcwd())
    with ExitStack() as stack:
        paths = [scoped_path(scoped_path(p, scope).resolve(strict=True), scope) for p in names]
        cmd = ["/usr/bin/" + name] + options
        if name == "diff" and any("r" in flag for flag in options) and all(p.is_dir() for p in paths):
            private = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=str(Path(__file__).parent))))
            budget = [2048, MAX_INPUT * 2, time.monotonic() + 15]
            for side, path in zip(("left", "right"), paths):
                copy_tree(path, private / side, scope, budget)
            return execute_pipeline(cmd + ["--", "left", "right"], list(filters), cwd=str(private))
        inputs = [open_input(p, stack) for p in paths]
        if name == "diff":
            for label in names:
                cmd.extend(("--label", label))
        fds = tuple(f.fileno() for f in inputs) if len(inputs) > 1 else ()
        cmd.extend(["--"] + ["/proc/self/fd/%d" % fd for fd in fds])
        if len(inputs) > 1 and name in ("grep", "wc"):
            for fd, label in zip(fds, names):
                print("/proc/self/fd/%d = %s" % (fd, label), flush=True)
        return execute_pipeline(cmd, list(filters), inputs[0], fds)


def request(encoded, scope):
    # -I omits the executable directory. Load only service-written companion modules.
    sys.path.insert(0, str(Path(__file__).parent))
    sys.modules["file_queries"] = sys.modules[__name__]
    from shell_queries import compile_query
    command = bytes.fromhex(encoded).decode("utf-8")
    kind, args, filters = compile_query(command, scope, os.getcwd())
    if kind.startswith("isolated-"):
        from query_sandbox import run_isolated
        def deadline(signum, frame):
            raise TimeoutError("案件查詢超過 30 秒。")
        signal.signal(signal.SIGALRM, deadline)
        signal.alarm(30)
        resource.setrlimit(resource.RLIMIT_AS, (512 * 1024 * 1024,) * 2)
        with ExitStack() as stack:
            return run_isolated(args, scope, stack)
    if kind == "file":
        return run(args, scope, filters, fixed_grep=False)
    history = Path.home() / (".case-investigator-history-" + scope["history"])
    if kind == "history-list":
        return execute_pipeline(["/usr/bin/ls", "-la", "--", str(history)], [])
    return execute_pipeline(["/usr/bin/git", "--no-pager", "-C", str(history)] + args, filters)


if __name__ == "__main__":
    try:
        resource.setrlimit(resource.RLIMIT_CPU, (10, 10))
        with open(str(Path(__file__).with_name("scope.json"))) as stream:
            scope = json.load(stream)
        if len(sys.argv) == 3 and sys.argv[1] == "request":
            sys.exit(request(sys.argv[2], scope))
        if sys.argv[1:] == ["prepare-history"] and scope.get("history"):
            print(Path.home() / (".case-investigator-history-" + scope["history"]))
            sys.exit(0)
        sys.exit(run(sys.argv[1:], scope))
    except (OSError, ValueError, RuntimeError) as error:
        sys.exit(str(error))
