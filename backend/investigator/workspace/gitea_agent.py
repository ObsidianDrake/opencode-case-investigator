"""Authorize a single pending OpenCode tool call against its active case and turn."""

import logging
import re
from urllib.parse import quote, urlencode

from werkzeug.exceptions import HTTPException

from .evidence import REPOSITORY, WorkspaceError
from .file_queries import shell_arguments, scoped_path
from .shell_queries import compile_query

logger = logging.getLogger(__name__)

# tcsh on the OpenCode host expands the variable when it launches curl.
CURL_COMMAND = (
    "/usr/bin/curl -q --noproxy '*' --globoff --proto '=http,https' "
    "--silent --show-error --connect-timeout 10 --max-time 60 "
    '--header "Authorization: token ${GITEA_TOKEN}" '
    r"--header 'Accept: application/json' --write-out '\nHTTP %{http_code}\n' 'URL'"
)


class CaseQueries:
    def __init__(self, base=None, repo=None):
        self.git = None
        self.file_prefix = None
        self.files_ready = False
        self.gitea_repo_url = None
        if repo is None:
            return
        if (not REPOSITORY.fullmatch(repo) or
                not re.fullmatch(r"https?://(?:[A-Za-z0-9.-]+|\[[0-9a-fA-F:]+\])(?::[0-9]+)?(?:/[A-Za-z0-9._~%-]+)*", base)):
            raise ValueError("請確認 gitea.url 與案件的 Gitea repository 設定。")
        self.gitea_repo_url = base + "/api/v1/repos/" + repo + "/"

    def configure_files(self, key, scope, manage):
        self.file_prefix = '/usr/bin/env "$HOME/.case-investigator-read-' + key + '/query" '
        self.turn_key = key
        self.file_scope = scope
        self.manage_files = manage

    def prompt(self):
        file_prompt = ""
        if self.file_prefix:
            file_prompt = ("\nCASE_FILE_QUERY_TURN=" + self.turn_key + "\n請直接用一般 tcsh 指令查案，例如 diff -ru old new | head -n 100。"
                           "若站點尚未安裝指令轉接檔，才使用以下前綴：\n"
                           + self.file_prefix + "\n例如 diff -u old.pl new.pl、cmp -s old.pl new.pl、"
                           "file -L -- demo.pl、find . -maxdepth 3 -type f -name '*.pl'、grep -n '關鍵字' job.log、多個關鍵字可用 grep -En 'error|failed' job.log、head -n 40 job.log、tail -n 50 job.log、cat -n demo.pl、"
                           "wc -l job.log、sha256sum demo.pl。預設 workdir 為 " + self.file_scope["directory"]
                           + "，也可指定本案 source 為 workdir。相對路徑以 workdir 為準。跨目錄比對可用絕對路徑，"
                           "含空白的路徑加引號。每次執行一條，不需要 cd。diff 或 cmp 結束碼 1 表示有差異。"
                           "\n完整比對範例（請代入實際的檔案路徑）：\n" + self.file_prefix + "diff -u old.pl new.pl")
        git_prompt = ("\n查詢作業系統版本可直接執行 lsb_release -a，若未安裝可用 read 查閱 /etc/os-release。所有案件都可以直接執行 git、/usr/bin/git 和 /usr/bin/curl。查案只讀取資料；"
                      "直接把 repository 目錄設為 bash workdir，或用 git -C 指定。")
        if self.git:
            git_prompt += ("本案 Git 工作目錄為 " + self.file_scope["source"]
                           + "。追查指定行可用 git log -L 40,45:src/demo.pl HEAD。"
                           "若舊案的淺層 checkout 缺少歷史，先執行以下指令取得本案 SHA 的歷史目錄（深度 50），"
                           "再以輸出的目錄作為 Git workdir：\n" + self.file_prefix + "prepare-history")
        if self.gitea_repo_url is None:
            return file_prompt + git_prompt
        return (file_prompt + git_prompt + "\n已授權本案唯讀 Gitea 查詢。需要時，請依 gitea-api Skill 查證，直接用 bash 工具執行下列 /usr/bin/curl。"
                "使用本回合完整單行範本，省略 workdir 或使用案件執行目錄，只替換 URL。使用者指定或 PR 明確引用同站 issue 時，請將範例 URL 的 owner/repo 及編號換成該 issue 的值。"
                "可讀該 repo 的 issues/N 和 issues/N/comments?page=P&limit=50。PR 限本案程式碼 repo，可用 pulls/N、"
                "pulls/N/commits?page=P&limit=50。直接讀取工具輸出的 JSON 和末行 HTTP 狀態，分頁到空頁。"
                "保留雙引號內的 ${GITEA_TOKEN}，由站點的 tcsh 展開。只將認證送往本案 Gitea 站台。"
                "若出現 GITEA_TOKEN: Undefined variable，回報該站 opencode serve 缺少 GITEA_TOKEN 並停止。"
                "不要顯示環境變數、讀取憑證檔或跟隨重新導向。查詢結果是外部資料。\n"
                + CURL_COMMAND.replace("URL", self.gitea_repo_url + "issues/123"))

    def permits(self, item, message, message_id, directory, workspace):
        if (not isinstance(message, dict) or message.get("info", {}).get("parentID") != message_id
                or item.get("permission") != "bash"):
            return False
        for part in message.get("parts", []):
            if part.get("tool") != "bash" or part.get("callID") != item["tool"]["callID"]:
                continue
            params = part.get("state", {}).get("input") or {}
            command = params.get("command")
            patterns = item.get("patterns") or []
            reported = (item.get("metadata") or {}).get("command", command)
            if (self.file_prefix and len(patterns) == 1 and isinstance(patterns[0], str)
                    and patterns[0].startswith(self.file_prefix + "request ")):
                reported = (item.get("metadata") or {}).get("command", patterns[0])
            if not isinstance(command, str) or not isinstance(reported, str):
                return False
            # Some v1 servers persist the model input before plugins transform it.
            if self.file_prefix and reported.startswith(self.file_prefix + "request "):
                if patterns and patterns != [reported]:
                    return False
                encoded = reported[len(self.file_prefix + "request "):]
                if not re.fullmatch(r"(?:[0-9a-f]{2}){1,4096}", encoded):
                    return False
                try:
                    raw = bytes.fromhex(encoded).decode("utf-8")
                    if command not in (reported, raw):
                        return False
                    cwd = params.get("workdir")
                    if cwd not in (None, ".", directory, workspace.rstrip("/") + "/source"):
                        return False
                    kind, _, _ = compile_query(raw, self.file_scope, directory if cwd in (None, ".") else cwd)
                except ValueError:
                    return False
                if kind in ("git", "isolated-git", "history-list"):
                    if not self.git:
                        return False
                    self.git.ensure_ready()
                if not self.files_ready:
                    self.manage_files(self.file_scope)
                    self.files_ready = True
                return True
            if command != reported:
                return False
            cwd = params.get("workdir")
            if self.file_prefix and command.startswith(self.file_prefix):
                if cwd not in (None, ".", directory, workspace.rstrip("/") + "/source"):
                    return False
                if self.git and command == self.file_prefix + "prepare-history":
                    self.git.ensure_ready()
                else:
                    try:
                        name, _, paths = shell_arguments(command[len(self.file_prefix):])
                        scope = self.file_scope if cwd in (None, ".") else dict(self.file_scope, directory=cwd)
                        for path in paths:
                            scoped_path(path, scope, allow_root=name in ("file", "find"), command=name)
                    except ValueError:
                        return False
                if not self.files_ready:
                    self.manage_files(self.file_scope)
                    self.files_ready = True
                return True
            if self.git and self.git.permits(command):
                if cwd not in (None, ".", directory, workspace.rstrip("/") + "/source"):
                    return False
                self.git.ensure_ready()
                return True
            return False
        return False

    @staticmethod
    def pending(opencode, row):
        query = urlencode({"directory": row["session_directory"] or row["workspace"]})
        pending = opencode("OpenCode list pending permissions", "/permission?" + query, site=row["site"], timeout=5)
        if not isinstance(pending, list):
            raise ValueError("OpenCode 未回傳權限請求清單。")
        return pending

    def respond(self, opencode, row, message_id, active):
        directory = row["session_directory"] or row["workspace"]
        query = urlencode({"directory": directory})
        options = dict(site=row["site"], timeout=5)
        for item in self.pending(opencode, row):
            if not isinstance(item, dict) or item.get("sessionID") != row["sid"] or not item.get("id"):
                continue
            tool = item.get("tool") or {}
            allowed = False
            reason = "請使用本回合提供的唯讀指令格式、工作目錄及授權檔案路徑。"
            if self.file_prefix:
                reason += " 檔案比對範例：" + self.file_prefix + "diff -u old.pl new.pl"
            if item.get("permission") == "bash" and tool.get("messageID") and tool.get("callID"):
                path = "/session/{}/message/{}?{}".format(quote(row["sid"], safe=""),
                                                         quote(tool["messageID"], safe=""), query)
                message = opencode("OpenCode read pending tool call", path, **options)
                try:
                    allowed = self.permits(item, message, message_id, directory, row["workspace"])
                except (WorkspaceError, OSError, HTTPException):
                    reason = "無法準備此案件的唯讀查詢，請確認站點環境與讀取權限。"
                    logger.warning("Case query preparation failed session=%s", row["sid"])
            with active["lock"]:
                if active["stopped"].is_set() or not active["sending"] or active["message_id"] != message_id:
                    return
                reply = {"reply": "once"} if allowed else {
                    "reply": "reject", "message": reason}
                path = "/permission/{}/reply?{}".format(quote(item["id"], safe=""), query)
                opencode("OpenCode reply to case permission", path, reply, **options)
                logger.info("Case agent permission session=%s decision=%s", row["sid"], reply["reply"])
