# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""Linda: a tuple-space service whose space is a `.pred` program.

    python -m linda serve [--port 8765] [--cert … --key …] [--keys keys.json]
    python -m linda keys new --file keys.json --name alice --space alpha

The space itself is the `.pred` project in `linda/space`. This package is its host: a REST
and WebSocket server (`linda.server`), clients (`linda.client`), the JSON wire format
(`linda.wire`) and the static key table (`linda.keys`). See docs/linda.md.
"""
from .client import NotificationOverflow, RestConnector, WsConnector, api_base, run_program, ws_url
from .keys import KeyTable, digest
from .server import Space, Spaces, load_space_program, make_app, start
from .wire import WireError, from_fields, to_fields

__all__ = ["KeyTable", "NotificationOverflow", "RestConnector", "Space", "Spaces", "WireError", "WsConnector", "api_base",
           "digest", "from_fields", "load_space_program", "make_app", "run_program", "start",
           "to_fields", "ws_url"]
