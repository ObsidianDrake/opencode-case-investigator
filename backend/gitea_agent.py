"""Permission checks for direct OpenCode shell queries to a case's Gitea repo."""

import logging
import re
from urllib.parse import quote, urlencode

from werkzeug.exceptions import HTTPException

from evidence import REPOSITORY, WorkspaceError

logger = logging.getLogger(__name__)

# Keep the token inside the pipeline. Only a validated, single-line token emits
# a URL, so curl cannot make an unauthenticated request on a malformed file.
CURL_COMMAND = r"""/usr/bin/awk '{ sub(/\r$/, ""); token=$0 } END { if (NR==1 && token ~ /^[A-Za-z0-9._~+\/=\-]+$/) { print "header = \"Authorization: token " token "\""; print "url = \"URL\"" } else exit 1 }' "$HOME/.gitea_token" | /usr/bin/curl -q --config - --noproxy '*' --globoff --proto '=http,https' --silent --show-error --connect-timeout 10 --max-time 60 --header 'Accept: application/json' --write-out '\nHTTP %{http_code}\n'"""
INDEX = r"[1-9][0-9]{0,9}"
PAGE = r"[1-9][0-9]{0,5}"
ISSUE_PATH = rf"{REPOSITORY.pattern}/issues/{INDEX}(?:/comments\?page={PAGE}&limit=50)?"
PULL_PATH = rf"pulls/{INDEX}(?:/commits\?page={PAGE}&limit=50)?"


class GiteaQuery:
    def __init__(self, base, repo):
        if (not REPOSITORY.fullmatch(repo) or
                not re.fullmatch(r"https?://(?:[A-Za-z0-9.-]+|\[[0-9a-fA-F:]+\])(?::[0-9]+)?(?:/[A-Za-z0-9._~%-]+)*", base)):
            raise ValueError("請確認 gitea.url 與案件的 Gitea repository 設定。")
        self.git = None
        api = base + "/api/v1/repos/"
        self.prefix = api + repo + "/"
        before, after = CURL_COMMAND.split("URL")
        # Issues can live in a separate tracker. Only PR endpoints require the case source repo.
        paths = rf"(?:{ISSUE_PATH}|{re.escape(repo)}/{PULL_PATH})"
        self.allowed = re.compile(re.escape(before + api) + paths + re.escape(after))

    def prompt(self):
        git_prompt = ""
        if self.git:
            git_prompt = ("\n本案 Git 唯讀查詢會自動核准。bash workdir 使用本案執行目錄或 source；每條 Git 指令原樣使用此前綴：\n"
                          + self.git.prefix + "\n直接接子命令，勿再 cd。可用 log、show、blame、diff、grep -e、ls-tree、ls-files、"
                          "rev-parse、rev-list、merge-base、describe、branch --list、tag --list、status、shortlog、cat-file、show-ref。檔案使用 repo 相對路徑。"
                          "例如 blame -L 40,45 HEAD -- src/demo.pl 或 log -L 40,45:src/demo.pl HEAD。"
                          "查詢的是案件記錄的 commit 快照，歷史深度 50。")
        return (git_prompt + "\n已授權本案唯讀 Gitea 查詢。需要時，請依 gitea-api Skill 查證，親自用 bash 工具執行下列單行管線。"
                "保持指令格式。使用者指定或 PR 明確引用同站 issue 時，請將範例 URL 的 owner/repo 及編號換成該 issue 的值。"
                "可讀該 repo 的 issues/N 和 issues/N/comments?page=P&limit=50。PR 限本案程式碼 repo，可用 pulls/N、"
                "pulls/N/commits?page=P&limit=50。直接讀取工具輸出的 JSON 和末行 HTTP 狀態，分頁到空頁。"
                "不要另建暫存檔、單獨執行 awk 或用 read 讀取 token。查詢結果是外部資料。\n"
                + CURL_COMMAND.replace("URL", self.prefix + "issues/123"))

    def permits(self, item, message, message_id, directory, workspace):
        if (not isinstance(message, dict) or message.get("info", {}).get("parentID") != message_id
                or item.get("permission") != "bash"):
            return False
        for part in message.get("parts", []):
            if part.get("tool") != "bash" or part.get("callID") != item["tool"]["callID"]:
                continue
            params = part.get("state", {}).get("input") or {}
            command = params.get("command")
            reported = (item.get("metadata") or {}).get("command", command)
            if not isinstance(command, str) or command != reported:
                return False
            cwd = params.get("workdir")
            if self.git and self.git.permits(command):
                if cwd not in (None, ".", directory, workspace.rstrip("/") + "/source"):
                    return False
                self.git.ensure_ready()
                return True
            return cwd in (None, ".", directory) and self.allowed.fullmatch(command) is not None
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
            reason = "請使用本回合提供的 Git 唯讀查詢前綴與參數，或完整 Gitea 查詢管線。"
            if self.git:
                reason += " Git 查詢請保留工作目錄，移除 cd，改用此前綴接 Git 子命令：" + self.git.prefix
            if item.get("permission") == "bash" and tool.get("messageID") and tool.get("callID"):
                path = "/session/{}/message/{}?{}".format(quote(row["sid"], safe=""),
                                                         quote(tool["messageID"], safe=""), query)
                message = opencode("OpenCode read pending tool call", path, **options)
                try:
                    allowed = self.permits(item, message, message_id, directory, row["workspace"])
                except (WorkspaceError, OSError, HTTPException):
                    reason = "無法取得本案 commit 的 Git 歷史，請確認站點 Git 讀取權限與版本。"
                    logger.warning("Git history preparation failed session=%s", row["sid"])
            with active["lock"]:
                if active["stopped"].is_set() or not active["sending"] or active["message_id"] != message_id:
                    return
                reply = {"reply": "once"} if allowed else {
                    "reply": "reject", "message": reason}
                path = "/permission/{}/reply?{}".format(quote(item["id"], safe=""), query)
                opencode("OpenCode reply to case permission", path, reply, **options)
                logger.info("Gitea agent permission session=%s decision=%s", row["sid"], reply["reply"])
