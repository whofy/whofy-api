"""Read the skills, work type and experience level out of a job's text.

Nothing here uses AI. It all works by looking for known words and patterns.

- pipeline.py uses it on every new job, before saving.
- api/job_search.py uses `canonical_skills` on the skills from a resume or the
  skill filter, so jobs and people use the same names.
- api/jobs.py uses `bake_required_skills` when it shows a job.
"""
import re
from pathlib import Path
import yaml

# ── Words that show the work type and experience level ──
REMOTE_RE = re.compile(r"\bremote\b", re.IGNORECASE)
HYBRID_RE = re.compile(r"\bhybrid\b", re.IGNORECASE)
ONSITE_RE = re.compile(r"\b(?:on[\s-]?site|in[\s-]?office|in[\s-]?person)\b", re.IGNORECASE)

# "3+ years" gives 3. A range gives its last number: "2-5 years" gives 5.
_YEARS_RE = re.compile(r"(\d+)\+?\s*(?:years?|yrs?)", re.IGNORECASE)
_SENIOR_RE = re.compile(r"\b(?:senior|sr\.?|staff|principal|lead|director|head)\b", re.IGNORECASE)
_JUNIOR_RE = re.compile(r"\b(?:junior|jr\.?|associate)\b", re.IGNORECASE)
_INTERN_RE = re.compile(r"\b(?:intern|internship|trainee|apprentice|co-?op)\b", re.IGNORECASE)
_ENTRY_RE = re.compile(r"\b(?:entry[\s-]?level|graduate|fresher|new[\s-]?grad)\b", re.IGNORECASE)

# ── Skill vocabulary loaded from data/skills.yml ──
# To add or remove a skill, edit data/skills.yml — no code change needed.
# case_sensitive: short/ambiguous names ("C", "R", "Go") matched with exact case only
# to prevent false positives on common English words.
_SKILLS_YML = Path(__file__).parent.parent.parent / 'data' / 'skills.yml'
_skills_data = yaml.safe_load(_SKILLS_YML.read_text(encoding='utf-8'))
SKILL_VOCAB = _skills_data['skills']
_CASE_SENSITIVE_SKILLS = set(_skills_data['case_sensitive'])
_UNIQUE_SKILLS = list(dict.fromkeys(SKILL_VOCAB))

_CASE_INSENSITIVE_SKILLS = [s for s in _UNIQUE_SKILLS if s not in _CASE_SENSITIVE_SKILLS]

# Used by canonical_skills. Longest names first, so "Spring Boot" is not read as
# "Spring". CI = any spelling, CS = exact capitals only.
_SKILL_PATTERN_CI = re.compile(
    r"(?<![a-zA-Z0-9_])(?:" + "|".join(re.escape(s) for s in sorted(_CASE_INSENSITIVE_SKILLS, key=len, reverse=True)) + r")(?![a-zA-Z0-9_+#])",
    re.IGNORECASE,
)
_SKILL_PATTERN_CS = re.compile(
    r"(?<![a-zA-Z0-9_])(?:" + "|".join(re.escape(s) for s in sorted(_CASE_SENSITIVE_SKILLS, key=len, reverse=True)) + r")(?![a-zA-Z0-9_+#])",
)

# From any spelling to the name we show: "postgresql" -> "PostgreSQL".
_SKILL_CANONICAL = {s.lower(): s for s in _UNIQUE_SKILLS}

_EVERY_SKILL = _SKILL_CANONICAL | {s.lower(): s for s in _CASE_SENSITIVE_SKILLS}

# ── Telling skills from ordinary words in job text ──
# "Go", "Excel" and "less" are skills and everyday words. Job text only gets
# the tag when the spelling or the words around it say the skill is meant.
# What each of these four lists does is explained at the top of data/skills.yml.
_EXACT_NAME = frozenset(_skills_data['exact_name'])
_NEEDS_CONTEXT = frozenset(_skills_data['needs_context'])
_PHRASES = {p.lower(): skill for skill, ps in _skills_data['phrases'].items() for p in ps}
_NOT_SKILLS = re.compile(r"\b(?:" + "|".join(_skills_data['not_skills']) + r")\b")

# Every skill name and phrase, in any spelling. _skills_in_line then decides which
# ones are really meant.
_ANY_SKILL = re.compile(
    r"(?<![a-zA-Z0-9_])(?:"
    + "|".join(re.escape(s) for s in sorted(_EVERY_SKILL.keys() | _PHRASES.keys(), key=len, reverse=True))
    + r")(?![a-zA-Z0-9_+#])",
    re.IGNORECASE,
)

