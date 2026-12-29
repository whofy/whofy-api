"""Turns the raw locations of all jobs into a clean list for the Location filter.

`clean_location_names` is the main function, used by /api/locations. It only
decides what the list shows. The jobs keep the location that storage.py saved.

It works by leaving things out: whatever does not look like a place is dropped, so
the list stays clean, but now and then a real place is missing.
"""
import re

# Countries that scrapers write in multiple string forms. Normalized so
# "USA", "U.S.A.", "United States of America" all fold into one dropdown row.
_COUNTRY_ALIASES = {
    "usa": "United States",
    "u.s.a.": "United States",
    "u.s.": "United States",
    "us": "United States",
    "united states of america": "United States",
    "america": "United States",
    "uk": "United Kingdom",
    "u.k.": "United Kingdom",
    "great britain": "United Kingdom",
    "gb": "United Kingdom",
    "uae": "United Arab Emirates",
    "u.a.e.": "United Arab Emirates",
}

# Country names, canonical form. Used to detect entries where the first
# comma-part is a country (reversed "Country, City" order — junk).
_KNOWN_COUNTRIES = {
    "united states", "united kingdom", "united arab emirates",
    "canada", "india", "germany", "france", "spain", "italy",
    "netherlands", "belgium", "sweden", "norway", "denmark", "finland",
    "poland", "portugal", "ireland", "australia", "new zealand",
    "singapore", "japan", "south korea", "china", "hong kong", "taiwan",
    "brazil", "argentina", "mexico", "colombia", "chile", "peru",
    "israel", "south africa", "egypt", "nigeria", "kenya", "morocco",
    "philippines", "indonesia", "malaysia", "thailand", "vietnam",
    "pakistan", "bangladesh", "sri lanka", "turkey", "russia", "ukraine",
    "romania", "czech republic", "hungary", "austria", "switzerland",
    "greece", "estonia", "latvia", "lithuania", "bulgaria", "slovakia",
    "slovenia", "croatia", "serbia", "iceland", "malta", "luxembourg",
    "cyprus", "afghanistan", "saudi arabia", "qatar", "kuwait", "bahrain",
    "oman", "jordan", "lebanon", "iceland",
}

# Rejected outright — work-type words, not places.
_WORK_TYPE_WORDS = {
    "remote", "hybrid", "onsite", "on-site", "on site",
    "anywhere", "worldwide", "flexible", "n/a", "na",
}

# Strip work-type prefixes off the raw location before we parse it as
# geography. Handles "Remote — United States", "Remote (India)",
# "Hybrid / London", "Onsite: Berlin".
_WORK_TYPE_PREFIX_RE = re.compile(
    r"^\s*(?:remote|hybrid|on[-\s]?site|onsite|fully\s+remote)"
    r"\s*[—\-\(\)/:,]+\s*",
    re.IGNORECASE,
)

# Junk we never want to display as a location option: URLs, HTML entities,
# code brackets, marketing prefixes, multi-region joiners like " / " and
# " & ", and Adzuna-style source codes like "US.VA.RESTON".
_LOC_JUNK_RE = re.compile(
    r"https?://|\.com\b|\.net\b|\.io\b|\.dev\b|&#|&amp|&quot|&lt|&gt"
    r"|[*{}\[\]?!]"
    r"|[/&|]|\bor\b|\.{2,}"
    r"|^[A-Z]{2,4}\.[A-Z]{2,}",
    re.IGNORECASE,
)

# Words that mean the raw string is a job title, marketing text, or a
# generic placeholder rather than a place.
_NOT_A_PLACE_WORDS = {
    "engineer", "developer", "designer", "manager", "analyst", "scientist",
    "specialist", "consultant", "architect", "lead", "director",
    "product", "senior", "junior", "intern", "software",
    "multiple", "various", "any", "all", "here", "add", "posting",
}


def _titlecase_place(part: str) -> str:
    """'united states' → 'United States'. Preserves uppercase acronyms
    ('USA', 'UK') and existing 2-letter state codes ('CA', 'NY')."""
    if not part:
        return part
    # Country alias first — canonicalizes "usa" → "United States" etc.
    lower = part.strip().lower()
    if lower in _COUNTRY_ALIASES:
        return _COUNTRY_ALIASES[lower]
    upper_words = {"usa", "uk", "uae", "eu"}
    out = []
    for w in part.split():
        wl = w.lower()
        if wl in upper_words:
            out.append(w.upper())
        elif len(w) == 2 and w.isalpha() and w.isupper():
            out.append(w)  # keep state codes like "CA", "NY"
        else:
            out.append(w.capitalize())
    return " ".join(out)


