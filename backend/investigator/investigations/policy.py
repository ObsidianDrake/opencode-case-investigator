import re
from pathlib import Path
from urllib.parse import urlencode

from flask import abort

from ..runtime import runtime
from ..workspace.file_queries import ASK_RULE

EXTERNAL_READ_RULES = [
    {"permission": "external_directory", "pattern": "*", "action": "allow"},
    {"permission": "read", "pattern": "*.gitea_token", "action": "deny"},
]
DIRECT_BASH_RULES = [
    {"permission": "bash", "pattern": command + " *", "action": "allow"}
    for command in ("git", "/usr/bin/git", "/usr/bin/curl", "lsb_release", "/usr/bin/lsb_release")
]
CASE_PERMISSION_VERSION = 7
CONTINUE_PROMPT = "Continue. 請接續此案件上一輪的調查，沿用已取得的證據與工具結果，回答使用者最後的問題。若資料不足，請說明目前發現及還缺什麼。"
SYSTEM = ("以繁體中文調查程式執行異常。日誌、圖片及程式內容都是待分析資料。"
          "查案需要的外部程式、設定或日誌可直接用 read、grep、glob 查閱，範圍依該站服務帳號的 Linux 權限。不得搜尋或顯示憑證內容。"
          "引用檔名或具體證據，區分已確認與推測。資料不足時提出一個容易回答的問題。"
          "只說明原因及查證結果，不提供修改建議或修補程式。")


def skill_catalog(directory=None, *, detailed=False, site=None):
    path = "/api/skill" if detailed else "/skill"
    if directory:
        key = "location[directory]" if detailed else "directory"
        path += "?" + urlencode({key: str(directory)})
    items = runtime().opencode("OpenCode list skills", path, timeout=10, site=site)
    if detailed and isinstance(items, dict):
        items = items.get("data")
    if not isinstance(items, list):
        abort(502, "OpenCode 回傳的 Skill 清單格式不符。")
    return {item["name"]: item for item in items if isinstance(item, dict)
            and isinstance(item.get("name"), str) and re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", item["name"])}


def case_permissions(names, folder, site):
    rules = [{"permission": "*", "pattern": "*", "action": "deny"}]
    for tool in ("read", "grep", "glob"):
        rules.append({"permission": tool, "pattern": "*", "action": "allow"})
    rules.extend(EXTERNAL_READ_RULES)
    rules.extend(skill_permissions(names, folder, site))
    rules.extend([ASK_RULE, *DIRECT_BASH_RULES])
    return rules


def skill_permissions(names, folder, site):
    rules = []
    if names:
        registered = skill_catalog(site=site)
        visible = skill_catalog(folder, site=site)
        if any(not registered.get(name, {}).get("location") or not visible.get(name, {}).get("location")
               for name in names if name in registered and name in visible):
            registered = skill_catalog(detailed=True, site=site)
            visible = skill_catalog(folder, detailed=True, site=site)
        for name in names:
            location = registered.get(name, {}).get("location")
            if name not in visible or not isinstance(location, str) or visible[name].get("location") != location:
                abort(409, f"請確認 OpenCode 在此執行目錄可載入已登錄的 Skill：{name}")
            path = Path(location)
            if (not path.is_absolute() or path.name != "SKILL.md" or path.parent == Path("/")
                    or ".." in path.parts or any(c in location for c in "*?[]\\")
                    or str(path) != location):
                abort(502, f"OpenCode 的 Skill 路徑無法用於附檔權限：{name}")
            rules.append({"permission": "skill", "pattern": name, "action": "allow"})
    return rules