# What can stand between two skills of one list: "Python, Go", "C and/or Rust",
# or one name we don't know between commas: "Kafka, Valkey, Aurora".
_JOINER = r"(?:[\s,;/|+&()•:]|\b(?:and|or|e\.g\.|eg|like|such as|etc)\b\.?)"
# The unknown name can't start with "+" and has a length limit. Without that, a long
# run of "+" or "etc." in a job made this check very slow.
_NAME = r"[\w.#-][\w.+#-]{0,40}(?: [\w.+#-]{1,41})?"
_LIST_GAP = re.compile(rf"{_JOINER}+(?:{_NAME}\s*[,/]{_JOINER}*)?", re.IGNORECASE)

# Words that show the next or previous word is a skill: "experience with Go",
# "Go programming".
_CUE_BEFORE = re.compile(
    r"\b(?:experienced?|proficien\w+|fluen\w+|expertise|expert|skills?|skilled|knowledge|familiar\w*|"
    r"programming|coding|scripting|written|built|languages?|frameworks?|tools?)"
    r"\s+(?:in|with|of|like|such as|including)[\s:(]+(?:e\.g\.,?\s*)?$|\busing\s+$",
    re.IGNORECASE,
)
_CUE_AFTER = re.compile(r"\s+(?:programming|(?:programming )?languages?|scripting|codebase|framework)\b", re.IGNORECASE)
# "Strong Go skills". Not used for a company's own name ("grow Cloudflare expertise").
# "Go experience" is left out on purpose: in real jobs that wording was "Vehicle
# Assembly experience" and "Foundry experience", which are not software.
_SKILL_WORD_AFTER = re.compile(r"\s+(?:skills?|expertise)\b", re.IGNORECASE)
# "C-level", "R&D", "D.C.": part of a longer word, so not the skill. "Go-based"
# can still be Go.
_JOINED = re.compile(r"[-&.'’](?!based\b|like\b|lang\b)\w")


def canonical_skills(skill: str) -> list[str]:
    """The names our skill list uses for one skill written by a person or the
    resume parser: "react" -> [React], "AWS Bedrock" -> [AWS, Bedrock].
    Empty when the list doesn't have it."""
    name = skill.strip().lower()
    if name in _EVERY_SKILL:
        return [_EVERY_SKILL[name]]
    # Other spellings from data/skills.yml: "ExpressJS" is Express.
    if name in _PHRASE_SKILLS:
        return list(_PHRASE_SKILLS[name])
    return _known_names_in(skill)


def _known_names_in(skill: str) -> list[str]:
    """Every name from our skill list inside a longer skill name."""
    # Already known to be a skill, so unlike in job text no context is needed.
    skill = _NOT_SKILLS.sub(" ", skill)
    found = [_SKILL_CANONICAL[m.group().lower()] for m in _SKILL_PATTERN_CI.finditer(skill)]
    found += [m.group() for m in _SKILL_PATTERN_CS.finditer(skill)]
    return list(dict.fromkeys(found))


# Skills named inside a phrase count too: "Aurora PostgreSQL" is Aurora and
# PostgreSQL. Not the ones that need context, so "Apache Beam" is only Beam. Not
# names of two words, so "Lightning Web Components" is not Web Components.
_PHRASE_SKILLS = {
    phrase: [skill] + [
        s for s in _known_names_in(phrase) if s != skill and s not in _NEEDS_CONTEXT and " " not in s
    ]
    for phrase, skill in _PHRASES.items()
}


# Raised from 15 to 25 when the text index moved from `description` to
# `required_skills`. At 15, a job listing 20+ technologies had the tail
# truncated — measured at 218 jobs that mention React in the description but
# had it cut from required_skills, which would have made them unfindable by a
# React search once the index stopped covering description.
MAX_EXTRACTED_SKILLS = 25


# ── Work type and experience level ──

def detect_work_type(title: str, location: str, description: str) -> str:
    """Remote, Hybrid or On-site.

    The title and location decide first, then the first 500 characters of the
    description. On-site when nothing is said. Hybrid is checked before Remote,
    because hybrid jobs often mention remote days too."""
    text = f"{title} {location}"
    if HYBRID_RE.search(text):
        return "Hybrid"
    if REMOTE_RE.search(text):
        return "Remote"
    if ONSITE_RE.search(text):
        return "On-site"
    desc_head = description[:500] if description else ""
    if HYBRID_RE.search(desc_head):
        return "Hybrid"
    if REMOTE_RE.search(desc_head):
        return "Remote"
    if ONSITE_RE.search(desc_head):
        return "On-site"
    return "On-site"


