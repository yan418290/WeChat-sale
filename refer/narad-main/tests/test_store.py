from __future__ import annotations

from pathlib import Path

from narad import db, store


def use_temp_narad(monkeypatch, tmp_path: Path) -> Path:
    home = tmp_path / "home"
    database = tmp_path / "db" / "narad.sqlite"
    monkeypatch.setenv("NARAD_HOME", str(home))
    monkeypatch.setenv("NARAD_DB", str(database))
    return database


def search_titles(conn, query: str) -> set[tuple[str, str]]:
    return {(row["entity_type"], row["title"]) for row in store.search(conn, query)}


def test_store_creates_contacts_orgs_tags_notes_tasks_and_completes_task(monkeypatch, tmp_path):
    database = use_temp_narad(monkeypatch, tmp_path)

    with db.session() as conn:
        org = store.create_organization(
            conn,
            "Acme Labs",
            website="https://acme.example",
            industry="Robotics",
            location="Pune",
            tags=["Investor", " Priority ", "investor"],
        )
        contact = store.create_contact(
            conn,
            "Asha Rao",
            organization="Acme Labs",
            title="Founder",
            email="asha@example.com",
            location="Mumbai",
            source="LinkedIn",
            tags=["founder", "priority"],
        )
        note = store.create_interaction(
            conn,
            "Discussed pilot timeline and procurement owner.",
            contact=contact.id,
            channel="WhatsApp",
        )
        task = store.create_task(conn, "Send pilot proposal", due="today", contact="Asha")
        completed = store.complete_task(conn, task.id)

        contacts = store.list_contacts(conn, tag="priority")
        open_tasks = store.list_tasks(conn, status="open")
        done_tasks = store.list_tasks(conn, status="done")
        detail = store.contact_detail(conn, contact.id)

    assert database.exists()
    assert org.label == "Acme Labs"
    assert contact.label == "Asha Rao"
    assert note.kind == "interaction"
    assert completed["completed_at"] is not None
    assert [row["name"] for row in contacts] == ["Asha Rao"]
    assert open_tasks == []
    assert [row["title"] for row in done_tasks] == ["Send pilot proposal"]
    assert detail["contact"]["organization_name"] == "Acme Labs"
    assert [(row["organization_name"], row["is_current"]) for row in detail["affiliations"]] == [
        ("Acme Labs", 1)
    ]
    assert detail["contact"]["source"] == "linkedin"
    assert [row["channel"] for row in detail["interactions"]] == ["whatsapp"]
    assert [row["body"] for row in detail["interactions"]] == [
        "Discussed pilot timeline and procurement owner."
    ]
    assert [row["title"] for row in detail["tasks"]] == ["Send pilot proposal"]


def test_fts_search_finds_entities_notes_tasks_tags_and_rebuilt_index(monkeypatch, tmp_path):
    use_temp_narad(monkeypatch, tmp_path)

    with db.session() as conn:
        contact = store.create_contact(
            conn,
            "Neel Shah",
            organization="Saffron Cloud",
            title="CTO",
            source="Tea Shop",
            tags=["warm-lead"],
        )
        store.create_interaction(
            conn,
            "Needs migration plan for legacy CRM",
            contact=contact.id,
            channel="Twitter",
        )
        store.create_task(conn, "Draft migration checklist", due="tomorrow", contact=contact.id)

        assert ("contact", "Neel Shah") in search_titles(conn, "warm")
        assert ("contact", "Neel Shah") in search_titles(conn, "tea")
        assert ("organization", "Saffron Cloud") in search_titles(conn, "saffron")
        assert ("interaction", "note twitter Neel Shah Saffron Cloud") in search_titles(
            conn, "legacy CRM"
        )
        assert ("interaction", "note twitter Neel Shah Saffron Cloud") in search_titles(
            conn, "twitter"
        )
        assert ("task", "Draft migration checklist") in search_titles(conn, "checklist")

        conn.execute("DELETE FROM search_index")
        assert store.search(conn, "migration") == []
        assert store.rebuild_search(conn) == 4

        rebuilt = search_titles(conn, "migration")

    assert ("interaction", "note twitter Neel Shah Saffron Cloud") in rebuilt
    assert ("task", "Draft migration checklist") in rebuilt


