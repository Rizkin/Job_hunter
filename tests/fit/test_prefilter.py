import pytest

from jobhunter.fit.prefilter import prefilter
from jobhunter.models import Constraints


@pytest.fixture
def cons():
    return Constraints.model_validate({
        "experience": {"total_years": 10, "skip_if_required_years_below": 6,
                       "skip_if_required_years_above": 20},
        "locations": {"india_any_city": True, "remote_india_eligible": True,
                      "abroad_requires_visa": True},
        "dealbreakers": ["unpaid", "night shift", "TODO"],
        "blocked_companies": ["Old Employer Pvt Ltd"],
        "salary": {"skip_if_stated_max_below_lpa": 35},
    })


def run(cons, **kw):
    base = dict(company="Acme", title="Analytics Engineer", location="Bangalore",
                description="8+ years of experience. SQL.", remote=False)
    base.update(kw)
    return prefilter(constraints=cons, **base)


def test_passes_good_job(cons):
    res = run(cons)
    assert res.passed and not res.reasons


def test_blocked_company_normalized(cons):
    res = run(cons, company="old employer")
    assert not res.passed and "blocked" in res.reasons[0]


def test_dealbreaker(cons):
    assert "dealbreaker: 'night shift'" in run(cons, description="8+ years. Night shift role.").reasons


def test_todo_dealbreaker_ignored(cons):
    assert run(cons, description="8+ years. TODO list app").passed


def test_abroad_needs_visa(cons):
    res = run(cons, location="Berlin, Germany")
    assert not res.passed and "abroad" in res.reasons[0]


def test_abroad_ok_when_not_required(cons):
    cons.locations.abroad_requires_visa = False
    assert run(cons, location="Berlin, Germany").passed


def test_remote_india_ok(cons):
    assert run(cons, location="Remote - India", remote=True).passed


def test_remote_disabled(cons):
    cons.locations.remote_india_eligible = False
    assert not run(cons, location="Remote - India", remote=True).passed


def test_remote_global_with_us_auth(cons):
    res = run(cons, location="Remote", remote=True,
              description="8+ years. Must be authorized to work in the United States.")
    assert not res.passed


def test_city_restriction(cons):
    cons.locations.india_any_city = False
    cons.locations.preferred_cities = ["Bangalore"]
    assert run(cons, location="Bangalore").passed
    assert not run(cons, location="Pune").passed


def test_too_junior(cons):
    res = run(cons, description="2+ years of experience")
    assert not res.passed and "too junior" in res.reasons[0]


def test_range_topping_at_floor_is_junior(cons):
    assert not run(cons, description="3-6 years of experience").passed


def test_range_reaching_above_floor_ok(cons):
    assert run(cons, description="4-8 years of experience").passed


def test_too_senior(cons):
    res = run(cons, description="22+ years of experience")
    assert not res.passed and "too senior" in res.reasons[0]


def test_years_unknown_is_note(cons):
    res = run(cons, description="SQL")
    assert res.passed and "years of experience not stated" in res.notes


def test_salary_below_floor(cons):
    res = run(cons, description="8+ years. Salary 20-30 LPA")
    assert not res.passed and "salary too low" in res.reasons[0]


def test_salary_ok_or_unstated(cons):
    assert run(cons, description="8+ years. Salary 30-40 LPA").passed
    assert run(cons, description="8+ years. Competitive pay").passed


def test_multiple_reasons(cons):
    res = run(cons, company="Old Employer", location="London", description="1+ years, unpaid")
    assert len(res.reasons) >= 3


@pytest.mark.parametrize("desc,passes", [
    ("4+ years of experience", True),
    ("Minimum 4 years", True),
    ("3-5 years of experience", True),   # range reaches above the floor
    ("5+ years of experience", True),
    ("3+ years of experience", False),
    ("2-4 years of experience", False),  # tops out at the floor: junior role
])
def test_floor_of_four_years(cons, desc, passes):
    cons.experience.skip_if_required_years_below = 4
    assert run(cons, description=desc).passed is passes
