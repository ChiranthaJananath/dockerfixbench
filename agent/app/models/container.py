"""Containers we are watching."""
from sqlalchemy import Column, Integer, String
from sqlalchemy.ext.hybrid import hybrid_property
from app.models.base import Base


class Container(Base):
    __tablename__ = "containers"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, unique=True, index=True, nullable=False)
    
    # 1. Change the actual DB column to Integer to match your Linux server
    _enabled = Column("enabled", Integer, default=1, nullable=False)

    # 2. Use a hybrid property so the rest of your FastAPI app can still use True/False
    @hybrid_property
    def enabled(self) -> bool:
        return self._enabled == 1

    @enabled.setter
    def enabled(self, value: bool):
        self._enabled = 1 if value else 0