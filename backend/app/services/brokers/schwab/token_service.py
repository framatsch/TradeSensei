# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License

"""Client helpers for an optional, external Schwab token service.

Only the URL safeguard lives here for now; the HTTP client and the token cache
are added in a later step.
"""

from urllib.parse import urlsplit

from app.core.constants import SCHWAB_TOKEN_SERVICE_CLUSTER_HOST_SUFFIXES


def validate_token_service_url(url: str) -> str:
    """Validate and normalise the base URL of the token service.

    The URL must use ``https``; plain ``http`` is accepted only for
    cluster-internal hosts (``.svc`` / ``.svc.cluster.local``). User information,
    query and fragment are rejected. A trailing slash is removed.

    Args:
        url: Base URL entered by the user.

    Returns:
        The URL without a trailing slash.

    Raises:
        ValueError: If any rule is violated. The message never contains the URL.
    """
    candidate = url.strip()
    try:
        parts = urlsplit(candidate)
        hostname = parts.hostname
        parts.port  # noqa: B018  # accessing the port validates it
    except ValueError as exc:
        raise ValueError("schwab_token_service_url is not a valid URL") from exc
    if parts.scheme not in {"http", "https"} or not hostname:
        raise ValueError("schwab_token_service_url must be an absolute http(s) URL")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise ValueError("schwab_token_service_url must not contain credentials")
    if parts.query or parts.fragment or "?" in candidate or "#" in candidate:
        raise ValueError("schwab_token_service_url must not contain a query or fragment")
    if parts.scheme == "http" and not hostname.lower().endswith(SCHWAB_TOKEN_SERVICE_CLUSTER_HOST_SUFFIXES):
        raise ValueError("schwab_token_service_url must use https (http is only allowed for cluster-internal hosts)")
    return candidate.rstrip("/")
