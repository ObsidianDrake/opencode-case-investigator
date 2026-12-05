"""Compile literal tcsh query syntax into argument vectors. Never evaluate shell text."""
import re

# On investigation hosts these modules are installed beside the standalone runner.
if __package__:
    from .file_queries import FLAGS as FILE_COMMANDS, arguments, scoped_path
    from .git_queries import FLAGS as GIT_COMMANDS, GitQueries, REV, repo_path
else:
    from file_queries import FLAGS as FILE_COMMANDS, arguments, scoped_path
    from git_queries import FLAGS as GIT_COMMANDS, GitQueries, REV, repo_path

TOKEN = re.compile(r"""[ \t]+|&&|\||'([^'\n\r]*)'|"([^"\n\r$!`]+)"|([\w./:@%+,=^~-]+)""")
NUMBER = r"[0-9]{1,5}"


def stages(command):
    if not command or len(command.encode()) > 4096:
        raise ValueError("指令長度無效")
    groups = [[]]
    pos = 0
    while pos < len(command):
        token = TOKEN.match(command, pos)
        if not token:
            raise ValueError("不支援此 shell 語法")
        pos = token.end()
        value = token.group()
        if value.isspace():
            continue
        if value in ("|", "&&"):
            if not groups[-1] or len(groups) >= 15:
                raise ValueError("無效的管線")
            groups.extend([value, []])
        else:
            word = next(x for x in token.groups() if x is not None)
            if groups[-1] and command[token.start()-1] not in " \t":
                groups[-1][-1] += word
            else:
                groups[-1].append(word)
    if not groups[-1]:
        raise ValueError("缺少指令")
    return groups


def tool(args):
    return re.sub(r"^/(?:usr/)?bin/", "", args[0])


def output_filter(args):
    op, flags = tool(args), args[1:]
    if op == "head":
        _, options, _ = arguments(["head"] + flags + ["stdin"])
        return ["/usr/bin/head"] + options
    if op == "sed" and len(flags) == 2 and flags[0] == "-n" and re.fullmatch(NUMBER + "(?:," + NUMBER + ")?p", flags[1]):
        return ["/usr/bin/sed"] + flags
    if op == "grep" and flags and all(re.fullmatch(r"-[inF]+|-[ABC][0-9]{1,2}", f) for f in flags[:-1]):
        if 0 < len(flags[-1]) <= 256:
            return ["/usr/bin/grep"] + flags[:-1] + ["-e", flags[-1]]
    raise ValueError("不支援的輸出篩選")


# Options which explicitly ask for mutation, a subprocess, an indirect host
# input, or an unbounded wait. Unknown formatting/search options are handled
# by the utility inside the read-only sandbox, including short option bundles.
RISK_OPTIONS = {
    "git": ("--output", "--ext-diff", "--textconv", "--filters", "--no-index",
            "--open-files-in-pager", "--contents", "--pathspec-from-file", "--exec",
            "--show-signature", "--use-mailmap-file", "--recurse-submodules"),
    "diff": ("--paginate",),
    "wc": ("--files0-from",),
    "sha256sum": ("--check",),
    "tail": ("--follow", "--retry", "--pid"),
}
RISK_SHORT = {"diff": "l", "sha256sum": "c", "tail": "fF"}


