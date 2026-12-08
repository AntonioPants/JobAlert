"""Rule-based job scoring (0..100) with hard filters and human-readable reasons.

score(job, profile) -> (score, reasons)   or   (None, reasons) when a hard filter drops the job.

Hard filters (job dropped):
  * full-time / senior / lead roles, apprenticeships, theses, driving jobs (profile: exclude_title)
  * a driving licence or own car is required ("Führerschein", "eigener PKW")
  * French or Spanish (or other languages Antonio doesn't speak) are required
  * the place is not reachable by public transport from Heilbronn, and the job is not fully remote

Score = job type (max 35) + keywords (max 35) + location (max 20) + language (max 10)
        + bonus for TUM Campus Heilbronn HiWi jobs, minus penalties
        ("sehr gute Deutschkenntnisse" etc. lower the score and add a warning).
Optionally blended with an AI rating (matching/llm.py), see config/profile.yaml -> llm.
"""

from __future__ import annotations

import re
from typing import Any

from core.models import Job
from matching.feedback import weekly_adjustments

WARN = "⚠"

# --- language requirements ----------------------------------------------------
_GERMAN_HIGH = re.compile(
    r"sehr gute[n]?\s+deutschkenntnisse|verhandlungssicher\w*\s+(?:deutsch|in deutsch)|"
    r"deutsch\s+(?:auf\s+)?(?:muttersprach\w*|verhandlungssicher\w*)|deutsch\s*\(?\s*c[12]\b|"
    r"\bc[12][- ]niveau\b.{0,20}deutsch|fließende[n]?\s+deutsch|fließend\s+deutsch|"
    r"fluent\s+(?:in\s+)?german|native\s+german|german\s*\(?(?:c1|c2|native|fluent)|"
    r"excellent\s+german|business[- ]fluent\s+german|very good (?:command of )?german",
    re.I,
)
_FORBIDDEN_LANGS = r"(?:französisch|franzoesisch|french|spanisch|spanish|italienisch|italian|niederländisch|dutch|polnisch|polish|portugiesisch|portuguese|türkisch|turkish|russisch|russian|swedish|schwedisch|norwegian|danish|finnish|japanese|chinese|mandarin|korean)"
_FORBIDDEN_LANG = re.compile(
    rf"{_FORBIDDEN_LANGS}[- ]speaking|"
    rf"(?:fluent|fließend\w*|verhandlungssicher\w*|sehr gute\w*|excellent|native|business[- ]fluent)\s+"
    rf"(?:in\s+|kenntnisse\s+in\s+)?{_FORBIDDEN_LANGS}|"
    rf"{_FORBIDDEN_LANGS}\w*\s*(?:kenntnisse\s+)?\(?(?:c1|c2|native|muttersprach\w*|fluent|fließend)",
    re.I,
)

# --- driving --------------------------------------------------------------------
_CAR_REQUIRED = re.compile(
    r"eigene[rsn]?\s+(?:pkw|auto|fahrzeug|kfz)|own\s+(?:car|vehicle)|"
    r"pkw\s+(?:erforderlich|notwendig|vorausgesetzt)",
    re.I,
)
_LICENCE = re.compile(r"führerschein|fuehrerschein|fahrerlaubnis|driv(?:ing|er'?s)\s+licen[cs]e", re.I)
_OPTIONAL = re.compile(
    r"von vorteil|wünschenswert|wuenschenswert|optional|nice to have|vorteilhaft|kein muss|"
    r"nicht (?:erforderlich|notwendig|zwingend)|is a plus|an advantage|plus\b|gerne gesehen",
    re.I,
)

