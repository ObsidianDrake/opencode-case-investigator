"""Collect bounded text evidence without executing anything from a case."""
import base64
import json
import logging
import os
import re
import socket
import uuid
import shutil
import stat
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path

class WorkspaceError(Exception):
    def __init__(self, code, description, log_reason=None):
        super().__init__(description)
        self.code = code
        self.description = description
        self.log_reason = log_reason


REPOSITORY = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*/[A-Za-z0-9_-][A-Za-z0-9_.-]*")


TEMP_NAME = re.compile(r"case-investigator-[0-9a-f]{32}")
MIN_FREE = 1024 ** 3


def run_evidence(raw):
    if not raw or not Path(raw).is_absolute():
        raise WorkspaceError(400, "請提供程式執行位置的絕對路徑。")
    try:
        folder = Path(raw).resolve(strict=True)
        return folder, log_context(folder)
    except PermissionError:
        raise WorkspaceError(403, "權限不足：查案服務帳號無法讀取或進入程式執行位置，請確認資料夾權限後再送出。") from None
    except (FileNotFoundError, NotADirectoryError):
        raise WorkspaceError(400, "程式執行位置不存在或不是資料夾，請確認路徑後再送出。") from None
    except (OSError, RuntimeError, ValueError):
        raise WorkspaceError(400, "無法存取程式執行位置，請確認資料夾路徑與權限。") from None


