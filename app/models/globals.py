"""The database: Flask-SQLAlchemy on a SQLAlchemy 2 typed declarative base.

Models subclass `Model` and declare columns as `name: Mapped[int] = mapped_column(...)`, so their attributes
have types. `Model` is `db.Model` at run time; for the type checker it is the typed base with `query`.
"""

from typing import TYPE_CHECKING, Any, ClassVar

from flask_sqlalchemy import SQLAlchemy
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass


db = SQLAlchemy(model_class=Base)

if TYPE_CHECKING:
    from flask_sqlalchemy.query import Query

    class Model(Base):
        __abstract__ = True
        query: ClassVar[Query]

        def __init__(self, **kwargs: Any) -> None: ...

else:
    Model = db.Model
