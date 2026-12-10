from collectors import robots

AGENT = "personal-job-alerts"


def test_wildcards_and_longest_match():
    rules = robots.parse("""
User-agent: *
Disallow: /career*
Disallow: /*utm_source=
Allow: /career/open$
Disallow: /cps/
""", AGENT)
    assert not rules.can_fetch("https://x.de/career/jobs")
    assert not rules.can_fetch("https://x.de/careers")
    assert rules.can_fetch("https://x.de/career/open")          # longer Allow wins
    assert not rules.can_fetch("https://x.de/career/open/1")    # $ anchors the end
    assert not rules.can_fetch("https://x.de/de/job/1?utm_source=news")
    assert not rules.can_fetch("https://x.de/cps/x")
    assert rules.can_fetch("https://x.de/jobs/praktikum-neckarsulm-1")


def test_own_group_wins_over_star():
    text = "User-agent: *\nDisallow: /\n\nUser-agent: personal-job-alerts\nAllow: /\n"
    assert robots.parse(text, AGENT).can_fetch("https://x.de/a")
    text = "User-agent: *\nAllow: /\n\nUser-agent: Personal-Job-Alerts\nDisallow: /jobs\n"
    assert not robots.parse(text, AGENT).can_fetch("https://x.de/jobs/1")


def test_grouped_user_agents_and_empty_disallow():
    text = "User-agent: googlebot\nUser-agent: *\nDisallow:\n"
    assert robots.parse(text, AGENT).can_fetch("https://x.de/anything")


def test_real_rheinmetall_style_rules():
    text = "User-Agent: *\nDisallow: /it/job/\nDisallow: /fr/job/\n"
    rules = robots.parse(text, AGENT)
    assert rules.can_fetch("https://www.rheinmetall.com/de/job/werkstudent_x/1")
    assert not rules.can_fetch("https://www.rheinmetall.com/it/job/werkstudent_x/1")
