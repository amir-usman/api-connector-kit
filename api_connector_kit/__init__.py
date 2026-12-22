"""API Connector Kit — plug-and-play, safety-first API connectors."""

from .core import (
    ApiError,
    BudgetError,
    Client,
    Config,
    ConfigError,
    load_config,
    redact,
    validate_config_dict,
)

__version__ = "0.1.0"

__all__ = [
    "ApiError",
    "BudgetError",
    "Client",
    "Config",
    "ConfigError",
    "load_config",
    "redact",
    "validate_config_dict",
    "__version__",
]
