import re
from pathlib import Path
import yaml

REMOTE_RE = re.compile(r"\bremote\b", re.IGNORECASE)
HYBRID_RE = re.compile(r"\bhybrid\b", re.IGNORECASE)
ONSITE_RE = re.compile(r"\b(?:on[\s-]?site|in[\s-]?office|in[\s-]?person)\b", re.IGNORECASE)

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

_SKILL_PATTERN_CI = re.compile(
    r"(?<![a-zA-Z0-9_])(?:" + "|".join(re.escape(s) for s in sorted(_CASE_INSENSITIVE_SKILLS, key=len, reverse=True)) + r")(?![a-zA-Z0-9_+#])",
    re.IGNORECASE,
)
_SKILL_PATTERN_CS = re.compile(
    r"(?<![a-zA-Z0-9_])(?:" + "|".join(re.escape(s) for s in sorted(_CASE_SENSITIVE_SKILLS, key=len, reverse=True)) + r")(?![a-zA-Z0-9_+#])",
)

_SKILL_CANONICAL = {s.lower(): s for s in _UNIQUE_SKILLS}

_EVERY_SKILL = _SKILL_CANONICAL | {s.lower(): s for s in _CASE_SENSITIVE_SKILLS}

# ── Telling skills from ordinary words in job text ──
# "Go", "Excel" and "less" are skills and everyday words. Job text only gets
# the tag when the spelling or the words around it say the skill is meant.
_EXACT_NAME = frozenset(_skills_data['exact_name'])
_NEEDS_CONTEXT = frozenset(_skills_data['needs_context'])
_PHRASES = {p.lower(): skill for skill, ps in _skills_data['phrases'].items() for p in ps}
_NOT_SKILLS = re.compile(r"\b(?:" + "|".join(_skills_data['not_skills']) + r")\b")

_ANY_SKILL = re.compile(
    r"(?<![a-zA-Z0-9_])(?:"
    + "|".join(re.escape(s) for s in sorted(_EVERY_SKILL.keys() | _PHRASES.keys(), key=len, reverse=True))
    + r")(?![a-zA-Z0-9_+#])",
    re.IGNORECASE,
)

# What can stand between two skills of one list: "Python, Go", "C and/or Rust",
# or one name we don't know between commas: "Kafka, Valkey, Aurora".
_JOINER = r"(?:[\s,;/|+&()•:]|\b(?:and|or|e\.g\.|eg|like|such as|etc)\b\.?)"
_LIST_GAP = re.compile(rf"{_JOINER}+(?:[\w.+#-]+(?: [\w.+#-]+)?\s*[,/]{_JOINER}*)?", re.IGNORECASE)

_CUE_BEFORE = re.compile(
    r"\b(?:experienced?|proficien\w+|fluen\w+|expertise|expert|skills?|skilled|knowledge|familiar\w*|"
    r"programming|coding|scripting|written|built|languages?|frameworks?|tools?)"
    r"\s+(?:in|with|of|like|such as|including)[\s:(]+(?:e\.g\.,?\s*)?$|\busing\s+$",
    re.IGNORECASE,
)
_CUE_AFTER = re.compile(r"\s+(?:programming|(?:programming )?languages?|scripting|codebase|framework)\b", re.IGNORECASE)
# "C-level", "R&D", "D.C.": part of a longer word. "Go-based" is still Go.
_JOINED = re.compile(r"[-&.'’](?!based\b|like\b|lang\b)\w")


def canonical_skills(skill: str) -> list[str]:
    """The names our skill list uses for one skill written by a person or the
    resume parser: "react" -> [React], "AWS Bedrock" -> [AWS, Bedrock].
    Empty when the list doesn't have it."""
    exact = _EVERY_SKILL.get(skill.strip().lower())
    if exact:
        return [exact]
    # Already known to be a skill, so unlike in job text no context is needed.
    skill = _NOT_SKILLS.sub(" ", skill)
    found = [_SKILL_CANONICAL[m.group().lower()] for m in _SKILL_PATTERN_CI.finditer(skill)]
    found += [m.group() for m in _SKILL_PATTERN_CS.finditer(skill)]
    return list(dict.fromkeys(found))


# Raised from 15 to 25 when the text index moved from `description` to
# `required_skills`. At 15, a job listing 20+ technologies had the tail
# truncated — measured at 218 jobs that mention React in the description but
# had it cut from required_skills, which would have made them unfindable by a
# React search once the index stopped covering description.
MAX_EXTRACTED_SKILLS = 25


def detect_work_type(title: str, location: str, description: str) -> str:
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


def _skills_in_line(line: str, company: str) -> list[str]:
    line = _NOT_SKILLS.sub(lambda m: "\x00" * len(m.group()), line)
    found = []  # [start, end, skill, counts, may be confirmed by a neighbour]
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
            )
        else:
            counts = exact or skill not in _EXACT_NAME
            listable = counts or skill not in _CASE_SENSITIVE_SKILLS
        found.append([start, end, skill, counts, listable])

    # A skill that counts confirms its neighbours in the same list, both ways.
    for pairs in (zip(found, found[1:]), zip(found[::-1], found[-2::-1])):
        for known, other in pairs:
            if known[3] and other[4] and not other[3]:
                left, right = sorted((known, other))
                other[3] = bool(_LIST_GAP.fullmatch(line, left[1], right[0]))

    return list(dict.fromkeys(f[2] for f in found if f[3]))


def skills_by_line(title: str, description: str, company: str = "") -> list[tuple[str, list[str]]]:
    """Each line of the job that names a skill, with its skills. Title first."""
    company = f" {(company or '').lower()} "
    lines = ((line.strip(), _skills_in_line(line, company)) for line in f"{title}\n{description}".split("\n"))
    return [(line, skills) for line, skills in lines if skills]


def merge_skills(skill_lines: list[tuple[str, list[str]]]) -> list[str]:
    return list(dict.fromkeys(s for _, skills in skill_lines for s in skills))[:MAX_EXTRACTED_SKILLS]


def extract_required_skills(title: str, description: str, company: str = "") -> list[str]:
    return merge_skills(skills_by_line(title, description, company))


def bake_required_skills(description: str, required_skills: list[str]) -> str:
    if not required_skills:
        return description
    block = "Required skills:\n" + "\n".join(f"• {s}" for s in required_skills)
    return f"{description}\n\n{block}" if description else block
