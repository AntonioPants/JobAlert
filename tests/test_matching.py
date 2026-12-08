import types

import pytest

import matching
from core.config import load_profile
from matching import llm
from matching.score import score
from tests.conftest import make_job

PROFILE = load_profile()  # the real config/profile.yaml


def job(**kw):
    defaults = dict(title="Werkstudent Softwareentwicklung Python (m/w/d)", company="Bechtle AG",
                    location="74172 Neckarsulm", employment_type="werkstudent", language="de",
                    description="Du unterstützt unser Team bei der Entwicklung mit Python und Java. "
                                "10-15 Stunden pro Woche, flexibel neben dem Studium.")
    defaults.update(kw)
    return make_job("arbeitsagentur", kw.pop("sid", "1"), **defaults)


def test_good_werkstudent_near_home_scores_high():
    value, reasons = score(job(), PROFILE)
    assert value >= 80
    assert reasons[0] in ("Werkstudent", "matches python, java, software, softwareentwicklung")
    assert any("Neckarsulm" in r for r in reasons)
    assert not any(r.startswith("⚠") for r in reasons)


def test_werkstudent_that_needs_a_car_is_dropped():
    value, reasons = score(job(description="Werkstudent im Außendienst. Führerschein Klasse B und eigener PKW "
                                           "sind erforderlich."), PROFILE)
    assert value is None and "car" in reasons[0]


def test_driving_licence_required_is_dropped_but_optional_only_warns():
    value, _ = score(job(description="Du besitzt einen Führerschein der Klasse B."), PROFILE)
    assert value is None
    value, reasons = score(job(description="Ein Führerschein ist von Vorteil, aber kein Muss."), PROFILE)
    assert value is not None and any("driving licence" in r for r in reasons)


def test_minijob_in_far_away_town_is_dropped():
    value, reasons = score(job(title="Minijob Verkauf (m/w/d)", employment_type="minijob",
                               location="79098 Freiburg im Breisgau", description="Kasse und Regale."), PROFILE)
    assert value is None and "not reachable" in reasons[0]


def test_far_away_but_fully_remote_is_kept():
    value, reasons = score(job(location="10115 Berlin", remote=True,
                               description="Die Stelle ist 100% remote, Python, 12 Stunden pro Woche."), PROFILE)
    assert value is not None and "fully remote" in reasons


def test_far_away_with_only_some_home_office_is_dropped():
    value, _ = score(job(location="10115 Berlin", remote=True,
                         description="Hybrides Arbeiten: 2 Tage Homeoffice pro Woche."), PROFILE)
    assert value is None


def test_english_only_posting_gets_language_points_no_warning():
    en = job(title="Working Student Data Analytics (f/m/d)", language="en", location="Heilbronn",
             description="You will build dashboards in Python and SQL. English is our working language. "
                         "We offer 12 hours per week.")
    value, reasons = score(en, PROFILE)
    assert value >= 80 and "English posting" in reasons


def test_very_good_german_lowers_score_with_warning():
    plain, _ = score(job(), PROFILE)
    value, reasons = score(job(description="Python. Sehr gute Deutschkenntnisse in Wort und Schrift."), PROFILE)
    assert value is not None and value < plain
    assert any("very good German" in r for r in reasons)
    value2, reasons2 = score(job(description="Python, verhandlungssicheres Deutsch"), PROFILE)
    assert any("very good German" in r for r in reasons2)


def test_french_required_is_dropped_but_french_nice_to_have_is_not():
    assert score(job(title="Working Student Sales French-speaking"), PROFILE)[0] is None
    assert score(job(description="Fließend Französisch und Englisch erforderlich."), PROFILE)[0] is None
    assert score(job(description="Python; Französischkenntnisse sind von Vorteil."), PROFILE)[0] is not None


@pytest.mark.parametrize("title", ["Senior Software Engineer", "Teamleiter Lager (m/w/d)", "Ausbildung zum Kaufmann",
                                   "Masterarbeit Machine Learning", "Kraftfahrer (m/w/d)", "Vollzeit Verkäufer",
                                   "Schülerpraktikum IT"])
def test_excluded_titles(title):
    assert score(job(title=title), PROFILE)[0] is None


def test_full_time_internship_is_penalised():
    part, _ = score(job(title="Praktikum Data Analytics", employment_type="praktikum"), PROFILE)
    full, reasons = score(job(title="Praktikum Data Analytics", employment_type="praktikum",
                              description="Praktikum in Vollzeit (40 Stunden) für 6 Monate, Python."), PROFILE)
    assert full < part and any("full-time" in r for r in reasons)


def test_too_many_hours_are_penalised():
    value, reasons = score(job(description="Python, 20-25 Stunden pro Woche"), PROFILE)
    assert any("at least 20" in r for r in reasons) is False  # 20 is fine
    value, reasons = score(job(description="Python, 30-35 Stunden pro Woche"), PROFILE)
    assert any("at least 30 h/week" in r for r in reasons)


