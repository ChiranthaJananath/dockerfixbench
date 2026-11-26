"""
Re-export every model so any code that does `from app.models import Base`
also triggers registration of all tables on Base.metadata. This is required
for `Base.metadata.create_all()` to see every model.
"""
from app.models.base import Base
from app.models.container import Container
from app.models.document import Document
from app.models.error_log import ErrorLog
from app.models.fix_outcome import FixOutcome
from app.models.chat import ChatSession, ChatMessage

__all__ = [
    "Base", "Container", "Document", "ErrorLog", "FixOutcome",
    "ChatSession", "ChatMessage",
]
