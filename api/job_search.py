"""SQL for finding jobs: filters, resume matching, and the search box.

api/jobs.py uses three functions from here, and each returns one page of jobs plus
the total:
- `list_jobs`: all jobs, when there is no resume
- `match_jobs`: jobs that fit the skills of a resume
- `search_jobs`: the search box

User input only ever goes into the query's parameters, never into the SQL text.
"""
import re
from datetime import datetime, timezone, timedelta

from db.postgres import fetch_all
from ingestion.processing.enrich import canonical_skills

# Upper bounds on what one request may ask for, so it can't tie up the database.
MAX_SKILLS = 60
MAX_SKILL_CHARS = 60
MAX_SEARCH_WORDS = 10

_JOB_COLUMNS = ", ".join(
    f"j.{c}" for c in (
        "id", "source_id", "title", "company", "company_domain", "logo_url", "location",
        "apply_url", "description", "work_type", "experience_level", "required_skills",
        "posted_at", "expired_at",
    )
)

# ── Sort orders ──────────────────────────────────────────────────────────────
# `id` always comes last: without a tiebreaker, two jobs with equal keys can swap
# places between pages, and one of them is shown twice or never.
_NEWEST = "posted_at desc nulls last, id"

# People expect A-Z to mean letters first, ignoring case and leading symbols:
# "*Strello Health" belongs under S, and "037 PitchBook" after Z.
_NAME = "regexp_replace(company, '^[^0-9A-Za-z]+', '')"
_COMPANY_A_TO_Z = (
    f"({_NAME} ~ '^[0-9]'), "
    f"lower(coalesce(nullif({_NAME}, ''), company)) collate \"C\", id"
)


def order_by(sort: str | None, best_match: str | None = None) -> str:
    """`best_match` is the caller's own ranking. Without one, or for an unknown
    `sort` value, newest first is the sensible order."""
    if sort == "company":
        return _COMPANY_A_TO_Z
    if sort == "newest" or not best_match:
        return _NEWEST
    return f"{best_match}, {_NEWEST}"


# ── Filters ──────────────────────────────────────────────────────────────────

def _split(value: str, sep: str = r"[,|]") -> list[str]:
    """"Remote, Hybrid" -> [Remote, Hybrid]. Empty parts are left out."""
    return [s.strip() for s in re.split(sep, value) if s.strip()]


def location_tokens(raw: str) -> list[str]:
    """Same splitting that ingestion uses to fill `location_tokens`, so the
    picked "Bengaluru, India" gives exactly the stored bengaluru, india."""
    return list(dict.fromkeys(_split(raw.lower(), sep=r"[;,]")))


def build_filter(
    source: str | None = None,
    location: str | None = None,
    work_type: str | None = None,
    experience: str | None = None,
    posted: str | None = None,
) -> tuple[str, dict]:
    """Translate the UI's filters. Several values in one filter mean "any of
    these"; different filters must all match.

    Returns a `where` condition and its parameters. Expired jobs, kept only for
    people who saved them, are always left out."""
    where = ["j.expired_at is null"]
    params: dict = {}

    for column, name, value in (
        ("source_id", "sources", source),
        ("work_type", "work_types", work_type),
        ("experience_level", "levels", experience),
    ):
        values = _split(value) if value else []
        if values:
            where.append(f"j.{column} = any(%({name})s)")
            params[name] = values

    # Split on "|" only: the comma belongs to "Bengaluru, India". Every part of
    # one place must be present, so that doesn't match all of India.
    places = [t for t in map(location_tokens, _split(location or "", sep=r"\|")) if t]
    if places:
        options = []
        for i, tokens in enumerate(places):
            options.append(f"j.location_tokens @> %(place{i})s::text[]")
            params[f"place{i}"] = tokens
        where.append(f"({' or '.join(options)})")

    # Jobs are only kept for RETENTION_DAYS (30), so "month" gives all of them.
    days = {"today": 1, "week": 7, "month": 30}.get(posted)
    if days:
        # Lever gives no post date, so judge its jobs by when we first saw them.
        # Otherwise picking any date would hide them all.
        where.append(
            "(j.posted_at >= %(since)s or (j.posted_at is null and j.added_at >= %(since)s))"
        )
        params["since"] = datetime.now(timezone.utc) - timedelta(days=days)

    return " and ".join(where), params


