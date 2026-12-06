# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""Wire components and the server's untruncated holder:client representation."""
HOLDER_NAME_MAX = 64                      # ASCII characters, hence bytes
RAW_CLIENT_BYTES = 128                    # REST/native WebSocket, UTF-8 bytes
TICKET_CLIENT_MAX = HOLDER_NAME_MAX       # browser cookies require a plain name
SCOPED_CLIENT_BYTES = HOLDER_NAME_MAX + 1 + RAW_CLIENT_BYTES
REQUEST_ID_BYTES = 128                    # independent of client scoping
