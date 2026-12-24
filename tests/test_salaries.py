"""Uploaded salaries for seasons after the bundled Lahman file (2017+)."""
import json

import pytest
from sqlalchemy import create_engine, insert


@pytest.fixture
def saldb(tmp_path):
    from webapp import db
    url = f"sqlite:///{tmp_path / 'sal.sqlite'}"
    old = db.engine, db.URL
    db.engine, db.URL = create_engine(url, future=True), url
    db.meta.create_all(db.engine)
    db._migrate()
    db._SALARY_YEARS.clear()
    yield db
    db._SALARY_YEARS.clear()
    db.engine, db.URL = old


CSV = ("mlbam,year,salary\n"
       "112526,2017,222148\n"
       "669203,2026,\"$35,000,000\"\n"
       "669203,2026,36000000\n"         # repeated: later line wins
       "abc,2026,1\n"
       "592450,2026,\n")


def test_parse_handles_money_repeats_and_bad_lines():
    from webapp import salaryimport
    rows, problems, dups = salaryimport.parse("\ufeffMLBAM_ID,Season,Salary\n1,2020,\"$1,500,000\"\n")
    assert rows == [(1, 2020, 1500000.0)] and not problems
    rows, problems, dups = salaryimport.parse(CSV)
    assert sorted(rows) == [(112526, 2017, 222148.0), (669203, 2026, 36000000.0)]
    assert dups == 1 and len(problems) == 2
    with pytest.raises(ValueError):
        salaryimport.parse("player,season\n1,2020\n")


def test_import_replaces_and_lookup_chains_after_lahman(saldb):
    from webapp import salaryimport
    from showdown import salaries
    out = salaryimport.import_text(CSV)
    assert out["saved"] == 2 and out["years"] == [2017, 2026]
    salaryimport.import_text("mlbam,year,salary\n669203,2026,40000000\n")
    assert saldb.salary_summary() == [(2017, 1), (2026, 1)]
    salaryimport.install()
    try:
        assert salaries.salary(669203, 2026) == 40000000.0       # uploaded
        assert salaries.salary(110009, 1995) == 2775000.0        # bundled Lahman still first
        assert salaries.salary(1, 2026) is None
    finally:
        salaries.salary = salaryimport._lahman_salary


def test_import_fills_saved_cards(saldb):
    from webapp import salaryimport
    card = {"name": "Gunnar Henderson", "salary": None,
            "flags": ["salary not available yet for seasons after 2016", "other note"]}
    with saldb.engine.begin() as con:
        con.execute(insert(saldb.built).values(key="hitter:683002:2026:standard", version="v", mlbam=683002,
                                               year=2026, kind="hitter", regression="standard",
                                               card=json.dumps(card)))
        con.execute(insert(saldb.built).values(key="hitter:683002:2025:standard", version="v", mlbam=683002,
                                               year=2025, kind="hitter", regression="standard",
                                               card=json.dumps(card)))
    out = salaryimport.import_text("mlbam,year,salary\n683002,2026,6500000\n")
    assert out["cards_filled"] == 1
    with saldb.engine.connect() as con:
        rows = {y: json.loads(c) for y, c in con.execute(saldb.built.select().with_only_columns(
            saldb.built.c.year, saldb.built.c.card))}
    assert rows[2026]["salary"] == "$6.5M" and rows[2026]["flags"] == ["other note"]
    assert rows[2025]["salary"] is None