# ── Running a query ──────────────────────────────────────────────────────────

def _run_page(matches: str, params: dict, order: str, skip: int, limit: int) -> tuple[list[dict], int]:
    """Return one page of jobs and the total, in a single round trip.

    `matches` selects id, posted_at, company and any ranking columns. Full rows
    are read only for the jobs on the page.
    """
    rows = fetch_all(
        f"""
        with matches as materialized ({matches}),
        page as (
          select id, row_number() over (order by {order}) as position
          from matches order by position
          limit %(limit)s offset %(skip)s
        )
        select t.total, {_JOB_COLUMNS}
        from (select count(*) as total from matches) t
        left join page on true
        left join public.jobs j on j.id = page.id
        order by page.position
        """,
        {**params, "limit": limit, "skip": skip},
    )
    # A page past the end still has one row, carrying only the total.
    return [r for r in rows if r["id"]], rows[0]["total"]


def list_jobs(filters: tuple[str, dict], sort: str | None, skip: int, limit: int):
    """All jobs that pass the filters."""
    where, params = filters
    matches = f"select j.id, j.posted_at, j.company from public.jobs j where {where}"
    return _run_page(matches, params, order_by(sort), skip, limit)


# ── Resume matching ──────────────────────────────────────────────────────────

def _word(text: str) -> str:
    """Regex for `text` as a whole word. "Java" must not match "JavaScript",
    and "C" must not match "C++". Works in both Python and Postgres."""
    return rf"(^|[^a-z0-9]){re.escape(text)}($|[^a-z0-9+#])"


def split_skills(skills: list[str]) -> tuple[list[str], list[str]]:
    """Sort the user's skills into names from our skill list, which jobs are
    tagged with, and the rest, which have to be looked for in the job text.
    "Microsoft Azure" becomes the tag "Azure"."""
    listed: list[str] = []
    unlisted: list[str] = []
    for skill in skills[:MAX_SKILLS]:
        skill = skill.replace("\x00", "")[:MAX_SKILL_CHARS].strip()
        if not re.search(r"\w", skill):
            continue
        tags = canonical_skills(skill)
        if tags:
            listed += tags
        else:
            unlisted.append(skill)
    return list(dict.fromkeys(listed)), list(dict.fromkeys(unlisted))


def matched_skills(job: dict, listed: list[str], unlisted: list[str]) -> list[str]:
    """Which of the user's skills this job asks for."""
    tags = set(job["required_skills"])
    text = f"{job['title']}\n{job['description'] or ''}"
    return [s for s in listed if s in tags] + [
        s for s in unlisted if re.search(_word(s), text, re.IGNORECASE)
    ]


def match_jobs(listed: list[str], unlisted: list[str], filters: tuple[str, dict],
               sort: str | None, skip: int, limit: int):
    """Jobs needing at least one of the skills, most matching skills first.

    `listed` and `unlisted` come from split_skills. Listed skills are compared with
    the job's skill tags, which is fast. The others are looked for in the text."""
    where, params = filters
    params = {**params, "listed": listed}
    score = "(select count(*) from unnest(j.required_skills) s where s = any(%(listed)s))"
    source = "public.jobs j"
    condition = "j.required_skills && %(listed)s::text[]"

    if unlisted:
        # Reading every job's text is the slow part, so do it once for all the
        # unlisted skills, and count them one by one only where that hit.
        words = [_word(s) for s in unlisted]
        params |= {"words": words, "any_word": "|".join(f"({w})" for w in words)}
        text = "(j.title || E'\\n' || coalesce(j.description, ''))"
        source += f" cross join lateral (select {text} ~* %(any_word)s as found offset 0) t"
        condition = f"({condition} or t.found)"
        score += (
            f" + case when t.found then (select count(*) from unnest(%(words)s::text[]) w"
            f" where {text} ~* w) else 0 end"
        )

    matches = (
        f"select j.id, j.posted_at, j.company, {score} as score"
        f" from {source} where {where} and {condition}"
    )
    return _run_page(matches, params, order_by(sort, "score desc"), skip, limit)


