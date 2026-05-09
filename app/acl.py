"""Shared ACL state: role-based rate limits and model access control."""

_rate_limits: dict[str, int] = {}
_model_allowed_roles: dict[str, list[str]] = {}


def configure(rate_limits: dict, model_allowed_roles: dict) -> None:
    global _rate_limits, _model_allowed_roles
    _rate_limits = dict(rate_limits)
    _model_allowed_roles = dict(model_allowed_roles)


def rate_limit_for_roles(roles: list[str], default: int) -> int:
    """Return the highest rate limit matching any of the user's roles."""
    return max((_rate_limits.get(r, 0) for r in roles), default=default)


def model_allowed(model_alias: str, roles: list[str]) -> bool:
    """Return True if the user has at least one role allowed for this model.

    If the model has no allowed_roles restriction, all users may access it.
    """
    allowed = _model_allowed_roles.get(model_alias)
    return allowed is None or any(r in allowed for r in roles)
