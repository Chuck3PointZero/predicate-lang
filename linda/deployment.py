# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""Explicit configuration checks for a shared production Linda service."""
from dataclasses import asdict
import ipaddress
import re
from urllib.parse import urlsplit

from .keys import KeyTable
from .limits import Limits


def https_origin(value):
    """Accept a canonical origin only, never credentials, a URL path, or headers."""
    if not isinstance(value, str) or any(ord(c) <= 32 or ord(c) >= 127 for c in value):
        raise ValueError("public_origin must be a canonical HTTPS origin")
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError:
        raise ValueError("public_origin must be a canonical HTTPS origin") from None
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None or
            parsed.password is not None or parsed.path or parsed.query or parsed.fragment or
            not re.fullmatch(r"[A-Za-z0-9.:[\]-]+", parsed.netloc) or
            (port is not None and not 1 <= port <= 65535)):
        raise ValueError("public_origin must be a canonical HTTPS origin")
    return value


def validate(profile, *, host, cert, key, keys, limits, trusted_proxy, public_origin,
             allowed_origins=()):
    if type(trusted_proxy) is not bool:
        raise ValueError("trusted_proxy must be an explicit boolean")
    if profile not in ("development", "production"):
        raise ValueError("profile must be development or production")
    if public_origin is not None:
        https_origin(public_origin)
    if trusted_proxy:
        try:
            loopback = host == "localhost" or ipaddress.ip_address(host).is_loopback
        except ValueError:
            loopback = False
        if not loopback or public_origin is None or cert or key:
            raise ValueError("trusted_proxy requires a loopback listener, public_origin, and no local TLS")
    if profile == "development":
        return limits
    if not isinstance(keys, KeyTable) or not keys.by_digest:
        raise ValueError("production requires a nonempty valid KeyTable (--keys)")
    if any(not isinstance(digest, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", digest) or
           not grant.spaces for digest, grant in keys.by_digest.items()):
        raise ValueError("production requires valid SHA-256 key digests and nonempty grants")
    # Revalidate mutable embedding configuration, including grants modified after construction.
    KeyTable([{"sha256": digest, "name": grant.name, "spaces": grant.spaces}
              for digest, grant in keys.by_digest.items()])
    if not ((cert and key) or trusted_proxy):
        raise ValueError("production requires --cert/--key TLS or an explicit trusted_proxy arrangement")
    if limits is not None and not isinstance(limits, Limits):
        raise ValueError("production limits must be a validated Limits instance")
    for origin in allowed_origins:
        https_origin(origin)
    return Limits(**asdict(limits)) if limits is not None else Limits()
