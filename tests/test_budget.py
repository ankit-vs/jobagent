import pytest

from jobagent.browser.apply_nav import _is_employer_url
from jobagent.browser.budget import BudgetExceeded, PageBudget


def test_budget_counts_and_refuses():
    b = PageBudget(3)
    b.spend("a")
    b.spend("b", 2)
    assert (b.used, b.remaining) == (3, 0)
    with pytest.raises(BudgetExceeded):
        b.spend("c")
    assert b.used == 3  # failed spend is not counted


def test_is_employer_url():
    assert _is_employer_url("https://jobs.lever.co/acme/1")
    assert not _is_employer_url("https://www.linkedin.com/jobs/view/1/")
    assert not _is_employer_url("about:blank")
    assert not _is_employer_url("")
