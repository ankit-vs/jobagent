import pytest

from jobagent.engine.detect import (
    detect_ats,
    embedded_ats,
    extract_redirect_target,
    is_supported,
    path_shape,
    strip_query,
)


@pytest.mark.parametrize(
    ("url", "ats"),
    [
        ("https://boards.greenhouse.io/acme/jobs/123", "greenhouse"),
        ("https://job-boards.greenhouse.io/acme/jobs/123?gh_src=x", "greenhouse"),
        ("https://boards.eu.greenhouse.io/acme/jobs/1", "greenhouse"),
        ("https://jobs.lever.co/acme/abc-123/apply", "lever"),
        ("https://jobs.eu.lever.co/acme/abc", "lever"),
        ("https://jobs.ashbyhq.com/acme/uuid", "ashby"),
        ("https://acme.wd5.myworkdayjobs.com/en-US/External/job/X_R1", "workday"),
        ("https://wd3.myworkdaysite.com/recruiting/acme/x", "workday"),
        ("https://jobs.smartrecruiters.com/Acme/123-role", "smartrecruiters"),
        ("https://careers-acme.icims.com/jobs/1/x/job", "icims"),
        ("https://acme.taleo.net/careersection/x", "taleo"),
        ("https://apply.workable.com/acme/j/ABC/", "workable"),
        ("https://careers.acme.com/open-roles?gh_jid=4455", "greenhouse"),
        ("https://acme.com/careers/role?ashby_jid=abc", "ashby"),
        ("https://apply.jobadder.com/au5/1953/937097/qsjekuson67e3n3wjm3xeegfcq", "jobadder"),
        ("https://sjobs.brassring.com/TGnewUI/Search/Home/Home?partnerid=1", "brassring"),
        ("https://career5.successfactors.eu/career?company=x", "successfactors"),
        ("https://acme.jobs2web.com/job/x/1/", "successfactors"),
        ("https://ats.rippling.com/acme/jobs/abc", "rippling"),
        ("https://careers.acme.com/job/123", "unknown"),
        ("https://notgreenhouse.io/x", "unknown"),
        ("https://greenhouse.io.evil.com/x", "unknown"),
        ("", "unknown"),
        ("not a url", "unknown"),
    ],
)
def test_detect_ats(url, ats):
    assert detect_ats(url) == ats


def test_supported_set():
    assert is_supported("greenhouse") and is_supported("workday")
    assert not is_supported("icims") and not is_supported("unknown")


def test_redirect_target_extraction():
    u = "https://www.linkedin.com/safety/go/?url=https%3A%2F%2Fjobs.lever.co%2Facme%2F1&trk=x"
    assert extract_redirect_target(u) == "https://jobs.lever.co/acme/1"
    assert extract_redirect_target("https://www.linkedin.com/jobs/view/123/") is None
    assert extract_redirect_target("https://evil.com/safety/go/?url=https%3A%2F%2Fx.com") is None
    bad = "https://www.linkedin.com/safety/go/?url=javascript%3Aalert(1)"
    assert extract_redirect_target(bad) is None


def test_strip_query():
    assert strip_query("https://a.com/x?token=secret#frag") == "https://a.com/x"


def test_embedded_ats_prefers_supported_and_ignores_linkedin():
    assert embedded_ats(["js.hs-scripts.com", "boards.greenhouse.io"]) == "greenhouse"
    assert embedded_ats(["cdn.workable.com", "jobs.lever.co"]) == "lever"  # supported wins
    assert embedded_ats(["www.linkedin.com", "example.com"]) is None
    assert embedded_ats([]) is None


def test_path_shape_drops_ids_and_query():
    assert (
        path_shape("https://c.com/job/Bangalore-Lead-Data-Specialist-Karnataka/1455064833/")
        == "/job/*/*"
    )
    assert path_shape("https://c.com/job/-/-/34088/103175595008?x=1") == "/job/-/-/*/*"
    assert path_shape("https://boards.greenhouse.io/acme/jobs/4752669005") == "/acme/jobs/*"
    assert path_shape("https://c.com") == "/"


def test_more_cdn_hosts():
    from jobagent.engine.detect import embedded_ats

    assert embedded_ats(["tbcdn.talentbrew.com"]) == "radancy"
    assert embedded_ats(["cdn.phenom.com"]) == "phenom"