def _clean_location_display(raw: str) -> str | None:
    """Turn a raw scraped location into a clean 'City, Country' string, or
    None to drop. Rejects addresses, work-type-only strings, and junk.

        "Chicago, IL, United States"  → "Chicago, United States"
        "Remote (India)"              → "India"
        "100% Remote"                 → None

    Known weak spots:
    - Real places that are dropped: "Portland, OR" ("or" counts as a word), and
      names that start with a letter like Ø or Ł.
    - "Chicago, IL, USA" is shown as "Chicago, United States", but the job is saved
      with "USA". So picking that place does not find the job.
    """
    if not raw:
        return None
    s = raw.strip()
    # Strip leading "Remote — ", "Hybrid / ", "Onsite: " prefixes AND leading
    # noise like brackets, quotes, dollar signs, slashes.
    prev = None
    while prev != s:
        prev = s
        s = _WORK_TYPE_PREFIX_RE.sub("", s).strip(" -—:()/,\"'`$#~|\\")
    if not s or len(s) < 2 or len(s) > 80:
        return None
    if _LOC_JUNK_RE.search(s):
        return None
    # Reject street addresses / marketing counts ("1530 FM 973 Taylor",
    # "10 Locations", "100% Remote") — never a real place name.
    if s[0].isdigit():
        return None
    # First character must be an ASCII letter — anything else is junk
    # fragments like "$175", "/^full", "√ Remote", or CJK/mojibake noise.
    if not ('a' <= s[0].lower() <= 'z'):
        return None
    # If the string reads like a job title / marketing placeholder rather
    # than a place, drop it. Checks whole-word matches to avoid killing
    # real names ("Product Way" the street would be gone, but so would
    # "AI Product Engineer" the job title — the latter is far more common).
    low = s.lower()
    if any(re.search(rf"\b{re.escape(w)}\b", low) for w in _NOT_A_PLACE_WORDS):
        return None
    # Catch scraper mishaps where "Remote" was concatenated straight into
    # description text ("Remotelegion Is Building A Platform..."). The
    # earlier work-type check requires a word boundary; this one doesn't.
    for prefix in ("remote", "hybrid", "onsite"):
        if low.startswith(prefix) and (len(s) == len(prefix) or not s[len(prefix)].isspace()):
            # Real place would have a space or punctuation after; if the
            # next char is another letter, it's fused garbage.
            if len(s) > len(prefix) and s[len(prefix)].isalpha():
                return None
    # Sentence-like entries are never place names. Real "City, State,
    # Country" caps out around 6 words; anything longer is description text.
    if len(s.split()) > 6:
        return None
    if s.lower() in _WORK_TYPE_WORDS:
        return None
    # Reject entries whose lower-case body contains work-type words —
    # "Remote India", "Chicago Or Remote", "Hybrid Or Remote", "Onsite/hybrid"
    # are all noise, not places we want in the dropdown. Real cities named
    # "Remote" or "Hybrid" don't exist.
    low = s.lower()
    if any(re.search(rf"\b{re.escape(w)}\b", low) for w in _WORK_TYPE_WORDS):
        return None
    # Split into comma parts. Common shapes:
    #   "Chicago, IL"                    → City, State
    #   "Bengaluru, India"               → City, Country
    #   "Chicago, IL, USA"               → City, State, Country
    #   "Chicago, IL, United States"     → City, State, Country
    parts = [p.strip() for p in s.split(",") if p.strip()]
    if not parts:
        return None
    # Any single part that's itself a work-type word gets dropped.
    parts = [p for p in parts if p.lower() not in _WORK_TYPE_WORDS]
    if not parts:
        return None
    # Normalize each part (country aliases + case).
    parts = [_titlecase_place(p) for p in parts]
    # Reject reversed-order entries where the FIRST part is a country name
    # ("United States, Atlanta", "Afghanistan, United Arab Emirates",
    # "United States, India" — dual-country blobs or bad ordering). Real
    # "City, Country" always has the city first.
    if parts[0].lower() in _KNOWN_COUNTRIES and len(parts) > 1:
        # Single-country entries would have `len(parts) == 1` and never hit
        # this branch, so "United States" alone still passes.
        return None
    # Prefer City + Country (first + last) when we have 3+ parts, so
    # "Chicago, IL, United States" collapses with "Chicago, United States"
    # instead of leaking a separate "Chicago, IL, United States" row.
    if len(parts) >= 3:
        return f"{parts[0]}, {parts[-1]}"
    if len(parts) == 2:
        return f"{parts[0]}, {parts[1]}"
    return parts[0]


def clean_location_names(raw_values: list[str]) -> list[str]:
    """Every place once, sorted: "Pune, India", or a country alone."""
    seen: set[str] = set()
    for raw in raw_values:
        # Some sources join multiple locations with ";" — split those out.
        for chunk in raw.split(";"):
            cleaned = _clean_location_display(chunk)
            if cleaned:
                seen.add(cleaned)
    # Dedupe city-only rows when a "city, country" form of the same city
    # exists — e.g. drop "Las Vegas" if "Las Vegas, United States" is present.
    # But keep single-token COUNTRIES like "United States" alone: something
    # is a country (not a city being deduped) if it also shows up as the
    # last comma-part of another entry.
    first_parts = {v.split(",")[0].strip().lower() for v in seen if "," in v}
    last_parts  = {v.split(",")[-1].strip().lower() for v in seen if "," in v}
    city_only = first_parts - last_parts
    seen = {v for v in seen if "," in v or v.strip().lower() not in city_only}
    return sorted(seen)