# --- remote / hours -------------------------------------------------------------
_FULL_REMOTE = re.compile(
    r"100\s*%\s*(?:remote|home\s*-?office|mobil)|fully remote|full remote|komplett remote|"
    r"vollständig (?:remote|im home\s*-?office|mobil)|ausschließlich (?:remote|im home\s*-?office)|"
    r"ortsunabhängig(?:es)?\s+(?:arbeiten|tätig)|remote[- ]only|\(remote\)|^remote\b|germany \(remote\)|deutschlandweit remote",
    re.I,
)
_HOURS = re.compile(r"(\d{1,2})\s*(?:-|–|bis)\s*(\d{1,2})\s*(?:stunden|std\.?|h)\b|(\d{1,2})\s*(?:stunden|std\.?|h)\s*(?:pro|/|je|per|a)\s*(?:woche|week|wk)", re.I)

_FULL_TIME = re.compile(r"\bvollzeit|full[- ]time|\b(?:38|39|40)\s*(?:stunden|std\.?|h|hours)\b", re.I)

_COUNTRY_NOT_DE = re.compile(
    r"\b(?:singapore|korea|india|china|japan|usa|united states|canada|brazil|mexico|spain|"
    r"france|italy|slovakia|czech|poland|hungary|romania|bulgaria|ireland|united kingdom|uk|"
    r"netherlands|belgium|austria|switzerland|portugal|israel|australia|philippines|"
    r"barcelona|madrid|paris|london|dublin|prague|bratislava|budapest|sofia|bangalore|"
    r"shanghai|tokyo|sydney|new york|nyc|seoul)\b",
    re.I,
)


def score(job: Job, profile: dict[str, Any]) -> tuple[float | None, list[str]]:
    matching = profile.get("matching") or {}
    locations = profile.get("locations") or {}
    title = job.title or ""
    text = job.description or ""
    title_l, all_l = f" {title.lower()} ", f" {title.lower()} \n {text.lower()} "

    # ---------------- hard filters ----------------
    for term in matching.get("exclude_title", []):
        if re.search(rf"(?<![a-zäöüß]){re.escape(str(term).lower())}", title_l):
            return None, [f"dropped: title contains '{term}'"]
    if job.employment_type in set(matching.get("exclude_types", [])):
        return None, [f"dropped: {job.employment_type}"]

    if _CAR_REQUIRED.search(all_l):
        return None, ["dropped: needs an own car"]
    licence_soft = False
    for m in _LICENCE.finditer(all_l):
        window = all_l[max(0, m.start() - 100): m.end() + 100]
        if _OPTIONAL.search(window):
            licence_soft = True
        else:
            return None, ["dropped: driving licence required"]

    lang_match = _FORBIDDEN_LANG.search(all_l)
    if lang_match:
        return None, [f"dropped: requires {lang_match.group(0).strip()}"]

    place, place_kind = _place(job, locations)
    full_remote = bool(_FULL_REMOTE.search(f"{job.location}\n{title}\n{text}"))
    if place_kind == "abroad" or (place_kind == "far" and not full_remote):
        return None, [f"dropped: {job.location or 'location'} not reachable from Heilbronn"]

    # ---------------- points ----------------
    reasons: list[tuple[int, str]] = []   # (weight, text); sorted at the end
    warnings: list[str] = []
    points = 0.0

    type_points = matching.get("job_types", {})
    jt = job.employment_type
    tp = int(type_points.get(jt, 10)) if jt else 10
    points += min(tp, 35)
    if jt:
        reasons.append((tp, _TYPE_LABEL.get(jt, jt.capitalize())))

    keywords = matching.get("keywords") or {}
    terms = tuple(dict.fromkeys(str(term).lower() for level in ("strong", "normal") for term in keywords.get(level, [])))
    weights = weekly_adjustments(terms)
    kw_points, hits = _keywords(title_l, all_l, keywords, weights)
    points += kw_points
    if hits:
        reasons.append((int(kw_points), "matches " + ", ".join(key.strip(" -") for key in hits[:4])))

    for key in hits:
        adjustment = weights.get(key, 0)
        if adjustment > 0:
            reasons.append((adjustment, f"weekly feedback: increased keyword weight for {key} (+{adjustment})"))
        elif adjustment < 0:
            warnings.append(f"{WARN} weekly feedback: reduced keyword weight for {key} ({adjustment})")

    if place_kind == "home":
        points += 20
        reasons.append((20, f"{place}: close to home"))
    elif place_kind == "reachable":
        points += 14
        reasons.append((14, f"{place}: reachable by train"))
    elif full_remote:
        points += 18
        reasons.append((18, "fully remote"))
    else:  # unknown
        warnings.append(f"{WARN} location unclear, check the ad")
    if job.remote and place_kind in ("home", "reachable") and not full_remote:
        points += 2
        reasons.append((2, "home office possible"))

    if job.language == "en":
        points += 10
        reasons.append((10, "English posting"))
    elif job.language == "de":
        points += 6
    else:
        points += 6

    if _GERMAN_HIGH.search(all_l):
        points -= 15
        warnings.append(f"{WARN} asks for very good German (you: B1)")
    if licence_soft:
        points -= 5
        warnings.append(f"{WARN} driving licence mentioned (optional)")

    if jt in ("praktikum", None, "teilzeit") and _FULL_TIME.search(all_l):
        points -= 15
        warnings.append(f"{WARN} probably full-time")

    hours = _min_hours(all_l)
    if hours is not None and hours > 20:
        points -= 15
        warnings.append(f"{WARN} at least {hours} h/week (you want 10–15)")
    elif hours is not None and hours <= 16:
        points += 3
        reasons.append((3, f"{hours} h/week fits"))

    if job.source == "tum" and place_kind == "home":
        points += 10
        reasons.append((25, "HiWi at TUM Campus Heilbronn"))

    if not text and job.source.endswith("_email"):
        reasons.append((0, "from your job alerts (no description)"))

    final = max(0.0, min(100.0, round(points, 1)))
    ordered = [r for _, r in sorted(reasons, key=lambda pair: -pair[0])]
    return final, ordered + warnings


