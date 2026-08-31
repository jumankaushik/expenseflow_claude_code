"""API routes for submitting, listing, retrieving, and deciding on expenses."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.db import get_db
from app.insights import generate_insight
from app.models import Expense
from app.schemas import ExpenseCreate, ExpenseDecision, ExpenseOut

router = APIRouter()


@router.post("/expenses", response_model=ExpenseOut, status_code=201)
def create_expense(payload: ExpenseCreate, db: Session = Depends(get_db)) -> Expense:
    """Submit a new expense with status pending."""
    # TODO: replace this 1:1 passthrough with a real FX conversion once
    # app/fx.py exists (amount_base_minor should be amount_minor converted to INR).
    expense = Expense(
        description=payload.description,
        amount_minor=payload.amount_minor,
        currency=payload.currency,
        category=payload.category,
        submitted_by=payload.submitted_by,
        amount_base_minor=payload.amount_minor,
        status="pending",
    )
    db.add(expense)
    db.commit()
    db.refresh(expense)
    return expense


@router.get("/expenses", response_model=list[ExpenseOut])
def list_expenses(
    status: str | None = None,
    category: str | None = None,
    db: Session = Depends(get_db),
) -> list[Expense]:
    """List expenses, optionally filtered by status and/or category."""
    query = db.query(Expense)
    if status is not None:
        query = query.filter(Expense.status == status)
    if category is not None:
        query = query.filter(Expense.category == category)
    return query.all()


@router.get("/expenses/{expense_id}", response_model=ExpenseOut)
def get_expense(expense_id: int, db: Session = Depends(get_db)) -> Expense:
    """Retrieve a single expense by id."""
    expense = db.get(Expense, expense_id)
    if expense is None:
        raise HTTPException(status_code=404, detail="Expense not found")
    return expense


def _decide(expense_id: int, new_status: str, decided_by: str, db: Session) -> Expense:
    expense = db.get(Expense, expense_id)
    if expense is None:
        raise HTTPException(status_code=404, detail="Expense not found")
    if expense.status != "pending":
        raise HTTPException(status_code=409, detail="Expense is not pending")
    expense.status = new_status
    expense.decided_by = decided_by
    db.commit()
    db.refresh(expense)
    return expense


@router.post("/expenses/{expense_id}/approve", response_model=ExpenseOut)
def approve_expense(
    expense_id: int, payload: ExpenseDecision, db: Session = Depends(get_db)
) -> Expense:
    """Approve a pending expense."""
    return _decide(expense_id, "approved", payload.decided_by, db)


@router.post("/expenses/{expense_id}/reject", response_model=ExpenseOut)
def reject_expense(
    expense_id: int, payload: ExpenseDecision, db: Session = Depends(get_db)
) -> Expense:
    """Reject a pending expense."""
    return _decide(expense_id, "rejected", payload.decided_by, db)


@router.delete("/expenses/{expense_id}", status_code=204)
def delete_expense(expense_id: int, db: Session = Depends(get_db)) -> None:
    """Delete an expense."""
    expense = db.get(Expense, expense_id)
    if expense is None:
        raise HTTPException(status_code=404, detail="Expense not found")
    db.delete(expense)
    db.commit()


@router.get("/reports/insights")
def get_insights(db: Session = Depends(get_db)) -> dict[str, object]:
    """Return short bullet insights generated from all expenses."""
    expenses = db.query(Expense).all()
    expense_dicts = [
        {
            "amount_base_minor": expense.amount_base_minor,
            "category": expense.category,
            "status": expense.status,
        }
        for expense in expenses
    ]
    return {"insight": generate_insight(expense_dicts)}