@contextmanager
def run_directory(folder):
    # Anchor reads to the open directory and reject links and special files.
    fd = os.open(folder, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        if Path(os.readlink("/proc/self/fd/%d" % fd)) != folder:
            raise WorkspaceError(400, "執行位置已變更，請重新選取。")
        # Looking up "." also checks search (execute) access on an empty directory.
        os.stat(".", dir_fd=fd)
        if not os.access(folder, os.R_OK | os.X_OK):
            raise WorkspaceError(403, "查案服務帳號無法讀取或進入程式執行位置，請確認資料夾權限。")
        yield fd
    finally:
        os.close(fd)


def run_folder_error(raw):
    if not raw or not Path(raw).is_absolute():
        return "案件沒有有效的原始執行路徑，請重新建立案件。"
    try:
        with run_directory(Path(raw)) as fd, os.scandir(fd) as entries:
            # Check listing access without reading logs again.
            next(entries, None)
    except FileNotFoundError:
        return "找不到原始執行目錄，可能已被刪除或移動。"
    except NotADirectoryError:
        return "原始執行路徑已不再指向可用的資料夾。"
    except PermissionError:
        return "查案服務帳號沒有讀取或進入原始執行目錄的權限。"
    except WorkspaceError as error:
        return error.description
    except (OSError, ValueError):
        return "無法存取原始執行目錄，請確認路徑與掛載狀態。"
    return None


def log_context(folder):
    pieces = []
    with run_directory(folder) as fd:
        with os.scandir("/proc/self/fd/%d" % fd) as entries:
            for entry in entries:
                if not entry.name.lower().endswith((".log", ".err", ".out")):
                    continue
                if not entry.is_file(follow_symlinks=False):
                    continue
                try:
                    with os.fdopen(os.open(entry.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd), "rb") as stream:
                        info = os.fstat(stream.fileno())
                        if not stat.S_ISREG(info.st_mode):
                            continue
                        stream.seek(max(0, info.st_size - 6000))
                        pieces.append(entry.name + "\n" + stream.read(6000).decode(errors="replace"))
                except OSError:
                    continue
                if len(pieces) == 6:
                    break
    return "\n".join(pieces)


def git(directory, *args, credential=None, pass_fds=()):
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    if credential:
        env["CASE_GIT_PASSWORD"] = credential
    try:
        return subprocess.run(["git", *args], cwd=directory, check=True,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              timeout=90, env=env, pass_fds=pass_fds).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        operation = "clone" if "clone" in args else args[0]
        logging.getLogger(__name__).error("Git %s failed: %s exit=%s", operation, type(exc).__name__,
                                          getattr(exc, "returncode", "-"))
        raise WorkspaceError(503, "無法同步或讀取來源版本，請確認 repository 和服務帳號權限。", "git_failed")


@contextmanager
def directory_handle(path):
    fd = os.open(path, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        yield Path("/proc/self/fd") / str(fd)
    finally:
        os.close(fd)


def group_mode(path, gid, mode):
    info = path.stat()
    if info.st_gid == gid and stat.S_IMODE(info.st_mode) == mode:
        return
    if info.st_uid != os.geteuid():
        raise PermissionError("Cannot change permissions on another user's workspace entry")
    if info.st_gid != gid:
        os.chown(path, -1, gid)
    path.chmod(mode)


def publish_workspace(handle):
    # The new case is still 0700. Finish Git operations and set descendants'
    # permissions before making the case itself accessible to the run group.
    gid = handle.stat().st_gid

    def propagate(error):
        raise error

    for directory, _, files in os.walk(handle, topdown=False, onerror=propagate):
        for name in files:
            path = Path(directory) / name
            info = path.lstat()
            if stat.S_ISREG(info.st_mode):
                if info.st_nlink != 1:
                    raise WorkspaceError(403, "案件目錄包含硬連結，無法安全設定群組權限。")
                group_mode(path, gid, 0o770 if info.st_mode & stat.S_IXUSR else 0o660)
        group_mode(Path(directory), gid, 0o770)


def temp_workspace(path, root):
    return root is not None and path.parent == Path(root) and bool(TEMP_NAME.fullmatch(path.name))


def is_case_workspace(path):
    return path.parent.name == ".opencode-tmp" and path.name.startswith("case-")


@contextmanager
def workspace_handle(path, root):
    # Keep filesystem writes anchored even if someone renames a shared parent.
    with directory_handle(path) as handle:
        info = handle.stat()
        shared = temp_workspace(path, root) or (is_case_workspace(path) and info.st_gid == path.parent.stat().st_gid)
        if (info.st_uid != os.geteuid() or handle.resolve() != path
                or info.st_mode & (0o002 if shared else 0o022)):
            raise WorkspaceError(403, "案件目錄已變更，請確認路徑與權限。")
        yield handle


def checked_root(workspace_root):
    parent = Path(workspace_root)
    try:
        mode = parent.lstat().st_mode
        if (not stat.S_ISDIR(mode) or parent.resolve(strict=True) != parent
                or (mode & 0o022 and not mode & stat.S_ISVTX)):
            raise WorkspaceError(503, f"workspace_root 必須是實體目錄，群組或其他人可寫時須設 sticky bit：{parent}")
    except (OSError, RuntimeError) as error:
        raise WorkspaceError(503, f"{socket.gethostname()} 無法存取 workspace_root：{parent}") from error
    return parent


def allocate_workspace(workspace_root):
    parent = checked_root(workspace_root)
    try:
        if shutil.disk_usage(parent).free < MIN_FREE:
            raise WorkspaceError(503, f"workspace_root 可用空間少於 1 GiB：{parent}")
        # Publish only after placing a marker so concurrent sweeps skip us.
        staging = Path(tempfile.mkdtemp(prefix=".case-creating-", dir=parent))
        try:
            (staging / ".workspace").touch()
            workspace = parent / ("case-investigator-" + uuid.uuid4().hex)
            staging.rename(workspace)
            # Only a successful allocation triggers a sweep on this disk.
            try:
                with os.scandir(parent) as siblings:
                    for sibling in siblings:
                        if sibling.name == workspace.name or not TEMP_NAME.fullmatch(sibling.name):
                            continue
                        try:
                            info = sibling.stat(follow_symlinks=False)
                            if stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid():
                                os.rmdir(sibling.path)
                        except OSError:
                            pass  # Includes non-empty and concurrently removed directories.
            except OSError:
                pass  # Sweeping is optional on write-only scratch mounts.
            return workspace
        finally:
            if staging.exists():
                shutil.rmtree(staging)
    except OSError as error:
        raise WorkspaceError(503, f"{socket.gethostname()} 無法在 workspace_root 建立案件目錄：{parent} ({error.strerror})") from error


@contextmanager
def case_workspace(workspace_root):
    workspace = allocate_workspace(workspace_root)
    with workspace_handle(workspace, workspace_root) as handle:
        try:
            yield workspace, handle
        except Exception:
            if workspace.samefile(handle):
                shutil.rmtree(workspace)
            raise


def git_auth_options(url, token):
    options = []
    if token:
        if not url.startswith(("https://", "http://")):
            raise WorkspaceError(400, "使用 Gitea token 時，gitea.url 必須是 HTTP 或 HTTPS 網址。")
        # Git calls helpers with get/store/erase. Only answer get, and scope it to this URL.
        helper = """!f() { if test "$1" = get; then printf '%s\\n' 'username=oauth2' "password=$CASE_GIT_PASSWORD"; fi; }; f"""
        options = ["-c", "credential.helper=", "-c", "credential." + url + ".helper=" + helper,
                   "-c", "http.followRedirects=false"]
    return options


def history_workspace(key, *, base=None, repo=None, revision=None, token=None):
    # HOME is shared between the site worker and OpenCode even on distinct LSF hosts.
    if not re.fullmatch(r"[0-9a-f]{32}", key):
        raise WorkspaceError(400, "Git 查詢目錄識別碼無效。")
    folder = Path.home() / (".case-investigator-history-" + key)
    if base is None:
        if folder.exists():
            shutil.rmtree(folder)
        return
    if not REPOSITORY.fullmatch(repo) or not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", revision):
        raise WorkspaceError(400, "案件未保存有效的 Git repository 或 commit。")
    url = base.rstrip("/") + "/" + repo + ".git"
    folder.mkdir(mode=0o700)
    try:
        git(folder, "init", "--quiet")
        git(folder, *git_auth_options(url, token), "fetch", "--no-tags", "--depth=50",
            "--", url, revision, credential=token)
        git(folder, "-c", "core.hooksPath=/dev/null", "checkout", "--detach", revision)
    except BaseException:
        shutil.rmtree(folder)
        raise


def source_context(state, base, mapping, filename, workspace, *, token=None, revision=None):
    repo, branch, entry = mapping
    checkout = workspace / "source"
    url = base + "/" + repo + ".git"
    options = git_auth_options(url, token)
    # Start credentialed Git in trusted service state, outside the submitted run tree.
    fd = os.open(workspace, os.O_DIRECTORY)
    try:
        destination = "/proc/self/fd/%d/source" % fd
        git(state, *options, "clone", "--no-local", "--depth=50", "--single-branch", "--branch", branch,
            "--no-checkout", "--", url, destination, credential=token, pass_fds=(fd,))
    finally:
        os.close(fd)
    if revision:
        if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", revision):
            raise WorkspaceError(400, "無效的案件版本。")
        git(checkout, *options, "fetch", "--depth=50", "--", url, revision, credential=token)
    commit = revision or git(checkout, "rev-parse", "HEAD").decode().strip()
    git(checkout, "-c", "core.hooksPath=/dev/null", "checkout", "--detach", commit)
    if not entry:
        paths = git(checkout, "ls-tree", "-rz", "--name-only", commit).decode(errors="replace").split("\0")
        matches = [p for p in paths if Path(p).name == filename]
        if len(matches) == 1:
            entry = matches[0]
    if not entry:
        return commit, "無法唯一定位程式原始碼，請管理員設定入口檔。"
    spec = commit + ":" + entry
    if git(checkout, "cat-file", "-t", spec).strip() != b"blob" or int(git(checkout, "cat-file", "-s", spec)) > 2000000:
        raise WorkspaceError(400, "入口檔必須是小於 2 MB 的檔案。")
    return commit, entry + "\n" + git(checkout, "cat-file", "blob", spec)[:32000].decode(errors="replace")


def inspect_program(raw):
    path = Path(raw)
    if not path.is_absolute():
        raise WorkspaceError(400, "程式路徑必須是包含檔名的絕對路徑。")
    try:
        if not stat.S_ISREG(os.stat(raw).st_mode):
            raise WorkspaceError(400, f"程式路徑必須指向一般檔案：{raw}")
        return [str(path.parent.resolve(strict=True)), str(path.resolve(strict=True).parent)]
    except (FileNotFoundError, NotADirectoryError):
        raise WorkspaceError(400, f"找不到程式檔案，請確認完整路徑：{raw}") from None
    except (OSError, RuntimeError, ValueError):
        raise WorkspaceError(400, f"服務無法確認程式檔案，請檢查路徑與存取權限：{raw}") from None


def image_name(message_id, position, extension):
    # Position zero denotes a legacy attachment referenced by an existing session.
    suffix = "-%03d" % position if position else ""
    return "message-%d%s.%s" % (message_id, suffix, extension)


def write_image(workspace, message_id, image, workspace_root=None, position=0):
    header, encoded = image.split(",", 1)
    extension = {"data:image/png;base64": "png", "data:image/jpeg;base64": "jpg"}[header]
    workspace = Path(workspace)
    if workspace_root is not None and not temp_workspace(workspace, workspace_root):
        raise WorkspaceError(403, "附件目錄不屬於此站點。")
    with workspace_handle(workspace, workspace_root) as handle:
        shared = temp_workspace(workspace, workspace_root) or is_case_workspace(workspace)
        gid = handle.stat().st_gid
        if is_case_workspace(workspace):
            # Cases created before group sharing may still have 0700 ancestors.
            with directory_handle(workspace.parent) as parent:
                if parent.resolve() != workspace.parent or not (parent / workspace.name).samefile(handle):
                    raise WorkspaceError(403, "案件目錄已變更，請確認路徑與權限。")
                gid = workspace.parent.parent.stat().st_gid
                group_mode(parent, gid, 0o770)
                group_mode(handle, gid, 0o770)
        directory = handle / "attachments"
        directory.mkdir(exist_ok=True, mode=0o700)
        with directory_handle(directory) as anchor:
            if shared:
                group_mode(anchor, gid, 0o770)
            name = image_name(message_id, position, extension)
            with tempfile.NamedTemporaryFile(dir=anchor, delete=False) as stream:
                temporary = Path(stream.name)
                try:
                    stream.write(base64.b64decode(encoded, validate=True))
                    stream.flush()
                    if shared:
                        if os.fstat(stream.fileno()).st_gid != gid:
                            os.fchown(stream.fileno(), -1, gid)
                        os.fchmod(stream.fileno(), 0o660)
                    temporary.replace(anchor / name)
                finally:
                    if temporary.exists():
                        temporary.unlink()
    return str(Path(workspace) / "attachments" / name)


@contextmanager
def prepare(workspace_root, state, base, mapping, filename, token):
    with case_workspace(workspace_root) as (workspace, handle):
        revision, source = ("", "")
        if mapping[0]:
            revision, source = source_context(state, base, mapping, filename, handle, token=token)
        publish_workspace(handle)
        yield dict(workspace=str(workspace), revision=revision, source=source)


def prepare_turn(workspace, state, base, mapping, filename, token, revision, image_ids, workspace_root):
    root = checked_root(workspace_root)
    path = Path(workspace)
    rebuild = not temp_workspace(path, root) or not path.is_dir() or not any(path.iterdir())
    if rebuild:
        path = allocate_workspace(root)
    result = dict(workspace=str(path), revision="", source="", missing_images=[])
    with workspace_handle(path, root) as handle:
        if mapping[0]:
            # Clone privately before replacing source; never fetch with credentials
            # from a checkout whose local git configuration an agent could change.
            with tempfile.TemporaryDirectory(dir=handle) as stage:
                staged = Path(stage)
                rev, source = source_context(state, base, mapping, filename, staged,
                                             token=token, revision=revision)
                checkout = handle / "source"
                if (staged / "source").exists():
                    publish_workspace(staged / "source")
                    old = staged / "previous"
                    if checkout.exists() or checkout.is_symlink():
                        checkout.rename(old)
                    try:
                        (staged / "source").rename(checkout)
                    except OSError:
                        if old.exists():
                            old.rename(checkout)
                        raise
                result.update(revision=rev, source=source)
        if rebuild:
            group_mode(handle, handle.stat().st_gid, 0o770)
        for mid, position in image_ids:
            if not any((handle / "attachments" / image_name(mid, position, ext)).is_file()
                       for ext in ("png", "jpg")):
                result["missing_images"].append((mid, position))
    return result


def file_query_workspace(key, scope=None, source=None, modules=None):
    if not re.fullmatch(r"[0-9a-f]{32}", key):
        raise WorkspaceError(400, "案件檔案查詢識別碼無效。")
    folder = Path.home() / (".case-investigator-read-" + key)
    if scope is None:
        if folder.exists():
            shutil.rmtree(folder)
        return
    # This private directory is shared by the site's worker and OpenCode hosts.
    folder.mkdir(mode=0o700)
    try:
        python = next((p for p in ("/usr/bin/python3", "/usr/libexec/platform-python")
                       if os.access(p, os.X_OK)), None)
        if not python:
            raise WorkspaceError(503, "案件檔案查詢需要站點的系統 Python 3。")
        (folder / "scope.json").write_text(json.dumps(scope))
        for name in ("git_queries.py", "shell_queries.py", "query_sandbox.py"):
            if modules:
                (folder / name).write_text(modules[name], encoding="utf-8")
        script = folder / "query"
        script.write_text("#!" + python + " -I\n" + source, encoding="utf-8")
        script.chmod(0o700)
    except BaseException:
        shutil.rmtree(folder)
        raise


def workspace_operation(operation, args):
    if operation == "run_folder_error":
        return run_folder_error(args["folder"])
    if operation == "inspect":
        folder, logs = run_evidence(args["folder"])
        if args["program_path"]:
            inspect_program(args["program_path"])
        return dict(folder=str(folder), logs=logs)
    if operation == "prepare":
        # Credentialed git starts outside any user-provided run tree.
        with prepare(state="/", **args) as result:
            return result
    if operation == "turn_workspace":
        return prepare_turn(state="/", **args)
    if operation == "file_query_workspace":
        return file_query_workspace(**args)
    if operation == "history_workspace":
        return history_workspace(**args)
    if operation == "image":
        return write_image(**args)
    if operation == "program":
        return inspect_program(args["path"])
    if operation == "discard":
        workspace = Path(args["workspace"])
        root = checked_root(args["workspace_root"])
        if not temp_workspace(workspace, root):
            raise WorkspaceError(400, "案件目錄不正確。")
        with directory_handle(workspace.parent) as parent, workspace_handle(workspace, root) as handle:
            child = parent / workspace.name
            if child.samefile(handle):
                shutil.rmtree(child)
        return None
    raise WorkspaceError(400, "未知的檔案操作。")


def run_request(request):
    os.umask(0o077)
    try:
        reply = {"result": workspace_operation(request["operation"], request["args"])}
    except WorkspaceError as error:
        reply = {"status": error.code, "error": error.description}
        if error.log_reason:
            reply["reason"] = error.log_reason
    except Exception as error:
        reply = {"status": 503, "error": "遠端主機無法完成檔案操作。", "reason": "remote_workspace_failed",
                 "error_type": type(error).__name__, "errno": getattr(error, "errno", None)}
    print(json.dumps(reply))
