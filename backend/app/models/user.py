"""
User: role (Analyst, Reviewer, IC member, Admin, Demo viewer) and confidentiality clearance.

Inputs:   -
Outputs:  SQLAlchemy model `User`
Tests:    tests/test_models.py
Design:   docs/design.md §5.6, §10.1
Status:   done (see docs/file-ownership.md)
"""

from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedMixin, IdMixin, enum_column
from app.models.enums import Confidentiality, Role


class User(IdMixin, CreatedMixin, Base):
    __tablename__ = "users"

    name: Mapped[str] = mapped_column(String(120))
    role: Mapped[Role] = enum_column(Role)
    clearance: Mapped[Confidentiality] = enum_column(Confidentiality, default=Confidentiality.PUBLIC)
    active: Mapped[bool] = mapped_column(default=True)
