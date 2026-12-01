"""Compile literal tcsh query syntax into argument vectors. Never evaluate shell text."""
import re

from file_queries import arguments, scoped_path
from git_queries import GitQueries, REV, repo_path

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
            if not groups[-1] or len(groups) >= 5:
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
    filters = [output_filter(a) for a in parts[2::2]]
    first = parts[0]
    name, args = tool(first), first[1:]
    if name == "git" and history:
        if args[:1] == ["--no-pager"]:
            args = args[1:]
        if args[:1] == ["-C"]:
            if len(args) < 2 or args[1] not in ("@case-history", source):
                raise ValueError("僅支援案件版本")
            args = args[2:]
        # Interpret the common show -L N,M:HEAD:file spelling as a blob slice.
        if len(args) == 3 and args[:2] == ["show", "-L"]:
            match = re.fullmatch(r"([1-9][0-9]{0,6},[1-9][0-9]{0,6}):(" + REV + r"):(.+)", args[2])
            if match and repo_path(match[3]):
                args = ["show", match[2] + ":" + match[3]]
                filters.insert(0, ["/usr/bin/sed", "-n", match[1] + "p"])
        if not GitQueries.permits_args(args):
            raise ValueError("不支援的 Git 查詢")
        return "git", args, filters
    args = [name] + args
    _, _, paths = arguments(args)
    for path in paths:
        scoped_path(path, dict(scope, directory=cwd))
    return "file", args, filters