def test_tum_heilbronn_hiwi_bonus_and_abroad_sap_dropped():
    tum = make_job("tum", "TUM-1", title="Studentische Hilfskraft Data Science", company="TUM – Professur X",
                   location="Heilbronn", employment_type="hiwi", language="de", description="Python.")
    value, reasons = score(tum, PROFILE)
    assert value >= 80 and "HiWi at TUM Campus Heilbronn" in reasons
    sap = make_job("sap", "9", title="Working Student Developer", company="SAP",
                   location="Bratislava, Slovakia", employment_type="werkstudent")
    assert score(sap, PROFILE)[0] is None
    garching = make_job("tum", "TUM-2", title="Studentische Hilfskraft", location="Garching", employment_type="hiwi")
    assert score(garching, PROFILE)[0] is None


def test_unknown_location_is_kept_with_warning():
    tum = make_job("tum", "TUM-3", title="Studentische Hilfskraft Python", location="TUM (Standort siehe Anzeige)",
                   employment_type="hiwi", description="Python")
    value, reasons = score(tum, PROFILE)
    assert value is not None and any("location unclear" in r for r in reasons)


def test_linkedin_remote_alert_without_description():
    li = make_job("linkedin_email", "4099990001", title="Werkstudent IT-Support (w/m/d)", company="Kaufland",
                  location="Germany (Remote)", remote=True, employment_type="werkstudent", description="")
    value, reasons = score(li, PROFILE)
    assert value >= 50 and "fully remote" in reasons
    assert "from your job alerts (no description)" in reasons


def test_pronoun_it_in_text_is_not_the_keyword_it():
    a, _ = score(job(title="Aushilfe Verkauf", employment_type="aushilfe", description="We love it and it is fun."),
                 PROFILE)
    b, _ = score(job(title="Aushilfe Verkauf", employment_type="aushilfe", description="We love the shop."), PROFILE)
    assert a == b


def test_score_is_clamped():
    value, _ = score(job(description="python java software data informatik " * 20), PROFILE)
    assert 0 <= value <= 100


# --- optional LLM step --------------------------------------------------------

class FakeBudget:
    def __init__(self, spent=0.0):
        self.spent = spent
        self.added = []

    def spent_today(self):
        return self.spent

    def add(self, cost):
        self.added.append(cost)
        self.spent += cost


def fake_client(text='{"fit": 90, "reason": "Python work close to home."}', stop="end_turn"):
    calls = []

    def create(**kwargs):
        calls.append(kwargs)
        return types.SimpleNamespace(
            stop_reason=stop, model=kwargs["model"],
            content=[types.SimpleNamespace(type="text", text=text)],
            usage=types.SimpleNamespace(input_tokens=1000, output_tokens=50),
        )

    client = types.SimpleNamespace(beta=types.SimpleNamespace(messages=types.SimpleNamespace(create=create)))
    return client, calls


def test_llm_disabled_by_default(monkeypatch):
    monkeypatch.delenv("LLM_SCORING", raising=False)
    assert not llm.enabled()
    monkeypatch.setenv("LLM_SCORING", "1")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert not llm.enabled()


def test_llm_rate_request_and_cost():
    client, calls = fake_client()
    budget = FakeBudget()
    rating = llm.rate(job(), PROFILE, client=client, budget=budget)
    assert rating.fit == 90 and rating.reason == "Python work close to home."
    request = calls[0]
    assert request["model"] == "claude-opus-5-5"
    assert request["output_config"]["format"]["type"] == "json_schema"
    assert request["output_config"]["effort"] == "low"
    assert request["fallbacks"] == "default"
    assert budget.added == [pytest.approx((1000 * 4 + 50 * 20) / 1_000_000)]


def test_llm_respects_daily_budget():
    client, calls = fake_client()
    assert llm.rate(job(), PROFILE, client=client, budget=FakeBudget(spent=0.5)) is None
    assert calls == []


def test_llm_refusal_or_bad_json_falls_back():
    client, _ = fake_client(stop="refusal")
    assert llm.rate(job(), PROFILE, client=client, budget=FakeBudget()) is None
    client, _ = fake_client(text="not json")
    assert llm.rate(job(), PROFILE, client=client, budget=FakeBudget()) is None


def test_matching_score_blends_llm_when_enabled(monkeypatch):
    monkeypatch.setattr(llm, "enabled", lambda: True)
    monkeypatch.setattr(llm, "rate", lambda j, p: llm.Rating(fit=40, reason="Mostly sales.", cost_usd=0.001))
    rule, _ = score(job(), PROFILE)
    value, reasons = matching.score(job(), PROFILE)
    assert value == pytest.approx(round(0.6 * rule + 0.4 * 40, 1))
    assert any(reason.startswith("⚠ AI rating reduced the score") and "Mostly sales." in reason for reason in reasons)


def test_matching_skips_llm_for_dropped_or_weak_jobs(monkeypatch):
    monkeypatch.setattr(llm, "enabled", lambda: True)
    called = []
    monkeypatch.setattr(llm, "rate", lambda j, p: called.append(j) or None)
    matching.score(job(title="Senior Engineer"), PROFILE)
    matching.score(job(title="Aushilfe", employment_type="aushilfe", location="Germany", description=""), PROFILE)
    assert called == []


def test_budget_table_on_sqlite(db):
    budget = llm.Budget(db)
    assert budget.spent_today() == 0
    budget.add(0.01)
    budget.add(0.02)
    assert budget.spent_today() == pytest.approx(0.03)
