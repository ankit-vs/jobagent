from jobagent.config import ScoringConfig
from jobagent.engine.scoring import (
    combine,
    domain_overlap,
    required_skill_coverage,
    score_job,
    seniority_fit,
    work_mode_score,
)
from jobagent.engine.skills import SkillBook, default_book, default_yaml, load_book

JD = """About the role
We need Python, PyTorch, RAG pipelines and LLMs on AWS with Kubernetes.
8+ years of experience.

Nice to have
Terraform and Spark experience.
"""


def test_find_skills_aliases_and_boundaries():
    b = default_book()
    found = b.find("Experience with Node.js, C++ and k8s; the rest is JavaScript. Java too.")
    assert {"node.js", "c++", "kubernetes", "javascript", "java"} <= found
    assert "rest api" not in found  # the word "rest" alone is not a skill
    assert "java" not in b.find("only javascript here")


def test_coverage_counts_preferred_half():
    book = default_book()
    score, matched, missing = required_skill_coverage(JD, book)
    assert score is not None and 40 <= score <= 80
    assert "python" in matched and "kubernetes" in missing and "aws" in missing


def test_coverage_none_when_jd_names_too_few_skills():
    score, _, _ = required_skill_coverage("We are a friendly team. Python is nice.", default_book())
    assert score is None


def test_seniority_fit_curve():
    assert seniority_fit(None, 8.2) is None
    assert seniority_fit(6, 8.2) == 100
    assert seniority_fit(3, 8.2) == 80
    assert seniority_fit(12, 8.2) < 60
    assert seniority_fit(40, 8.2) == 20


def test_work_mode_preference_order():
    pref = ["remote", "hybrid", "onsite"]
    assert (
        work_mode_score("remote", pref)
        > work_mode_score("hybrid", pref)
        > work_mode_score("onsite", pref)
    )
    assert work_mode_score(None, pref) == 60


def test_combine_drops_missing_parts_and_redistributes():
    w = ScoringConfig()
    full = combine(
        {"required_skills": 80, "seniority_fit": 80, "domain_overlap": 80, "work_mode": 80,
         "llm_fit": 80}, w,
    )  # fmt: skip
    assert full == 80
    no_llm = combine(
        {"required_skills": 80, "seniority_fit": None, "domain_overlap": 80, "work_mode": 80,
         "llm_fit": None}, w,
    )  # fmt: skip
    assert no_llm == 80
    assert combine({"required_skills": None}, w) == 0


def test_score_job_is_deterministic_and_explained():
    kw = dict(
        text=JD, book=default_book(), weights=ScoringConfig(), required_years=8, my_years=8.2,
        work_mode="remote", mode_preference=["remote", "hybrid", "onsite"], llm_fit=None,
    )  # fmt: skip
    a, b = score_job(**kw), score_job(**kw)
    assert a.total == b.total and 0 < a.total <= 100
    assert a.parts["seniority_fit"] == 100 and a.notes
    assert domain_overlap(JD, default_book()) >= 75


def test_skills_yaml_roundtrip(tmp_path):
    p = tmp_path / "skills.yaml"
    p.write_text(default_yaml())
    book = load_book(p)
    assert "python" in book.have and "python" in book.core
    p.write_text("have: [python, dbt]\ncore: [dbt]\nvocabulary: {dbt: [dbt, data build tool]}\n")
    book = load_book(p)
    assert book.find("we use Data Build Tool") == {"dbt"}
    assert isinstance(book, SkillBook) and book.have == {"python", "dbt"}
    assert load_book(tmp_path / "missing.yaml").have  # missing file -> defaults