_TYPE_LABEL = {
    "werkstudent": "Werkstudent", "hiwi": "HiWi / student assistant", "nachhilfe": "Tutoring",
    "minijob": "Minijob", "aushilfe": "Aushilfe", "teilzeit": "Part-time", "praktikum": "Internship",
}


def keyword_match(key: str, title_l: str, all_l: str) -> str | None:
    if key in title_l:
        return "title"
    if len(key.strip(" -")) > 2 and key in all_l:
        return "text"
    return None


def _keywords(title_l: str, all_l: str, keywords: dict[str, list[str]], adjustments: dict[str, int]) -> tuple[float, list[str]]:
    points = 0.0
    hits: list[str] = []
    weights = {"strong": (10, 4), "normal": (5, 2)}
    for level, (in_title, in_text) in weights.items():
        for kw in keywords.get(level, []):
            key = str(kw).lower()
            matched = keyword_match(key, title_l, all_l)
            if matched and key not in hits:
                base = in_title if matched == "title" else in_text
                points += max(0, base + adjustments.get(key, 0))
                hits.append(key)
    return min(points, 35.0), hits


def _place(job: Job, locations: dict[str, Any]) -> tuple[str, str]:
    """Classify the job's location: home | reachable | far | abroad | unknown."""
    loc = (job.location or "").strip()
    loc_l = loc.lower()
    if not loc or "standort siehe anzeige" in loc_l:
        return "", "unknown"
    for kind in ("home", "reachable"):
        for name in locations.get(kind, []):
            if re.search(rf"(?<![a-zäöüß]){re.escape(str(name).lower())}(?![a-zäöüß])", loc_l):
                return str(name), kind
    if _COUNTRY_NOT_DE.search(loc_l):
        return loc, "abroad"
    if re.fullmatch(r"(?:germany|deutschland)(?:\s*\((?:remote|hybrid)\))?|remote|homeoffice|home office", loc_l):
        return loc, "unknown" if "remote" not in loc_l else "far"
    return loc, "far"


def _min_hours(text: str) -> int | None:
    values = []
    for m in _HOURS.finditer(text):
        if m.group(1):
            low = int(m.group(1))
        else:
            low = int(m.group(3))
        if 1 <= low <= 60:
            values.append(low)
    return min(values) if values else None
