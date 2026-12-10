import pytest

from jobagent.config import Config
from jobagent.engine.analyzer import ASK, PASS, SKIP, decide_card, decide_seniority_from_jd
from jobagent.engine.locations import location_allowed, parse_location
from jobagent.engine.seniority import (
    BELOW,
    MANAGER,
    SENIOR_UP,
    UNKNOWN,
    title_level,
    years_required,
)


@pytest.mark.parametrize(
    "raw,country,mode",
    [
        ("Bengaluru, Karnataka, India (Hybrid)", "India", "hybrid"),
        ("London Area, United Kingdom", "United Kingdom", None),
        ("Dubai, United Arab Emirates (On-site)", "United Arab Emirates", "onsite"),
        ("Abu Dhabi", "United Arab Emirates", None),
        ("Auckland (Remote)", "New Zealand", "remote"),
        ("Munich, Bavaria, Germany", "Germany", None),
        ("Mumbai Metropolitan Region", "India", None),
        ("Warsaw, Poland", "Poland", None),
        ("Cambridge, Massachusetts, United States", "United States", None),
        ("Remote", None, "remote"),
        ("", None, None),
    ],
)
def test_parse_location(raw, country, mode):
    info = parse_location(raw)
    assert info.country == country and info.work_mode == mode


def test_allowed_uses_aliases():
    assert location_allowed(parse_location("Edinburgh, Scotland"), ["UK"])
    assert location_allowed(parse_location("Dubai"), ["UAE"])
    assert not location_allowed(parse_location("Berlin, Germany"), ["India"])


@pytest.mark.parametrize(
    "title,level",
    [
        ("Senior AI Engineer", SENIOR_UP),
        ("SR. AI ENGINEER, SMAI", SENIOR_UP),
        ("Lead Software Engineer", SENIOR_UP),
        ("Principal AI Engineer", SENIOR_UP),
        ("Staff ML Engineer", SENIOR_UP),
        ("Junior ML Engineer", BELOW),
        ("Software Engineer II", BELOW),
        ("ML Intern", BELOW),
        ("Engineering Manager, AI", MANAGER),
        ("Director of Engineering", MANAGER),
        ("AI Engineer", UNKNOWN),
    ],
)
def test_title_level(title, level):
    assert title_level(title) == level


def test_years_required():
    assert years_required("8+ years of experience in ML") == 8
    assert years_required("minimum of 5 years") == 5
    assert years_required("2 years of experience with k8s and 8+ years of software experience") == 8
    assert years_required("no numbers here") is None
    assert years_required("40 years of experience") is None  # implausible


def card(cfg, **kw):
    base = {"title": "Senior AI Engineer", "company": "Acme", "location": "Pune, India"}
    return decide_card(cfg=cfg, approved=kw.pop("approved", set()), **{**base, **kw})[0]


def test_card_passes_in_list_senior():
    assert card(Config()).kind == PASS


def test_out_of_list_location_asks_not_skips():
    o = card(Config(), location="Warsaw, Poland")
    assert o.kind == ASK and o.ask == "location"
    assert card(Config(), location="Warsaw, Poland", approved={"location"}).kind == PASS


def test_bare_remote_is_asked():
    assert card(Config(), location="Remote").kind == ASK


def test_junior_title_skipped_and_manager_asked():
    assert card(Config(), title="Junior Developer").kind == SKIP
    assert card(Config(), title="Engineering Manager").ask == "seniority"


def test_blacklist_and_excluded_titles():
    cfg = Config(company_blacklist=["acme"], filters={"title_exclude_keywords": ["intern"]})
    assert card(cfg).kind == SKIP
    assert card(Config(filters={"title_exclude_keywords": ["ai engineer"]})).kind == SKIP


def test_selection_all_passes_everything_in_card_stage():
    cfg = Config(selection="all")
    o = card(cfg, location="Warsaw, Poland", title="Junior Developer", company="Acme")
    assert o.kind == PASS


def test_seniority_from_jd_rules():
    cfg = Config()
    f = lambda jd, llm=None, ap=frozenset(): decide_seniority_from_jd(  # noqa: E731
        title="AI Engineer", jd=jd, llm_level=llm, cfg=cfg, approved=set(ap)
    )
    assert f("needs 7+ years of experience").kind == PASS
    assert f("needs 2 years of experience").kind == SKIP
    assert f("no years stated", llm="lead").kind == PASS
    assert f("no years stated", llm="mid").kind == SKIP
    assert f("no years stated").kind == ASK
    assert f("no years stated", ap={"seniority"}).kind == PASS
    # an explicit level in the title needs no JD judgement
    assert (
        decide_seniority_from_jd(
            title="Senior AI Engineer", jd="2 years", llm_level=None, cfg=cfg, approved=set()
        ).kind
        == PASS
    )
