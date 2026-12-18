from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from narad import db, store
from narad.web import app


def test_web_ui_renders_core_pages(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("NARAD_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("NARAD_DB", str(tmp_path / "home" / "narad.db"))

    with db.session() as conn:
        contact = store.create_contact(
            conn,
            "Anita Rao",
            organization="Acme Logistics",
            email="anita@example.com",
            source="Tea Shop",
            tags=["warm"],
        )
        store.create_interaction(
            conn,
            "Discussed pricing.",
            contact=contact.id,
            kind="call",
            channel="WhatsApp",
        )
        store.create_task(conn, "Follow up on pilot", due="today", contact=contact.id)

    client = TestClient(app)

    home = client.get("/")
    assert home.status_code == 200
    assert "Follow up on pilot" in home.text
    assert "Discussed pricing." in home.text

    contacts = client.get("/contacts?q=pricing")
    assert contacts.status_code == 200
    assert "Anita Rao" in contacts.text
    assert "Discussed pricing." in contacts.text

    detail = client.get(f"/contacts/{contact.id}")
    assert detail.status_code == 200
    assert "Acme Logistics" in detail.text
    assert "tea shop" in detail.text
    assert "whatsapp" in detail.text
    assert "Save contact" in detail.text
    assert "Affiliations" in detail.text

    edit = client.post(
        f"/contacts/{contact.id}/edit",
        data={
            "name": "Anita Shah",
            "company": "Acme Freight",
            "title": "Founder",
            "email": "anita@freight.example",
            "phone": "555-0111",
            "location": "Mumbai",
            "source": "Conference",
            "tags": "priority",
        },
        follow_redirects=False,
    )
    assert edit.status_code == 303

    edited_detail = client.get(f"/contacts/{contact.id}")
    assert edited_detail.status_code == 200
    assert "Anita Shah" in edited_detail.text
    assert "Acme Freight" in edited_detail.text
    assert "Acme Logistics" in edited_detail.text
    assert "conference" in edited_detail.text
    assert "priority" in edited_detail.text

    done = client.post("/tasks/1/done", data={"return_to": "/tasks"}, follow_redirects=False)
    assert done.status_code == 303