def isolated_query(parts, scope, cwd):
    stages = []
    for index, argv in enumerate(parts[::2]):
        name, args = tool(argv), argv[1:]
        if name == "git":
            if index or not scope.get("history") or not args or args[0] not in GIT_COMMANDS:
                raise ValueError("僅允許案件 Git 唯讀子命令")
            if args[0] in ("branch", "tag") and not GitQueries.permits_args(args):
                if len(args) < 2 or not args[1].startswith("-"):
                    raise ValueError("分支與標籤僅允許查詢")
                mutators = ("--delete", "--move", "--copy", "--edit-description", "--set-upstream-to",
                            "--unset-upstream", "--create-reflog", "--sign", "--annotate", "--force")
                if any(a.split("=")[0] in mutators or re.fullmatch(r"-[dDmMcCfas]+", a) for a in args[1:]
                       if a != "-a" or args[0] != "branch"):
                    raise ValueError("分支與標籤僅允許查詢")
                args = [args[0], "--list"] + args[1:]
        elif name not in FILE_COMMANDS and name != "ls":
            if index and name == "sed":
                stages.append(["sed"] + output_filter(argv)[1:])
                continue
            raise ValueError("不支援的查詢工具")
        checking_options = True
        for arg in args:
            if arg == "--":
                checking_options = False
            option, sep, value = arg.partition("=")
            if checking_options and option.startswith("--") and len(option) > 2:
                if any(risk.startswith(option) for risk in RISK_OPTIONS.get(name, ())):
                    raise ValueError("此選項會牽涉額外檔案、外部程式或持續監聽")
            elif checking_options and re.fullmatch(r"-[A-Za-z]+", option) and any(ch in option[1:] for ch in RISK_SHORT.get(name, "")):
                raise ValueError("此選項不適用於唯讀查詢")
            operand = value if sep and option.startswith("-") else arg
            if ".." in operand.split("/"):
                raise ValueError("路徑超出案件範圍")
            if operand.startswith("/"):
                if name == "git":
                    raise ValueError("Git 路徑需相對於案件快照")
                scoped_path(operand, dict(scope, directory=cwd), allow_root=name == "grep")
        stages.append([name] + args)
    return ("isolated-git" if stages[0][0] == "git" else "isolated-file"), stages, []


def compile_query(command, scope, cwd):
    history = scope.get("history")
    # Only expand the single history directory issued by this turn.
    if history:
        alias = '"$HOME/.case-investigator-history-' + history + '"'
        listing = (r"\s*(?:/(?:usr/)?bin/)?ls\s+-(?:la|al)\s+" + re.escape(alias)
                   + r'(?:\s+2>/dev/null\s*\|\|\s*echo\s+"Directory not found")?\s*')
        if re.fullmatch(listing, command):
            return "history-list", [], []
        command = command.replace(alias, "'@case-history'")
    parts = stages(command)
    source = scope.get("source")
    if len(parts) >= 3 and parts[1] == "&&":
        if parts[0][:1] != ["cd"] or len(parts[0]) != 2 or parts[0][1] != source or tool(parts[2]) != "git":
            raise ValueError("僅允許切至本案原始碼後查詢 Git")
        cwd = source
        parts = parts[2:]
    if any(link != "|" for link in parts[1::2]):
        raise ValueError("不支援串接指令")
    first = parts[0]
    name, args = tool(first), first[1:]
    if name == "git" and history:
        while args and args[0] in ("--no-pager", "-P", "-C"):
            if args[0] != "-C":
                args = args[1:]
                continue
            if len(args) < 2 or args[1] not in ("@case-history", source):
                raise ValueError("僅支援案件版本")
            args = args[2:]
        parts[0] = ["git"] + args
    try:
        filters = [output_filter(a) for a in parts[2::2]]
    except ValueError:
        return isolated_query(parts, scope, cwd)
    if name == "git" and history:
        # Interpret the common show -L N,M:HEAD:file spelling as a blob slice.
        if len(args) == 3 and args[:2] == ["show", "-L"]:
            match = re.fullmatch(r"([1-9][0-9]{0,6},[1-9][0-9]{0,6}):(" + REV + r"):(.+)", args[2])
            if match and repo_path(match[3]):
                args = ["show", match[2] + ":" + match[3]]
                filters.insert(0, ["/usr/bin/sed", "-n", match[1] + "p"])
        if not GitQueries.permits_args(args):
            return isolated_query(parts, scope, cwd)
        return "git", args, filters
    args = [name] + args
    try:
        _, _, paths = arguments(args)
    except ValueError:
        if name in ("file", "find"):
            raise
        return isolated_query(parts, scope, cwd)
    for path in paths:
        scoped_path(path, dict(scope, directory=cwd), allow_root=name in ("file", "find"), command=name)
    return "file", args, filters
