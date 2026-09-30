import pytest

from jobhunter.fit.jd import (
    location_class,
    needs_foreign_work_auth,
    required_years,
    split_skills,
    stated_salary_lpa,
)
from jobhunter.skills import build_vocabulary


@pytest.mark.parametrize("text,expected", [
    ("5+ years of experience", (5, None)),
    ("3-5 years of experience in SQL", (3, 5)),
    ("3 to 5 yrs", (3, 5)),
    ("Minimum of 4 years", (4, None)),
    ("at least 7 years building pipelines", (7, None)),
    ("6 years of relevant experience", (6, None)),
    ("3+ years Python and 8+ years overall", (8, None)),
    ("Naukri: 6-10 Yrs", (6, 10)),
    ("We have 50 years of history", (None, None)),
    ("", (None, None)),
])
def test_required_years(text, expected):
    assert required_years(text) == expected


@pytest.mark.parametrize("text,expected", [
    ("Salary: 35-45 LPA", (35, 45)),
    ("INR 40L - 55L", (40, 55)),
    ("CTC 25 to 30 lakhs per annum", (25, 30)),
    ("₹25,00,000 - ₹35,00,000", (25, 35)),
    ("up to 30 LPA", (None, 30)),
    ("1.2 - 1.5 Cr", (120, 150)),
    ("Competitive salary", (None, None)),
    ("$150,000 - $180,000", (None, None)),
])
def test_salary(text, expected):
    assert stated_salary_lpa(text) == expected


@pytest.mark.parametrize("loc,desc,remote,expected", [
    ("Bangalore, India", "", False, "india"),
    ("Bengaluru", "", False, "india"),
    ("Remote - India", "", True, "remote_india"),
    ("Remote", "Open to candidates in India", True, "remote_india"),
    ("Remote - United States", "", True, "abroad"),
    ("London, UK", "", False, "abroad"),
    ("Remote", "Work from anywhere", True, "remote_global"),
    (None, "Office in Pune", False, "india"),
    (None, "No location given", False, "unknown"),
])
def test_location_class(loc, desc, remote, expected):
    assert location_class(loc, desc, remote) == expected


def test_visa():
    assert needs_foreign_work_auth("Must be authorized to work in the United States")
    assert needs_foreign_work_auth("Visa sponsorship is not available")
    assert not needs_foreign_work_auth("Indian citizens welcome")


def test_split_skills_must_vs_nice():
    vocab = build_vocabulary()
    jd = split_skills("Requirements\n- SQL and dbt\n- Airflow\nNice to have\n- Python\n- Kafka",
                      vocab)
    assert set(jd.must) == {"sql", "dbt", "airflow"}
    assert set(jd.nice) == {"python", "kafka"}
    inline = split_skills("Strong SQL. Tableau is a plus.", vocab)
    assert inline.must == ["sql"] and inline.nice == ["tableau"]


def test_vocab_longest_match_and_boundaries():
    vocab = build_vocabulary()
    found = vocab.find("Looker Studio and Looker, MySQL, R&D team, PySpark, R programming")
    assert found.get("looker-studio") == 1 and found.get("looker") == 1
    assert "sql" not in found and found.get("mysql") == 1
    assert found.get("r") == 1  # "R programming", not "R&D"
    assert found.get("spark") == 1
