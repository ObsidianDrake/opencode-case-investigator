import logging

from flask import Blueprint, abort, g, jsonify, request
from werkzeug.exceptions import BadGateway, ServiceUnavailable

from ..database import db
from ..investigations.model_settings import current_model
from ..investigations.policy import skill_catalog
from ..runtime import MODEL_PATTERN, runtime

logger = logging.getLogger(__name__)
bp = Blueprint("admin", __name__)


@bp.route("/api/admin/model", methods=["GET", "PUT"])
def model_settings():
    if not g.user["admin"]:
        abort(403)
    if request.method == "PUT":
        fields = request.get_json()
        name = fields.get("model") if isinstance(fields, dict) else None
        if not isinstance(name, str) or len(name) > 512 or not MODEL_PATTERN.fullmatch(name.strip()):
            abort(400, "請填寫完整模型名稱，格式為 providerID/modelID。")
        with db():
            db().execute("INSERT OR REPLACE INTO service_settings(name,value) VALUES('investigation_model',?)",
                         (name.strip(),))
        logger.info("Investigation model updated user_id=%s model=%s", g.user["id"], name.strip())
    return jsonify(model=current_model())


@bp.route("/api/admin/investigation-agent")
def investigation_agent():
    service = runtime()
    if not g.user["admin"]:
        abort(403)
    name = request.args.get("site", service.sites[service.local_key]["name"])
    if name not in service.site_keys:
        abort(400, "請選擇已設定的執行主機。")
    agents = service.opencode("OpenCode read investigation agent", "/agent", timeout=10, site=service.site_keys[name])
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
    return jsonify([{"id": name, "image_input": models[name]} for name in sorted(models)])


@bp.route("/api/admin/skills")
def available_skills():
    if not g.user["admin"]:
        abort(403)
    return jsonify(sorted(skill_catalog()))


@bp.route("/api/admin/skill-previews")
def skill_previews():
    service = runtime()
    if not g.user["admin"]:
        abort(403)
    name = request.args.get("site", service.sites[service.local_key]["name"])
    if name not in service.site_keys:
        abort(400, "請選擇已設定的執行主機。")
    site = service.site_keys[name]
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
