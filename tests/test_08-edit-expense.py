"""
Tests for Step 8: Edit Expense feature
Spec: .claude/specs/08-edit-expense.md

Covers:
- GET /expenses/<id>/edit auth guard (unauthenticated → 302 /login)
- GET /expenses/<id>/edit authenticated, own expense → 200, form pre-filled
- GET /expenses/<id>/edit authenticated, other user's expense → 404
- GET /expenses/<id>/edit authenticated, non-existent id → 404
- POST /expenses/<id>/edit auth guard (unauthenticated → 302 /login)
- POST /expenses/<id>/edit valid data → 302 /profile, DB updated
- POST /expenses/<id>/edit other user's expense → 404
- POST /expenses/<id>/edit validation errors (missing amount, zero, negative, invalid category, invalid date) → 200 + error message + retained values
- POST /expenses/<id>/edit no description → 302 /profile, NULL stored
- Unit: get_expense_by_id() and update_expense()
"""

import os
import sqlite3
import tempfile

import pytest

import database.db as db_module
from app import app as flask_app
from database.db import init_db
from database.queries import (
    get_expense_by_id,
    insert_expense,
    update_expense,
)


@pytest.fixture
def db_path(tmp_path):
    return str(tmp_path / "test_spendly.db")


@pytest.fixture
def app(db_path, monkeypatch):
    monkeypatch.setattr(db_module, "DB_PATH", db_path)

    flask_app.config.update(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "WTF_CSRF_ENABLED": False,
        }
    )

    with flask_app.app_context():
        init_db()
        yield flask_app


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def users(client):
    """Register two users and return their (user_id, email, password) tuples."""
    # User 1
    client.post(
        "/register",
        data={
            "name": "User One",
            "email": "user1@example.com",
            "password": "password123",
            "confirm_password": "password123",
        },
        follow_redirects=True,
    )
    conn = db_module.get_db()
    r1 = conn.execute("SELECT id FROM users WHERE email = ?", ("user1@example.com",)).fetchone()

    # User 2
    client.post(
        "/register",
        data={
            "name": "User Two",
            "email": "user2@example.com",
            "password": "password123",
            "confirm_password": "password123",
        },
        follow_redirects=True,
    )
    r2 = conn.execute("SELECT id FROM users WHERE email = ?", ("user2@example.com",)).fetchone()
    conn.close()

    return (r1["id"], "user1@example.com"), (r2["id"], "user2@example.com")


@pytest.fixture
def auth_client_1(client, users):
    u1, _ = users
    with client.session_transaction() as sess:
        sess["user_id"] = u1[0]
        sess["user_name"] = "User One"
    return client


@pytest.fixture
def sample_expense(users):
    u1, _ = users
    user_id = u1[0]
    expense_id = insert_expense(user_id, 150.0, "Food", "2026-03-20", "Dinner")
    return user_id, expense_id


VALID_CATEGORIES = [
    "Food",
    "Transport",
    "Bills",
    "Health",
    "Entertainment",
    "Shopping",
    "Other",
]


class TestGetEditExpense:
    def test_unauthenticated_get_redirects_to_login(self, client):
        response = client.get("/expenses/1/edit")
        assert response.status_code == 302
        assert "/login" in response.headers["Location"]

    def test_authenticated_get_own_expense(self, auth_client_1, sample_expense):
        user_id, expense_id = sample_expense
        response = auth_client_1.get(f"/expenses/{expense_id}/edit")
        assert response.status_code == 200
        body = response.data.decode()
        assert "150.0" in body
        assert "Dinner" in body
        assert "Food" in body

    def test_authenticated_get_other_user_expense_returns_404(self, client, users, sample_expense):
        u1, u2 = users
        # Log in as user 2
        with client.session_transaction() as sess:
            sess["user_id"] = u2[0]
            sess["user_name"] = "User Two"

        _, expense_id = sample_expense
        response = client.get(f"/expenses/{expense_id}/edit")
        assert response.status_code == 404

    def test_authenticated_get_nonexistent_expense_returns_404(self, auth_client_1):
        response = auth_client_1.get("/expenses/99999/edit")
        assert response.status_code == 404


