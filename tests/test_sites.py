import json

from jobagent import db, repo
from jobagent.cli import main


def _job(conn, jid, url, ats=None):
    job_id = db.add_job(conn, jid, title="T", company="C", employer_url=url, ats=ats)
    return job_id


def test_record_site_is_idempotent_and_never_downgrades(home):
    conn = db.connect(home.db_file)
    db.migrate(conn)
    repo.record_site(
        conn, host="careers.acme.com", ats="unknown", ats_source="unknown", shape="/job/*"
    )
    repo.record_site(
        conn,
        host="careers.acme.com",
        ats="greenhouse",
        ats_source="embedded",
        shape="/job/*",
        signals={"forms": 1},
    )
    repo.record_site(conn, host="careers.acme.com", ats="unknown", ats_source="unknown", shape="/x")
    rows = repo.list_sites(conn)
    assert len(rows) == 1
    r = rows[0]
    assert r["ats"] == "greenhouse" and r["ats_source"] == "embedded"  # not downgraded
    assert r["path_shapes"] == ["/job/*", "/x"] and r["signals"] == {"forms": 1}


def test_refresh_reclassifies_unknown_jobs_and_is_idempotent(home):
    conn = db.connect(home.db_file)
    db.migrate(conn)
    _job(conn, "1", "https://apply.jobadder.com/au5/1/2/abc", ats="unknown")
    _job(conn, "2", "https://careers.novonordisk.com/job/x/1455064833/", ats="unknown")
    _job(conn, "3", "https://job-boards.greenhouse.io/assemblyai/jobs/4752669005", ats="greenhouse")
    assert repo.refresh_sites_from_jobs(conn) == 1  # only the JobAdder job changes
    assert repo.refresh_sites_from_jobs(conn) == 0
    assert repo.ats_histogram(conn) == {"unknown": 1, "jobadder": 1, "greenhouse": 1}
    hosts = {r["host"]: r for r in repo.list_sites(conn)}
    assert (
        hosts["apply.jobadder.com"]["ats"] == "jobadder"
        and not hosts["apply.jobadder.com"]["supported"]
    )
    assert hosts["job-boards.greenhouse.io"]["supported"] is True
    assert hosts["careers.novonordisk.com"]["path_shapes"] == ["/job/x/*"]


def test_sites_command_json(home, capsys):
    conn = db.connect(home.db_file)
    db.migrate(conn)
    _job(conn, "1", "https://apply.jobadder.com/au5/1/2/abc", ats="unknown")
    conn.close()
    assert main(["sites", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data[0]["host"] == "apply.jobadder.com" and data[0]["ats"] == "jobadder"
    assert main(["sites"]) == 0
    assert "apply.jobadder.com" in capsys.readouterr().out