def detect_experience(title: str, description: str) -> str:
    """Internship, Entry Level, Junior, Mid Level or Senior.

    The title decides first. Then, in the first 800 characters of the
    description, the first number of years, and after that the same words as in
    the title. Mid Level when nothing is found.

    Known weak spot: many jobs give the years later in the text, so they become
    Mid Level by mistake."""
    if _INTERN_RE.search(title):
        return "Internship"
    if _ENTRY_RE.search(title):
        return "Entry Level"
    if _JUNIOR_RE.search(title):
        return "Junior"
    if _SENIOR_RE.search(title):
        return "Senior"

    desc_head = description[:800] if description else ""
    m = _YEARS_RE.search(desc_head)
    if m:
        yrs = int(m.group(1))
        if yrs <= 1:
            return "Entry Level"
        if yrs <= 3:
            return "Junior"
        if yrs <= 6:
            return "Mid Level"
        return "Senior"

    if _INTERN_RE.search(desc_head):
        return "Internship"
    if _ENTRY_RE.search(desc_head):
        return "Entry Level"
    if _JUNIOR_RE.search(desc_head):
        return "Junior"
    if _SENIOR_RE.search(desc_head):
        return "Senior"

    return "Mid Level"


# ── Finding skills in job text ──

def _blank_non_skill(match: re.Match) -> str:
    """Hide wording from the not_skills list, unless a longer known name starts
    there: "Apache" goes in "Apache Kafka", but "Apache Iceberg" stays."""
    known = _ANY_SKILL.match(match.string, match.start())
    if known and known.end() > match.end():
        return match.group()
    return "\x00" * len(match.group())


def _skills_in_line(line: str, company: str) -> list[str]:
    """The skills that one line of job text really asks for.

    First every possible skill is collected, with two answers:
    - counts: the line itself shows that the skill is meant.
    - listable: not sure yet, but it counts when a skill beside it in the same
      list counts. In "Python, Go", Python confirms Go."""
    # Blank out wording that never means a skill, such as "Go-to-market".
    line = _NOT_SKILLS.sub(_blank_non_skill, line)
    found = []  # [start, end, skills, counts, may be confirmed by a neighbour]
    for m in _ANY_SKILL.finditer(line):
        text, start, end = m.group(), m.start(), m.end()
        phrase = _PHRASES.get(text.lower())
        skill = phrase or _EVERY_SKILL[text.lower()]
        exact = text == skill
        if phrase:
            counts = listable = True
        # A company's own name is everywhere in its postings, so it needs
        # context too: "experience with MongoDB", not "About MongoDB".
        elif skill in _NEEDS_CONTEXT or f" {skill.lower()} " in company:
            listable = (
                (exact or skill not in _NEEDS_CONTEXT)
                and line[start - 1:start] not in tuple("-&.'’")
                and not _JOINED.match(line, end)
            )
            counts = listable and bool(
                line.strip(" •\t") == text
                or _CUE_BEFORE.search(line[max(0, start - 60):start])
                or _CUE_AFTER.match(line, end)
                or (skill in _NEEDS_CONTEXT and _SKILL_WORD_AFTER.match(line, end))
            )
        # Every other skill counts, unless it is on the exact_name list and spelled
        # differently ("spark"). Then it needs a neighbour.
        else:
            counts = exact or skill not in _EXACT_NAME
            listable = counts or skill not in _CASE_SENSITIVE_SKILLS
        skills = _PHRASE_SKILLS[text.lower()] if phrase else [skill]
        found.append([start, end, skills, counts, listable])

    # A skill that counts confirms its neighbours in the same list, both ways.
    for pairs in (zip(found, found[1:]), zip(found[::-1], found[-2::-1])):
        for known, other in pairs:
            if known[3] and other[4] and not other[3]:
                left, right = sorted((known, other))
                other[3] = bool(_LIST_GAP.fullmatch(line, left[1], right[0]))

    return list(dict.fromkeys(s for f in found if f[3] for s in f[2]))


def skills_by_line(title: str, description: str, company: str = "") -> list[tuple[str, list[str]]]:
    """Each line of the job that names a skill, with its skills. Title first."""
    company = f" {(company or '').lower()} "
    lines = ((line.strip(), _skills_in_line(line, company)) for line in f"{title}\n{description}".split("\n"))
    return [(line, skills) for line, skills in lines if skills]


def merge_skills(skill_lines: list[tuple[str, list[str]]]) -> list[str]:
    """One list for the whole job: each skill once, in the order found, cut to
    MAX_EXTRACTED_SKILLS."""
    return list(dict.fromkeys(s for _, skills in skill_lines for s in skills))[:MAX_EXTRACTED_SKILLS]


def extract_required_skills(title: str, description: str, company: str = "") -> list[str]:
    """Both steps in one call. Only the tests use it: pipeline.py runs the steps
    separately, to drop text a company repeats in every job in between."""
    return merge_skills(skills_by_line(title, description, company))


def bake_required_skills(description: str, required_skills: list[str]) -> str:
    """Add the skills as a bullet list below the description."""
    if not required_skills:
        return description
    block = "Required skills:\n" + "\n".join(f"• {s}" for s in required_skills)
    return f"{description}\n\n{block}" if description else block