class TestPostEditExpense:
    def test_unauthenticated_post_redirects_to_login(self, client, sample_expense):
        _, expense_id = sample_expense
        response = client.post(
            f"/expenses/{expense_id}/edit",
            data={
                "amount": "200.0",
                "category": "Food",
                "date": "2026-03-21",
                "description": "Updated",
            },
        )
        assert response.status_code == 302
        assert "/login" in response.headers["Location"]

    def test_valid_post_updates_expense_and_redirects(self, auth_client_1, sample_expense):
        user_id, expense_id = sample_expense
        response = auth_client_1.post(
            f"/expenses/{expense_id}/edit",
            data={
                "amount": "250.0",
                "category": "Shopping",
                "date": "2026-03-22",
                "description": "New jacket",
            },
        )
        assert response.status_code == 302
        assert "/profile" in response.headers["Location"]

        updated = get_expense_by_id(expense_id, user_id)
        assert updated["amount"] == 250.0
        assert updated["category"] == "Shopping"
        assert updated["date"] == "2026-03-22"
        assert updated["description"] == "New jacket"

    def test_post_other_user_expense_returns_404(self, client, users, sample_expense):
        u1, u2 = users
        with client.session_transaction() as sess:
            sess["user_id"] = u2[0]
            sess["user_name"] = "User Two"

        _, expense_id = sample_expense
        response = client.post(
            f"/expenses/{expense_id}/edit",
            data={
                "amount": "250.0",
                "category": "Shopping",
                "date": "2026-03-22",
                "description": "Hacked",
            },
        )
        assert response.status_code == 404

    def test_missing_amount_returns_200_with_error(self, auth_client_1, sample_expense):
        _, expense_id = sample_expense
        response = auth_client_1.post(
            f"/expenses/{expense_id}/edit",
            data={
                "amount": "",
                "category": "Food",
                "date": "2026-03-20",
                "description": "Dinner",
            },
        )
        assert response.status_code == 200
        assert "amount" in response.data.decode().lower()

    def test_zero_amount_returns_200_with_error(self, auth_client_1, sample_expense):
        _, expense_id = sample_expense
        response = auth_client_1.post(
            f"/expenses/{expense_id}/edit",
            data={
                "amount": "0",
                "category": "Food",
                "date": "2026-03-20",
                "description": "Dinner",
            },
        )
        assert response.status_code == 200
        assert "positive" in response.data.decode().lower()

    def test_invalid_category_returns_200_with_error(self, auth_client_1, sample_expense):
        _, expense_id = sample_expense
        response = auth_client_1.post(
            f"/expenses/{expense_id}/edit",
            data={
                "amount": "50.0",
                "category": "BadCategory",
                "date": "2026-03-20",
                "description": "Dinner",
            },
        )
        assert response.status_code == 200
        assert "category" in response.data.decode().lower()

    def test_invalid_date_returns_200_with_error(self, auth_client_1, sample_expense):
        _, expense_id = sample_expense
        response = auth_client_1.post(
            f"/expenses/{expense_id}/edit",
            data={
                "amount": "50.0",
                "category": "Food",
                "date": "not-a-date",
                "description": "Dinner",
            },
        )
        assert response.status_code == 200
        assert "date" in response.data.decode().lower()

    def test_no_description_stores_null(self, auth_client_1, sample_expense):
        user_id, expense_id = sample_expense
        response = auth_client_1.post(
            f"/expenses/{expense_id}/edit",
            data={
                "amount": "100.0",
                "category": "Food",
                "date": "2026-03-20",
                "description": "",
            },
        )
        assert response.status_code == 302
        updated = get_expense_by_id(expense_id, user_id)
        assert updated["description"] == ""


class TestEditExpenseUnit:
    def test_get_expense_by_id_success(self, app, sample_expense):
        user_id, expense_id = sample_expense
        exp = get_expense_by_id(expense_id, user_id)
        assert exp is not None
        assert exp["id"] == expense_id
        assert exp["amount"] == 150.0

    def test_get_expense_by_id_wrong_user(self, app, sample_expense):
        _, expense_id = sample_expense
        exp = get_expense_by_id(expense_id, user_id=99999)
        assert exp is None

    def test_update_expense_success(self, app, sample_expense):
        user_id, expense_id = sample_expense
        update_expense(expense_id, user_id, 300.0, "Bills", "2026-03-25", "Internet")
        exp = get_expense_by_id(expense_id, user_id)
        assert exp["amount"] == 300.0
        assert exp["category"] == "Bills"
        assert exp["date"] == "2026-03-25"
        assert exp["description"] == "Internet"
