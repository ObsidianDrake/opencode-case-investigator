import json
import logging

from flask import Blueprint, abort, current_app, g, jsonify, request
from werkzeug.exceptions import BadGateway, ServiceUnavailable

from ..database import db
from ..investigations.model_settings import current_model, model_choices
from ..investigations.policy import skill_catalog
from ..runtime import MODEL_PATTERN, runtime

logger = logging.getLogger(__name__)
bp = Blueprint("admin", __name__)


def selected_site():
    service = runtime()
    name = request.args.get("site", service.sites[service.local_key]["name"])
    if name not in service.site_keys:
        abort(400, "請選擇已設定的執行主機。")
    return service.site_keys[name]


def validate_legacy_model_site():
    # Older clients still send a site. Validate the name without scoping any model operation.
    if "site" in request.args:
        selected_site()


@bp.get("/api/models")
def offered_models():
    validate_legacy_model_site()
    default, options, _ = model_choices()
    probes = current_app.extensions["model_probes"]
    response = jsonify(model=default, models=[dict(item, **probes.status(item["id"])) for item in options])
    response.cache_control.no_store = True
    return response


def validate_options(default, items):
    if not isinstance(items, list) or not items:
        abort(400, "請至少提供一個模型。")
    choices = {}
    for item in items:
        name = item.get("id") if isinstance(item, dict) else None
        if not isinstance(name, str) or name in choices:
            abort(400, "模型名稱無效或重複。")
        description = item.get("description", "")
        if not isinstance(description, str) or len(description) > 200:
            abort(400, "功能強度說明請使用 200 字以內的文字。")
        choices[name] = description.strip()
    if default not in choices:
        abort(400, "請從提供的模型中指定預設模型。")
    if not choices.keys() <= model_catalog().keys():
        abort(400, "模型清單已異動，請重新讀取可用模型。")
    return [{"id": key, "description": value} for key, value in choices.items()]


@bp.route("/api/admin/model", methods=["GET", "PUT"])
def model_settings():
    if not g.user["admin"]:
        abort(403)
    validate_legacy_model_site()
    if request.method == "PUT":
        fields = request.get_json()
        name = fields.get("model") if isinstance(fields, dict) else None
        if not isinstance(name, str) or len(name) > 512 or not MODEL_PATTERN.fullmatch(name.strip()):
            abort(400, "請填寫完整模型名稱，格式為 providerID/modelID。")
        name = name.strip()
        options = validate_options(name, fields["models"]) if "models" in fields else None
        with db() as conn:
            if options is None:
                # Older admin clients may change the default, never clear an allowlist.
                conn.execute("BEGIN IMMEDIATE")
                _, saved, configured = model_choices()
                if configured:
                    if name not in {item["id"] for item in saved}:
                        abort(400, "請從提供的模型中指定預設模型。")
                    options = saved
            conn.execute("INSERT OR REPLACE INTO model_settings(singleton,model,options) VALUES(1,?,?)",
                         (name, json.dumps(options) if options else None))
        current_app.extensions["model_probes"].settings_changed()
        logger.info("Shared investigation model updated user_id=%s model=%s", g.user["id"], name)
    return jsonify(model=current_model())


@bp.route("/api/admin/investigation-agent")
def investigation_agent():
    service = runtime()
    if not g.user["admin"]:
        abort(403)
    agents = service.opencode("OpenCode read investigation agent", "/agent", timeout=10, site=selected_site())
    if not isinstance(agents, list):
        abort(502, "OpenCode 回傳的 agent 清單格式不符。")
    for agent in agents:
        if isinstance(agent, dict) and agent.get("name") == "investigate-web":
            prompt = agent.get("prompt")
            if not isinstance(prompt, str) or not prompt.strip():
                abort(502, "已找到 investigate-web，但 OpenCode 未提供指令內容。")
            response = jsonify(prompt=prompt)
            response.cache_control.no_store = True
            return response
    abort(404, "此主機的 OpenCode 尚未列出 investigate-web。")


@bp.route("/api/admin/models")
def available_models():
    if not g.user["admin"]:
        abort(403)
    validate_legacy_model_site()
    models = model_catalog()
    return jsonify([{"id": name, "image_input": models[name]} for name in sorted(models)])


def model_catalog():
    catalog = runtime().opencode("OpenCode list models", "/config/providers", timeout=10)
    providers = catalog.get("providers") if isinstance(catalog, dict) else None
    if not isinstance(providers, list):
        logger.error("OpenCode list models failed: expected providers array")
        abort(502, "OpenCode 回傳的模型清單格式不符。")
    models = {}
    for provider in providers:
        if not isinstance(provider, dict) or not isinstance(provider.get("models"), dict):
            continue
        provider_id = provider.get("id")
        if not isinstance(provider_id, str) or "/" in provider_id:
            continue
        for key, details in provider["models"].items():
            name = provider_id + "/" + key
            if not MODEL_PATTERN.fullmatch(name) or len(name) > 512:
                continue
            capabilities = details.get("capabilities") if isinstance(details, dict) else None
            inputs = capabilities.get("input") if isinstance(capabilities, dict) else None
            models[name] = isinstance(inputs, dict) and inputs.get("image") is True
    return models


@bp.route("/api/admin/skills")
def available_skills():
    if not g.user["admin"]:
        abort(403)
    return jsonify(sorted(skill_catalog()))


@bp.route("/api/admin/skill-previews")
def skill_previews():
    if not g.user["admin"]:
        abort(403)
    site = selected_site()
    try:
        catalog = skill_catalog(site=site)
    except (BadGateway, ServiceUnavailable) as error:
        if isinstance(error, ServiceUnavailable) and not getattr(error, "log_reason", "").startswith(
                ("HTTP 404 ", "HTTP 405 ", "invalid JSON")):
            raise
        catalog = skill_catalog(detailed=True, site=site)
    else:
        missing = [key for key, item in catalog.items() if not item.get("content")]
        if missing:
            try:
                details = skill_catalog(detailed=True, site=site)
            except (BadGateway, ServiceUnavailable):
                details = {}
            for key in missing:
                catalog[key].update(details.get(key, {}))
    previews = []
    for key, skill in sorted(catalog.items()):
        previews.append(dict(name=key, **{field: skill[field] for field in ("description", "content", "location")
                                          if isinstance(skill.get(field), str)}))
    response = jsonify(previews)
    response.cache_control.no_store = True
    return response
