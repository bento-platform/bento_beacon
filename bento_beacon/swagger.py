"""
Flasgger (Swagger UI) configuration for Bento Beacon.
"""

from . import __version__
from .config_files.config import Config
from .constants import GRANULARITY_BOOLEAN, GRANULARITY_COUNT, GRANULARITY_RECORD


SWAGGER_CONFIG = {
    "openapi": "3.0.3",
    "uiversion": 3,
    "specs_route": "/docs/",
    "specs": [
        {
            "endpoint": "openapi",
            "route": "/openapi.json",
            "rule_filter": lambda rule: True,
        }
    ],
    "headers": [],
}