"""Run option-rich queries in a read-only filesystem view on the OpenCode host."""
import ctypes
import errno
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time

if __package__:
    from .file_queries import MAX_INPUT, copy_tree, execute_pipeline, open_input, scoped_path
else:
    from file_queries import MAX_INPUT, copy_tree, execute_pipeline, open_input, scoped_path


# Only an installed system executable is ever inspected by ldd. The jail gets
# its linked libraries, not the host /usr, /etc, /home or proc filesystem.
def runtime_mounts(binary):
    output = subprocess.check_output(["/usr/bin/ldd", binary], universal_newlines=True,
                                     env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"})
    paths = re.findall(r"(?:^\s*|=> )(/\S+) \(", output, re.M)
    if not paths or "not found" in output:
        raise ValueError("找不到唯讀查詢工具所需的系統函式庫。")
    return [arg for path in paths for arg in ("--ro-bind", path, path)]


def syscall_filter(stream):
    # libseccomp resolves the host ABI, including the older RHEL 8 kernel.
    lib = ctypes.CDLL("libseccomp.so.2")
    lib.seccomp_init.argtypes = [ctypes.c_uint32]
    lib.seccomp_init.restype = ctypes.c_void_p
    lib.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
    lib.seccomp_rule_add.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.c_uint]
    lib.seccomp_export_bpf.argtypes = [ctypes.c_void_p, ctypes.c_int]
    lib.seccomp_release.argtypes = [ctypes.c_void_p]
    ctx = lib.seccomp_init(0x00050000 | errno.EPERM)
    if not ctx:
        raise ValueError("無法建立唯讀查詢的系統呼叫限制。")
    try:
        names = """
        read write readv writev pread64 close close_range fstat newfstatat stat lstat statx
        statfs fstatfs open openat access faccessat faccessat2 getdents getdents64 lseek
        readlink readlinkat mmap mprotect munmap mremap madvise brk arch_prctl
        set_tid_address set_robust_list rseq futex rt_sigaction rt_sigprocmask rt_sigreturn
        sigaltstack getrandom getcwd chdir fchdir fcntl ioctl dup dup2 dup3 poll ppoll
        select pselect6 clock_gettime gettimeofday time getpid getppid gettid getuid
        geteuid getgid getegid getgroups uname sysinfo getrlimit prlimit64 getrusage
        wait4 waitid sched_getaffinity sched_yield getcpu execve exit exit_group
        """
        for name in names.split():
            nr = lib.seccomp_syscall_resolve_name(name.encode())
            if nr >= 0 and lib.seccomp_rule_add(ctx, 0x7fff0000, nr, 0):
                raise ValueError("無法設定唯讀查詢的系統呼叫限制。")
        if lib.seccomp_export_bpf(ctx, stream.fileno()):
            raise ValueError("無法匯出唯讀查詢的系統呼叫限制。")
        stream.seek(0)
    finally:
        lib.seccomp_release(ctx)


def run_isolated(stages, scope, stack):
    if not os.access("/usr/bin/bwrap", os.X_OK):
        raise ValueError("此查詢需要在 OpenCode 執行主機安裝 bubblewrap。")
    private = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=str(Path(__file__).parent))))
    scope = dict(scope, directory=os.getcwd())
    commands = []
    descriptors = []
    budget = [2048, MAX_INPUT * 2, time.monotonic() + 15]
    for stage in stages:
        name, *args = stage
        policy = stack.enter_context(tempfile.TemporaryFile())
        syscall_filter(policy)
        stage_fds = [policy.fileno()]
        descriptors.append(stage_fds)
        binary = "/usr/bin/" + name
        cwd = "/work" if name == "git" else "/case" + scope["directory"]
        wrapper = ["/usr/bin/bwrap", "--unshare-user", "--unshare-pid", "--unshare-uts", "--unshare-ipc",
                   "--new-session", "--die-with-parent", "--cap-drop", "ALL", "--seccomp", str(policy.fileno()),
                   "--dir", "/work", "--dev-bind", "/dev/null", "/dev/null", "--ro-bind", binary, binary] + runtime_mounts(binary)
        if name == "git":
            history = Path.home() / (".case-investigator-history-" + scope["history"])
            wrapper += ["--ro-bind", str(history), "/work", "--setenv", "GIT_OPTIONAL_LOCKS", "0",
                        "--setenv", "GIT_CONFIG_GLOBAL", "/dev/null", "--setenv", "GIT_ALLOW_PROTOCOL", ""]
            args = ["--no-pager", "-c", "grep.threads=1", "-c", "core.hooksPath=/dev/null"] + args
        else:
            wrapper += ["--dir", cwd]
            # Only explicit, case-authorized operands are projected. Never mount a live
            # shared directory: hardlinks and symlinks must pass the normal input checks.
            mapped = {}
            operands = list(enumerate(args))
            # ls defaults to the current directory.
            # An explicit directory takes precedence when utilities receive one.
            recursive_grep = name == "grep" and any(
                arg in ("--recursive", "--dereference-recursive") or re.fullmatch(r"-[a-zA-Z]*[rR][a-zA-Z]*", arg)
                for arg in args)
            if name == "ls" or (recursive_grep and not commands):
                if not any(not arg.startswith("-") and (Path(scope["directory"]) / arg).exists() for arg in args):
                    operands.append((None, "."))
            for i, word in operands:
                option, sep, value = word.partition("=") if word.startswith("--") else ("", "", word)
                if not value or value.startswith("-") or (option and not sep):
                    continue
                candidate = Path(scope["directory"]) / value
                if str(candidate) in scope["roots"]:
                    path = candidate
                else:
                    try:
                        path = scoped_path(value, scope)
                    except ValueError:
                        continue
                if not path.exists():
                    continue
                if path not in mapped:
                    resolved = path.resolve(strict=True)
                    actual = resolved if str(resolved) in scope["roots"] else scoped_path(resolved, scope)
                    if actual.is_dir():
                        dest = private / ("%d-%d" % (len(commands), len(mapped)))
                        copy_tree(actual, dest, scope, budget, visible_only=True)
                    else:
                        pinned = open_input(actual, stack)
                        fd = pinned.fileno()
                        budget[1] -= os.fstat(fd).st_size
                        if budget[1] < 0:
                            raise ValueError("查詢檔案超出資料量限制。")
                        stage_fds.append(fd)
                        dest = "/proc/self/fd/%d" % fd
                    target = "/case" + str(path)
                    wrapper += ["--ro-bind", str(dest), target]
                    mapped[path] = target
                if os.path.isabs(value):
                    args[i] = option + sep + mapped[path]
        commands.append(wrapper + ["--remount-ro", "/", "--chdir", cwd, "--", binary] + args)
    return execute_pipeline(commands[0], commands[1:], stage_fds=descriptors)
