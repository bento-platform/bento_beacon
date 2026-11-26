"""
Flasgger (Swagger UI) configuration and template for Bento Beacon.
"""

import pathlib
import yaml

from . import __version__
from .config_files.config import Config
from .constants import GRANULARITY_BOOLEAN, GRANULARITY_COUNT, GRANULARITY_RECORD


__all__ = ["SWAGGER_CONFIG", "swagger_template"]


SWAGGER_CONFIG = {
    "openapi": "3.0.3",
    "uiversion": 3,
    "specs_route": "/docs/",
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

_TEMPLATE_PATH = pathlib.Path(__file__).parent / "swagger_template.yaml"


def swagger_template():
    """
    Shared components of the spec, loaded from swagger_template.yaml
    (based on beacon_request.py and beacon_response.py), with config-dependent
    values filled in.
    """
    with open(_TEMPLATE_PATH, encoding="utf-8") as f:
        template = yaml.safe_load(f)
    
    # Overwrite dynamic fields with config values
    template["info"]["title"] = f"{Config.BEACON_NAME} API"
    template["info"]["version"] = __version__
    template["servers"] = [{"url": Config.BEACON_BASE_URL or "/api/beacon"}]

    components = template["components"]
    components["parameters"]["limit"]["schema"]["default"] = Config.DEFAULT_PAGINATION_PAGE_SIZE

    request_body = components["schemas"]["BeaconRequestBody"]
    request_body["properties"]["meta"]["properties"]["apiVersion"]["example"] = Config.BEACON_SPEC_VERSION
    request_body["example"]["meta"]["apiVersion"] = Config.BEACON_SPEC_VERSION

    # Set request/response granularities separately: the YAML merge key (<<) copies the anchored mapping, 
    # so they don't share the enum
    granularities = [GRANULARITY_BOOLEAN, GRANULARITY_COUNT, GRANULARITY_RECORD]
    request_body["properties"]["query"]["properties"]["requestedGranularity"]["enum"] = granularities
    components["schemas"]["ResponseMeta"]["properties"]["returnedGranularity"]["enum"] = granularities

    return template
