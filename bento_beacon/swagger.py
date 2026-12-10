"""
Flasgger (Swagger UI) configuration and template for Bento Beacon.
"""

import pathlib
import yaml

from werkzeug.routing import Map

from . import __version__
from .config_files.config import Config
from .constants import GRANULARITY_BOOLEAN, GRANULARITY_COUNT, GRANULARITY_RECORD

__all__ = ["SWAGGER_CONFIG", "swagger_template"]


SWAGGER_CONFIG = {
    "openapi": "3.0.3",
    "uiversion": 3,
    "specs_route": "/docs/",
    "title": "Beacon - Swagger Docs",
    "auth": {},
    "specs": [
        {
            "endpoint": "openapi",
            "route": "/openapi.json",
            # Don't show redundant /project_id endpoints in UI, explained in
            # template description
            "rule_filter": lambda rule: "project_id" not in rule.arguments,
        }
    ],
}

_DOCS_DIR = pathlib.Path(__file__).parent / "docs"
_TEMPLATE_PATH = _DOCS_DIR / "openapi_template.yaml"

# OpenAPI path item keys that aren't operations
_PATH_ITEM_FIELDS = {"summary", "description", "parameters", "servers"}


def _load_yaml(path: pathlib.Path) -> dict:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def _openapi_path(flask_rule: str) -> str:
    """Convert a Flask rule to an OpenAPI path, e.g. /individuals/<id> -> /individuals/{id}"""
    return flask_rule.replace("<", "{").replace(">", "}")


def _merge_endpoint_docs(template: dict, url_map: Map):
    """
    Add endpoint docs from docs/*.yaml (OpenAPI `tags` and `paths`, all files except the template) to the template.

    Only paths and methods with a registered route are kept, so endpoint sets disabled in the beacon
    config aren't documented. Flasgger's @swag_from can't be used: its wrapper is synchronous
    and breaks async views.
    """
    registered_methods = {}
    for rule in url_map.iter_rules():
        if "project_id" not in rule.arguments:  # scoped project_id duplicate endpoints are skipped
            registered_methods.setdefault(_openapi_path(rule.rule), set()).update(m.lower() for m in rule.methods)

    paths = template.setdefault("paths", {})
    tags = template.setdefault("tags", [])

    for docs_file in sorted(_DOCS_DIR.glob("*.yaml")):
        if docs_file == _TEMPLATE_PATH:
            continue
        docs = _load_yaml(docs_file)
        used_tags = set()

        for path, path_item in docs.get("paths", {}).items():
            methods = registered_methods.get(path)
            if methods is None:
                continue  # route not registered (endpoint set disabled)
            if path in paths:
                raise ValueError(f"{docs_file.name}: path {path} is documented more than once")
            paths[path] = {k: v for k, v in path_item.items() if k in _PATH_ITEM_FIELDS or k in methods}
            for method in methods & path_item.keys():
                used_tags.update(path_item[method].get("tags", []))

        # only list a tag if one of its operations was kept
        tags.extend(t for t in docs.get("tags", []) if t["name"] in used_tags)


def swagger_template(url_map: Map) -> dict:
    """
    Shared components of the spec, loaded from docs/openapi_template.yaml
    (based on beacon_request.py and beacon_response.py), with config-dependent
    values filled in, plus the endpoint docs from docs/*.yaml for registered routes.
    """
    template = _load_yaml(_TEMPLATE_PATH)

    # Overwrite values taken from config
    template["info"]["title"] = f"{Config.BEACON_NAME} API"
    template["info"]["version"] = __version__
    template["servers"] = [{"url": Config.BEACON_BASE_URL or "/api/beacon"}]
    components = template["components"]
    components["parameters"]["limit"]["schema"]["default"] = Config.DEFAULT_PAGINATION_PAGE_SIZE
    request_body = components["schemas"]["BeaconRequestBody"]
    request_body["properties"]["meta"]["properties"]["apiVersion"]["example"] = Config.BEACON_SPEC_VERSION

    # Set request/response granularities separately: the YAML merge key (<<) copies the anchored mapping,
    # so they don't share the enum
    granularities = [GRANULARITY_BOOLEAN, GRANULARITY_COUNT, GRANULARITY_RECORD]
    request_body["properties"]["query"]["properties"]["requestedGranularity"]["enum"] = granularities
    components["schemas"]["ResponseMeta"]["properties"]["returnedGranularity"]["enum"] = granularities

    _merge_endpoint_docs(template, url_map)

    return template
