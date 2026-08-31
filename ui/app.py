"""Streamlit UI for the ExpenseFlow API: submit expenses, list them, and view Claude-generated insights."""

import os

import httpx
import streamlit as st

API_BASE = os.getenv("API_BASE", "http://127.0.0.1:8000")

STATUS_LABELS = {
    "pending": "🕒 Pending",
    "approved": "✅ Approved",
    "rejected": "❌ Rejected",
}

CATEGORIES = ["Travel", "Meals", "Office Supplies", "Software", "Accommodation", "Other"]


def _friendly_error(exc: httpx.HTTPError) -> str:
    return f"Could not reach the ExpenseFlow API at {API_BASE}. Is it running? ({exc})"


def _format_amount(amount: int, currency: str) -> str:
    return f"{currency} {amount:.2f}"


def _format_amount_inr(amount: int) -> str:
    return f"₹{amount:.2f}"


def _decide(expense_id: int, action: str, decided_by: str) -> None:
    try:
        response = httpx.post(
            f"{API_BASE}/expenses/{expense_id}/{action}",
            json={"decided_by": decided_by},
            timeout=10.0,
        )
        if response.status_code == 200:
            st.success(f"Expense #{expense_id} {action}d by {decided_by}.")
            st.rerun()
        else:
            st.error(f"Could not {action} expense #{expense_id}: {response.json().get('detail', response.text)}")
    except httpx.HTTPError as exc:
        st.error(_friendly_error(exc))


def _delete_expense(expense_id: int) -> None:
    try:
        response = httpx.delete(f"{API_BASE}/expenses/{expense_id}", timeout=10.0)
        if response.status_code == 204:
            st.success(f"Expense #{expense_id} deleted.")
            st.rerun()
        else:
            st.error(f"Could not delete expense #{expense_id}: {response.json().get('detail', response.text)}")
    except httpx.HTTPError as exc:
        st.error(_friendly_error(exc))


st.set_page_config(page_title="ExpenseFlow", page_icon="💸", layout="wide")
st.title("💸 ExpenseFlow")
st.caption("Submit expenses, approve or reject them, and generate quick spending insights.")

if "expense_submitting" not in st.session_state:
    st.session_state.expense_submitting = False

st.subheader("🧾 Submit an expense")

category_choice = st.selectbox("Category", CATEGORIES)
category = (
    st.text_input("Custom category", placeholder="e.g. Client Gifts")
    if category_choice == "Other"
    else category_choice
)

with st.form("submit_expense"):
    col1, col2 = st.columns(2)
    with col1:
        description = st.text_input("Description")
        currency = st.text_input("Currency", max_chars=3, value="INR")
    with col2:
        amount_minor = st.number_input("Amount", min_value=1, step=1)
        submitted_by = st.text_input("Submitted by")
    submitted = st.form_submit_button(
        "Submit expense", disabled=st.session_state.expense_submitting, type="primary"
    )

if submitted:
    st.session_state.expense_submitting = True
    st.rerun()

if st.session_state.expense_submitting:
    try:
        response = httpx.post(
            f"{API_BASE}/expenses",
            json={
                "description": description,
                "amount_minor": int(amount_minor),
                "currency": currency,
                "category": category,
                "submitted_by": submitted_by,
            },
            timeout=10.0,
        )
        if response.status_code == 201:
            st.success("Expense submitted.")
        else:
            st.error(f"API rejected the request: {response.json().get('detail', response.text)}")
    except httpx.HTTPError as exc:
        st.error(_friendly_error(exc))
    finally:
        st.session_state.expense_submitting = False

st.divider()
st.subheader("📋 Existing expenses")

expenses: list[dict] = []
try:
    response = httpx.get(f"{API_BASE}/expenses", timeout=10.0)
    if response.status_code == 200:
        expenses = sorted(response.json(), key=lambda e: e["id"], reverse=True)
        rows = [
            {
                "ID": expense["id"],
                "Description": expense["description"],
                "Amount": _format_amount(expense["amount_minor"], expense["currency"]),
                "Amount (INR)": _format_amount_inr(expense["amount_base_minor"]),
                "Category": expense["category"],
                "Submitted By": expense["submitted_by"],
                "Status": STATUS_LABELS.get(expense["status"], expense["status"]),
                "Decided By": expense["decided_by"] or "—",
                "Created At": expense["created_at"],
            }
            for expense in expenses
        ]
        st.dataframe(rows, width="stretch", hide_index=True)

        if expenses:
            st.markdown("**Delete an expense**")
            delete_col, button_col = st.columns([4, 1])
            options = {
                f"#{expense['id']} — {expense['description'] or 'no description'} ({expense['status']})": expense["id"]
                for expense in expenses
            }
            chosen_label = delete_col.selectbox(
                "Choose an expense to delete", options.keys(), label_visibility="collapsed"
            )
            if button_col.button("🗑️ Delete"):
                _delete_expense(options[chosen_label])
    else:
        st.error(f"Failed to load expenses: {response.text}")
except httpx.HTTPError as exc:
    st.error(_friendly_error(exc))

st.divider()
st.subheader("✅ Approve / Reject pending expenses")

pending = [expense for expense in expenses if expense["status"] == "pending"]
if not pending:
    st.info("No pending expenses.")
else:
    for expense in pending:
        with st.container(border=True):
            desc_col, amount_col, category_col, by_col, decided_by_col, approve_col, reject_col = st.columns(
                [3, 2, 2, 2, 2, 1, 1]
            )
            desc_col.write(expense["description"] or "—")
            amount_col.write(_format_amount_inr(expense["amount_base_minor"]))
            category_col.write(expense["category"])
            by_col.write(expense["submitted_by"])
            decided_by = decided_by_col.text_input(
                "Decided by",
                key=f"decided_by_{expense['id']}",
                placeholder="Your name",
                label_visibility="collapsed",
            )
            if approve_col.button("Approve", key=f"approve_{expense['id']}", type="primary"):
                if decided_by.strip():
                    _decide(expense["id"], "approve", decided_by.strip())
                else:
                    st.warning("Enter who is deciding before approving.")
            if reject_col.button("Reject", key=f"reject_{expense['id']}"):
                if decided_by.strip():
                    _decide(expense["id"], "reject", decided_by.strip())
                else:
                    st.warning("Enter who is deciding before rejecting.")

st.divider()
st.subheader("💡 Insights")
if st.button("Generate insights"):
    with st.spinner("Asking Claude..."):
        try:
            response = httpx.get(f"{API_BASE}/reports/insights", timeout=30.0)
            if response.status_code == 200:
                insight = response.json()["insight"]
                st.markdown(f"**Summary:** {insight['summary']}")
                for bullet in insight["bullets"]:
                    st.markdown(f"- {bullet}")
            else:
                st.error(f"Failed to generate insights: {response.text}")
        except httpx.HTTPError as exc:
            st.error(_friendly_error(exc))