def test_update_contact_replaces_fields_tags_and_search_index(monkeypatch, tmp_path):
    use_temp_narad(monkeypatch, tmp_path)

    with db.session() as conn:
        contact = store.create_contact(
            conn,
            "Riya Sen",
            organization="Old Co",
            title="Operator",
            email="riya@old.example",
            source="Referral",
            tags=["warm", "old"],
        )

        updated = store.update_contact(
            conn,
            contact.id,
            name="Riya Mehta",
            organization="New Co",
            title="Founder",
            email="riya@new.example",
            phone="555-0100",
            location="Pune",
            source="Conference",
            tags=["priority"],
        )
        detail = store.contact_detail(conn, contact.id)
        search_after_update = search_titles(conn, "conference")
        old_source_results = search_titles(conn, "referral")
        old_tag_results = search_titles(conn, "warm")

        cleared = store.update_contact(
            conn,
            contact.id,
            organization="",
            source="",
            tags=[],
        )
        cleared_detail = store.contact_detail(conn, contact.id)

    assert updated["name"] == "Riya Mehta"
    assert updated["email"] == "riya@new.example"
    assert detail["contact"]["organization_name"] == "New Co"
    assert detail["contact"]["source"] == "conference"
    assert detail["contact"]["tag_names"] == "priority"
    assert ("contact", "Riya Mehta") in search_after_update
    assert ("contact", "Riya Mehta") not in old_source_results
    assert ("contact", "Riya Mehta") not in old_tag_results
    assert cleared["source"] is None
    assert cleared_detail["contact"]["organization_name"] is None
    assert cleared_detail["contact"]["tag_names"] is None
    cleared_affiliations = [
        (row["organization_name"], row["is_current"]) for row in cleared_detail["affiliations"]
    ]
    assert cleared_affiliations == [("New Co", 0), ("Old Co", 0)]


def test_update_contact_can_change_company_by_id_and_preserves_affiliations(
    monkeypatch,
    tmp_path,
):
    use_temp_narad(monkeypatch, tmp_path)

    with db.session() as conn:
        old_org = store.create_organization(conn, "Icertis")
        new_org = store.create_organization(conn, "FEV India Pvt Ltd")
        contact = store.create_contact(conn, "Sonal", organization_id=old_org.id)

        updated = store.update_contact(conn, contact.id, organization_id=new_org.id)
        detail = store.contact_detail(conn, contact.id)

    assert updated["organization_id"] == new_org.id
    assert detail["contact"]["organization_name"] == "FEV India Pvt Ltd"
    assert [(row["organization_name"], row["is_current"]) for row in detail["affiliations"]] == [
        ("FEV India Pvt Ltd", 1),
        ("Icertis", 0),
    ]


def test_update_contact_rejects_company_name_and_id_together(monkeypatch, tmp_path):
    use_temp_narad(monkeypatch, tmp_path)

    with db.session() as conn:
        org = store.create_organization(conn, "FEV India Pvt Ltd")
        contact = store.create_contact(conn, "Sonal")
        try:
            store.update_contact(
                conn,
                contact.id,
                organization="FEV India Pvt Ltd",
                organization_id=org.id,
            )
        except ValueError as exc:
            assert "either company name or company id" in str(exc)
        else:
            raise AssertionError("expected company name/id conflict to fail")


def test_create_affiliation_adds_non_current_company_link(monkeypatch, tmp_path):
    use_temp_narad(monkeypatch, tmp_path)

    with db.session() as conn:
        contact = store.create_contact(conn, "Sonal", organization="FEV India Pvt Ltd")
        affiliation = store.create_affiliation(
            conn,
            contact.id,
            organization="Icertis",
            note="Warm intro possible",
        )
        detail = store.contact_detail(conn, contact.id)

    assert affiliation.label == "Icertis"
    assert [
        (row["organization_name"], row["is_current"], row["note"]) for row in detail["affiliations"]
    ] == [
        ("FEV India Pvt Ltd", 1, None),
        ("Icertis", 0, "Warm intro possible"),
    ]


def test_update_organization_changes_linked_contact_display_and_search(monkeypatch, tmp_path):
    use_temp_narad(monkeypatch, tmp_path)

    with db.session() as conn:
        org = store.create_organization(conn, "FEV India")
        contact = store.create_contact(conn, "Sonal", organization_id=org.id)

        updated = store.update_organization(
            conn,
            org.id,
            name="FEV India Pvt Ltd",
            website="https://fev.example",
            tags=["automotive"],
        )
        detail = store.contact_detail(conn, contact.id)
        search_results = search_titles(conn, "automotive")

    assert updated["name"] == "FEV India Pvt Ltd"
    assert updated["website"] == "https://fev.example"
    assert detail["contact"]["organization_name"] == "FEV India Pvt Ltd"
    assert ("organization", "FEV India Pvt Ltd") in search_results


def test_create_contact_reuses_existing_organization_after_trimming(monkeypatch, tmp_path):
    use_temp_narad(monkeypatch, tmp_path)

    with db.session() as conn:
        org = store.create_organization(conn, "FEV India Pvt Ltd")
        contact = store.create_contact(conn, "Sonal", organization=" FEV India Pvt Ltd ")
        orgs = conn.execute("SELECT id, name FROM organizations ORDER BY id").fetchall()
        detail = store.contact_detail(conn, contact.id)

    assert [(row["id"], row["name"]) for row in orgs] == [(org.id, "FEV India Pvt Ltd")]
    assert detail["contact"]["organization_name"] == "FEV India Pvt Ltd"


def test_create_contact_can_attach_existing_organization_by_id(monkeypatch, tmp_path):
    use_temp_narad(monkeypatch, tmp_path)

    with db.session() as conn:
        org = store.create_organization(conn, "FEV India Pvt Ltd")
        contact = store.create_contact(conn, "Sonal", organization_id=org.id)
        detail = store.contact_detail(conn, contact.id)

    assert detail["contact"]["organization_name"] == "FEV India Pvt Ltd"


def test_create_contact_rejects_company_name_and_id_together(monkeypatch, tmp_path):
    use_temp_narad(monkeypatch, tmp_path)

    with db.session() as conn:
        org = store.create_organization(conn, "FEV India Pvt Ltd")
        try:
            store.create_contact(
                conn,
                "Sonal",
                organization="FEV India Pvt Ltd",
                organization_id=org.id,
            )
        except ValueError as exc:
            assert "either company name or company id" in str(exc)
        else:
            raise AssertionError("expected company name/id conflict to fail")


def test_create_contact_fails_for_missing_organization_id(monkeypatch, tmp_path):
    use_temp_narad(monkeypatch, tmp_path)

    with db.session() as conn:
        store.create_organization(conn, "404 Labs")
        try:
            store.create_contact(conn, "Sonal", organization_id=404)
        except LookupError as exc:
            assert "No organization found" in str(exc)
        else:
            raise AssertionError("expected missing organization id to fail")


def test_init_db_adds_source_and_channel_to_existing_database(tmp_path):
    database = tmp_path / "old.db"
    conn = db.connect(database)
    try:
        conn.executescript(
            """
            CREATE TABLE contacts (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                organization_id INTEGER,
                title TEXT,
                email TEXT,
                phone TEXT,
                location TEXT,
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at TEXT NOT NULL DEFAULT (datetime('now')),
                deleted_at TEXT
            );

            CREATE TABLE interactions (
                id INTEGER PRIMARY KEY,
                contact_id INTEGER,
                organization_id INTEGER,
                kind TEXT NOT NULL DEFAULT 'note',
                body TEXT NOT NULL,
                occurred_at TEXT NOT NULL DEFAULT (datetime('now')),
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at TEXT NOT NULL DEFAULT (datetime('now')),
                deleted_at TEXT
            );
            """
        )
        conn.commit()
    finally:
        conn.close()

    db.init_db(database)

    with db.session(database) as migrated:
        contact_columns = {row["name"] for row in migrated.execute("PRAGMA table_info(contacts)")}
        interaction_columns = {
            row["name"] for row in migrated.execute("PRAGMA table_info(interactions)")
        }

    assert "source" in contact_columns
    assert "channel" in interaction_columns


def test_init_db_backfills_contact_affiliations_for_existing_companies(tmp_path):
    database = tmp_path / "old.db"
    conn = db.connect(database)
    try:
        conn.executescript(
            """
            CREATE TABLE organizations (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL UNIQUE COLLATE NOCASE,
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at TEXT NOT NULL DEFAULT (datetime('now')),
                deleted_at TEXT
            );

            CREATE TABLE contacts (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                organization_id INTEGER,
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at TEXT NOT NULL DEFAULT (datetime('now')),
                deleted_at TEXT
            );

            INSERT INTO organizations (id, name) VALUES (2, 'FEV India Pvt Ltd');
            INSERT INTO contacts (id, name, organization_id) VALUES (3, 'Sonal', 2);
            """
        )
        conn.commit()
    finally:
        conn.close()

    db.init_db(database)
    db.init_db(database)

    with db.session(database) as migrated:
        rows = migrated.execute(
            """
            SELECT contact_id, organization_id, is_current
            FROM contact_affiliations
            ORDER BY id
            """
        ).fetchall()

    assert [(row["contact_id"], row["organization_id"], row["is_current"]) for row in rows] == [
        (3, 2, 1)
    ]
