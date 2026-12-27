from sqlalchemy import Column, Integer, String, Text, DateTime
from sqlalchemy.orm import relationship

from app.core.time_utils import utcnow_naive
from app.database import Base


class Problem(Base):

    __tablename__ = "problems"


    id = Column(
        Integer,
        primary_key=True
    )


    title = Column(
        String,
        nullable=False
    )


    content = Column(
        Text,
        nullable=False
    )


    solution = Column(
        Text
    )


    difficulty = Column(
        String
    )


    formal_statement = Column(
        Text,
        nullable=True
    )


    formal_theorem_name = Column(
        String(120),
        nullable=True
    )


    formal_imports = Column(
        Text,
        nullable=True
    )


    formal_status = Column(
        String(24),
        nullable=False,
        default="none"
    )


    created_at = Column(
        DateTime,
        default=utcnow_naive
    )


    concepts = relationship(
        "ProblemConcept",
        back_populates="problem"
    )