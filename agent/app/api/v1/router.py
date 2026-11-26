"""
Aggregate all v1 routes.

Every HTTP router here is behind `require_api_key`. Applied at this level
rather than per endpoint so a newly added route is protected by default:
forgetting a decorator on one handler is how an exposed endpoint happens.

The WebSocket routes in `ws_logs` cannot use the header dependency, because
browsers cannot set headers on a WebSocket handshake. They authenticate with
a single-use ticket instead: `ws_logs.ticket_router` is behind the key and
mints tickets, and each socket spends one before it is accepted. See
app/core/security.py.
"""
from fastapi import APIRouter, Depends

from app.api.v1 import actions, chat, containers, documents, settings, ws_logs
from app.core.security import require_api_key

#: One dependency list, so no router can be included without it by accident.
PROTECTED = [Depends(require_api_key)]

router = APIRouter()
router.include_router(containers.router, dependencies=PROTECTED)
router.include_router(documents.router, dependencies=PROTECTED)
router.include_router(actions.router, dependencies=PROTECTED)
router.include_router(settings.router, dependencies=PROTECTED)
router.include_router(chat.router, dependencies=PROTECTED)
# Minting a ticket needs the key; presenting one is how the socket itself
# authenticates.
router.include_router(ws_logs.ticket_router, dependencies=PROTECTED)
router.include_router(ws_logs.router)
