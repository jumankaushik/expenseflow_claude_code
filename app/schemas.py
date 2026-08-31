"""Pydantic request/response models for ExpenseFlow."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, field_validator


class ExpenseCreate(BaseModel):
    """Payload for submitting a new expense."""

    description: str
    amount_minor: int
    currency: str
    category: str
    submitted_by: str

    @field_validator("amount_minor")
    @classmethod
    def amount_minor_must_be_positive(cls, value: int) -> int:
        """Reject non-positive amounts; money is stored as integer minor units."""
        if value <= 0:
            raise ValueError("amount_minor must be positive")
        return value

    @field_validator("currency")
    @classmethod
    def currency_must_be_three_letter_code(cls, value: str) -> str:
        """Enforce a 3-letter uppercase currency code (e.g. INR, USD)."""
        if len(value) != 3 or not value.isalpha():
            raise ValueError("currency must be a 3-letter code")
        return value.upper()


class ExpenseDecision(BaseModel):
    """Payload identifying who is approving or rejecting an expense."""

    decided_by: str


class ExpenseOut(BaseModel):
    """Representation of an expense returned by the API."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    description: str
    amount_minor: int
    currency: str
    category: str
    submitted_by: str
    amount_base_minor: int
    status: str
    decided_by: str | None
    created_at: datetime
