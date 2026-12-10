from dataclasses import fields

from core.models import Job, StoredJob, make_job_id, normalise_key
from tests.conftest import make_job


def test_job_fields_match_shared_contract():
    assert [f.name for f in fields(Job)] == [
        "id", "source", "source_job_id", "title", "company", "location", "remote",
        "employment_type", "language", "description", "url", "posted_at", "fetched_at",
    ]


def test_id_is_stable_and_source_specific():
    assert make_job_id("sap", "123") == make_job_id("sap", "123")
    assert make_job_id("sap", "123") != make_job_id("tum", "123")
    assert make_job("sap", "123").id == make_job_id("sap", "123")
    assert len(make_job_id("sap", "123")) == 20


def test_create_cleans_whitespace_and_sets_fetched_at():
    job = make_job(title="  Werkstudent \n IT  ", company=" Bosch ")
    assert job.title == "Werkstudent IT"
    assert job.company == "Bosch"
    assert job.fetched_at.tzinfo is not None


def test_normalise_key_ignores_gender_tags_legal_forms_and_umlauts():
    a = normalise_key("Werkstudent Softwareentwicklung (m/w/d)", "Robert Bosch GmbH")
    b = normalise_key("Werkstudent Softwareentwicklung (w/m/d)", "Robert Bosch")
    c = normalise_key("WERKSTUDENT – Softwareentwicklung", "robert bosch gmbh")
    assert a == b == c
    assert normalise_key("Aushilfe Kasse", "ALDI SÜD") == normalise_key("Aushilfe Kasse (all genders)", "Aldi Sued")
    assert normalise_key("Werkstudent IT", "Bosch") != normalise_key("Werkstudent HR", "Bosch")


def test_stored_job_is_a_job():
    job = make_job()
    stored = StoredJob(**{f.name: getattr(job, f.name) for f in fields(Job)}, score=0.7)
    assert isinstance(stored, Job)
    assert stored.dedupe_key == job.dedupe_key


def test_fix_mojibake_repairs_double_encoded_umlauts():
    from core.models import fix_mojibake

    assert fix_mojibake("Praktikum - QualitÃ¤t und Nachhaltigkeit") == "Praktikum - Qualität und Nachhaltigkeit"
    assert fix_mojibake("GrÃ¶ÃŸe â€“ Test") == "Größe – Test"
    assert fix_mojibake("Café â€” mixed Ã¼") == "Café — mixed ü"
    assert fix_mojibake("Größe – fine") == "Größe – fine"
    job = Job.create(source="x", source_job_id="1", title="QualitÃ¤t", company="MÃ¼ller", url="u",
                     description="FÃ¼hrerschein")
    assert (job.title, job.company, job.description) == ("Qualität", "Müller", "Führerschein")


def test_cut_off_titles_and_longer_company_names_match():
    from core.models import companies_match, titles_match

    assert titles_match("Praktikum Datenanalyse & Reporting - Qualität und Nachhalti",
                        "Praktikum Datenanalyse & Reporting – Qualität und Nachhaltigkeit (m/w/d)")
    assert not titles_match("Werkstudent IT", "Werkstudent IT Security")  # short prefix: different jobs
    assert companies_match("Lidl Dienstleistung GmbH & Co. KG", "Lidl")
    assert not companies_match("Lidl", "Lidlmann AG") and not companies_match("", "Lidl")