# ── Search box ───────────────────────────────────────────────────────────────

# Words Postgres leaves out of its index, so they can never match.
_IGNORED_WORDS = frozenset(
    "a an and any are as at be by can do for from has have how i if in into is it"
    " me my no not of on or our so than that the their them then there these they"
    " this to was we what when where which who why will with you your".split()
)


def search_words(query: str) -> list[str]:
    """The words of a search that are worth looking for: "The Node.js, C++ jobs"
    -> [node.js, c++, jobs]. Only a-z letters, digits and + # . are read."""
    words = []
    for word in re.findall(r"[a-z0-9+#.]+", query.lower()):
        word = word.rstrip(".")
        if re.search(r"[a-z0-9]", word) and word not in _IGNORED_WORDS:
            words.append(word)
    return list(dict.fromkeys(words))[:MAX_SEARCH_WORDS]


def _is_exact(word: str) -> bool:
    """Postgres drops symbols from words, so to its index C, C++ and C# are all
    "c". These are compared letter by letter instead."""
    return word == "c" or word.startswith(".") or "+" in word or "#" in word


def search_jobs(words: list[str], filters: tuple[str, dict], sort: str | None,
                skip: int, limit: int):
    """Jobs with the words in their title or skills. A word that is only in the
    description is noise ("developer" in a sales job's paragraph). Company names are
    not searched either.

    Title matches come first, then skill matches."""
    where, params = filters
    params = dict(params)
    title_hits, skill_hits, indexed, exact = [], [], [], []
    for i, word in enumerate(words):
        if _is_exact(word):
            params[f"w{i}"] = _word(word)
            title = f"(lower(j.title) ~ %(w{i})s)"
            skill = f"(lower(array_to_string(j.required_skills, ' ')) ~ %(w{i})s)"
            exact += [title, skill]
        else:
            # search_vector labels title words A and skill words B.
            params |= {f"w{i}a": f"'{word}':A", f"w{i}b": f"'{word}':B"}
            title = f"(j.search_vector @@ to_tsquery('english', %(w{i}a)s))"
            skill = f"(j.search_vector @@ to_tsquery('english', %(w{i}b)s))"
            indexed.append(f"'{word}'")
        title_hits.append(title)
        skill_hits.append(skill)

    any_word = list(exact)
    if indexed:
        params["indexed"] = " | ".join(indexed)
        any_word.append("j.search_vector @@ to_tsquery('english', %(indexed)s)")

    def add(conditions):
        return " + ".join(f"{c}::int" for c in conditions)

    either = [f"({t} or {s})" for t, s in zip(title_hits, skill_hits)]
    matches = f"""
        select * from (
          select j.id, j.posted_at, j.company, {add(title_hits)} as title_hits,
                 {add(skill_hits)} as skill_hits, {add(either)} as total_hits
          from public.jobs j
          where {where} and ({' or '.join(any_word)})
        ) hits where total_hits >= %(needed)s
    """
    order = order_by(sort, "title_hits desc, skill_hits desc, total_hits desc")

    # From three words up, most must match. If nothing does, settle for any one.
    needed = 1 if len(words) <= 2 else len(words) - 1
    jobs, total = _run_page(matches, {**params, "needed": needed}, order, skip, limit)
    if total == 0 and needed > 1:
        jobs, total = _run_page(matches, {**params, "needed": 1}, order, skip, limit)
    return jobs, total
