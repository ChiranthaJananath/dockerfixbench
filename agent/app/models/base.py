"""
The ONE declarative base. Every ORM model must import Base from here.

The older project had three separate declarative_base() calls scattered
across model files, which prevented `Base.metadata.create_all()` from
seeing every table. This file fixes that.
"""
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass
