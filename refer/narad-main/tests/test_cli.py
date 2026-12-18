from __future__ import annotations

from pathlib import Path

from typer.testing import CliRunner

from narad import db
from narad.cli import app

runner = CliRunner()


def isolated_env(tmp_path: Path) -> dict[str, str]:
    return {
        "NARAD_HOME": str(tmp_path / "home"),
        "NARAD_DB": str(tmp_path / "data" / "narad.sqlite"),
    }


def invoke(args: list[str], env: dict[str, str]):
    result = runner.invoke(app, args, env=env)
    assert result.exit_code == 0, result.output
    return result


def invoke_failed(args: list[str], env: dict[str, str]):
    result = runner.invoke(app, args, env=env)
    assert result.exit_code != 0, result.output
    return result


def test_cli_smoke_uses_configured_paths_and_manages_records(tmp_path):
    env = isolated_env(tmp_path)

    init_result = invoke(["init"], env)
    assert "Ready" in init_result.output
    assert Path(env["NARAD_HOME"]).exists()
    assert Path(env["NARAD_DB"]).exists()

    invoke(
        [
            "add",
            "org",
            "Bright Works",
            "--website",
            "https://bright.example",
            "--tag",
            "partner",
        ],
        env,
    )
    invoke(
        [
            "add",
            "contact",
            "Mira Patel",
            "--company",
            "Bright Works",
            "--email",
            "mira@example.com",
            "--source",
            "Referral",
            "--tag",
            "partner",
        ],
        env,
    )
    invoke(
        [
            "add",
            "note",
            "Asked for quarterly renewal numbers",
            "--contact",
            "Mira",
            "--channel",
            "LinkedIn",
        ],
        env,
    )
    invoke(
        [
            "add",
            "task",
            "Share renewal worksheet",
            "--due",
            "today",
            "--contact",
            "Mira",
        ],
        env,
    )

    contacts = invoke(["list", "contacts", "--tag", "partner"], env)
    assert "Mira Patel" in contacts.output
    assert "Bright Works" in contacts.output
    assert "referral" in contacts.output
    assert "mira@example" in contacts.output

    edited = invoke(
        [
            "edit",
            "contact",
            "1",
            "--name",
            "Mira Shah",
            "--company",
            "Renew Co",
            "--email",
            "mira@renew.example",
            "--source",
            "Conference",
            "--tag",
            "champion",
        ],
        env,
    )
    assert "Mira Shah" in edited.output

    show = invoke(["show", "1"], env)
    assert "Renew Co" in show.output
    assert "Bright Works" in show.output
    assert "mira@renew.example" in show.output
    assert "conference" in show.output

    edited_contacts = invoke(["list", "contacts", "--tag", "champion"], env)
    assert "Mira Shah" in edited_contacts.output
    assert "Mira Patel" not in edited_contacts.output

    invoke(
        [
            "add",
            "contact",
            "Dev Shah",
            "--company-id",
            "1",
            "--email",
            "dev@example.com",
        ],
        env,
    )
    company_id_contact = invoke(["show", "2"], env)
    assert "Bright Works" in company_id_contact.output
    assert "dev@example.com" in company_id_contact.output

    invoke(["edit", "contact", "1", "--company-id", "1"], env)
    company_id_edit = invoke(["show", "1"], env)
    assert "Company: Bright Works" in company_id_edit.output
    assert "Renew Co" in company_id_edit.output

    affiliation = invoke(
        [
            "add",
            "affiliation",
            "1",
            "--company",
            "Icertis",
            "--note",
            "Warm intro possible",
        ],
        env,
    )
    assert "Icertis" in affiliation.output
    affiliations_show = invoke(["show", "1"], env)
    assert "Icertis" in affiliations_show.output
    assert "Warm intro possible" in affiliations_show.output

    edited_org = invoke(
        [
            "edit",
            "org",
            "1",
            "--name",
            "Bright Works India",
            "--website",
            "https://bright-india.example",
            "--tag",
            "automotive",
        ],
        env,
    )
    assert "Bright Works India" in edited_org.output
    org_search = invoke(["search", "automotive"], env)
    assert "Bright Works India" in org_search.output

    conflict = invoke_failed(
        [
            "add",
            "contact",
            "Bad Contact",
            "--company",
            "Bright Works",
            "--company-id",
            "1",
        ],
        env,
    )
    assert "Use either --company or --company-id" in str(conflict.exception)

    missing_org = invoke_failed(
        ["add", "contact", "Missing Org", "--company-id", "404"],
        env,
    )
    assert "No organization found" in str(missing_org.exception)

    search = invoke(["search", "linkedin"], env)
    assert "linkedin" in search.output
    assert "quarterly" in search.output

    with db.session(Path(env["NARAD_DB"])) as conn:
        task_id = conn.execute(
            "SELECT id FROM tasks WHERE title = ?",
            ("Share renewal worksheet",),
        ).fetchone()["id"]

    done = invoke(["done", str(task_id)], env)
    assert "done" in done.output
    assert "Share renewal worksheet" in done.output

    done_tasks = invoke(["list", "tasks", "--status", "done"], env)
    assert "Share renewal" in done_tasks.output

    default_home_db = Path.home() / ".narad" / "narad.db"
    assert Path(env["NARAD_DB"]).exists()
    assert str(default_home_db) not in init_result.output
