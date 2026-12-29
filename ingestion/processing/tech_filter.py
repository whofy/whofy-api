"""Decide whether a job is a tech job, by looking for known words.

pipeline.py drops every job for which `is_tech_job` says False. To let a kind of
job in or keep it out, add a word to one of the two lists below.
"""
import re

# In both lists, [\s-]? means a space, a hyphen or nothing: "full stack",
# "full-stack" and "fullstack" all match.

# One of these words makes it a tech job. "engineer" alone is enough, so
# "Mechanical Engineer" passes too.
#
# Known weak spot: the \b at the end needs a letter or digit before it, so "c++"
# and "c#" never match on their own. ".net" has the same problem at its start.
_TECH_WHITELIST = re.compile(
    r"\b(?:"
    r"software|developer|engineer|engineering|programmer|coding|"
    r"frontend|front[\s-]?end|backend|back[\s-]?end|fullstack|full[\s-]?stack|"
    r"devops|dev[\s-]?ops|sre|site[\s-]?reliability|"
    r"data[\s-]?(?:scientist|engineer|analyst|architect)|"
    r"machine[\s-]?learning|ml[\s-]?engineer|ai[\s-]?engineer|"
    r"cloud|infrastructure|platform[\s-]?engineer|"
    r"security[\s-]?engineer|cybersecurity|infosec|"
    r"qa|quality[\s-]?assurance|test[\s-]?engineer|sdet|automation[\s-]?engineer|"
    r"mobile[\s-]?(?:developer|engineer)|ios[\s-]?(?:developer|engineer)|android[\s-]?(?:developer|engineer)|"
    r"web[\s-]?developer|ui[\s-]?(?:developer|engineer)|ux[\s-]?(?:designer|researcher|engineer)|"
    r"product[\s-]?(?:manager|owner|designer)|technical[\s-]?(?:program|project)[\s-]?manager|"
    r"scrum[\s-]?master|agile[\s-]?coach|"
    r"system[\s-]?(?:admin|administrator|engineer|architect)|"
    r"network[\s-]?engineer|database[\s-]?(?:admin|administrator|engineer)|dba|"
    r"solutions[\s-]?architect|technical[\s-]?architect|"
    r"embedded[\s-]?(?:engineer|developer)|firmware|"
    r"blockchain|smart[\s-]?contract|web3|"
    r"it[\s-]?(?:manager|analyst|support|specialist|administrator|consultant|coordinator)|"
    r"technical[\s-]?(?:lead|writer|support|consultant)|tech[\s-]?lead|"
    r"release[\s-]?engineer|build[\s-]?engineer|"
    r"data[\s-]?(?:ops|pipeline)|etl|bi[\s-]?(?:developer|analyst|engineer)|"
    r"game[\s-]?developer|graphics[\s-]?(?:programmer|engineer)|"
    r"nlp|computer[\s-]?vision|robotics[\s-]?engineer|"
    r"erp|sap[\s-]?(?:consultant|developer|analyst)|salesforce|"
    r"help[\s-]?desk|desktop[\s-]?support|"
    r"(?:python|java|golang|rust|ruby|php|react|angular|vue|node|\.net|c\+\+|c#|swift|kotlin)"
    r")\b",
    re.IGNORECASE,
)

# One of these words in the title keeps the job out, even next to a tech word.
#
# Known weak spots: "Software Engineer, Accounting" is dropped too. And only
# whole words match, so the word starts "veterinar", "radiolog" and "culinar"
# never match anything.
_NON_TECH_BLACKLIST = re.compile(
    r"\b(?:"
    r"nurse|nursing|physician|doctor|surgeon|pharmacist|therapist|"
    r"dentist|dental|veterinar|optometrist|radiolog|"
    r"medical[\s-]?(?:assistant|technician|officer|director|billing)|"
    r"clinical[\s-]?(?:research|trial|coordinator|specialist)|"
    r"registered[\s-]?nurse|lpn|rn[\s-]|cna[\s-]|"
    r"accountant|accounting|bookkeeper|auditor|tax[\s-]?(?:manager|analyst|specialist)|"
    r"financial[\s-]?(?:advisor|planner|controller)|cpa[\s-]|"
    r"attorney|lawyer|paralegal|legal[\s-]?(?:assistant|counsel|secretary)|"
    r"chef|cook|sous[\s-]?chef|pastry|culinar|"
    r"truck[\s-]?driver|cdl|forklift|warehouse[\s-]?(?:associate|worker)|"
    r"janitor|custodian|housekeeper|cleaning|"
    r"cashier|retail[\s-]?(?:associate|clerk|sales)|store[\s-]?(?:manager|associate)|"
    r"barista|waiter|waitress|bartender|host(?:ess)?|busser|"
    r"plumber|electrician|hvac|carpenter|welder|mechanic|"
    r"real[\s-]?estate|mortgage[\s-]?(?:loan|officer)|"
    r"social[\s-]?worker|counselor|psychologist|"
    r"teacher|professor|tutor|instructor|"
    r"police|firefighter|correctional[\s-]?officer|"
    r"insurance[\s-]?(?:agent|adjuster|underwriter)|"
    r"loan[\s-]?(?:officer|processor)|bank[\s-]?teller|"
    r"receptionist|administrative[\s-]?assistant|office[\s-]?(?:manager|clerk)|"
    r"construction[\s-]?(?:worker|manager|superintendent)|"
    r"speech[\s-]?(?:pathologist|therapist)|occupational[\s-]?therapist|"
    r"physical[\s-]?therapist|chiropractor"
    r")\b",
    re.IGNORECASE,
)


def is_tech_job(title: str, description: str = "") -> bool:
    """True when the job looks like a tech job.

    The title decides first. When it has no word from either list, a tech word in
    the first 500 characters of the description is enough.

    Known weak spot: that lets in jobs such as "Account Executive", when the
    text begins with what the company builds.
    """
    if _NON_TECH_BLACKLIST.search(title):
        return False
    if _TECH_WHITELIST.search(title):
        return True
    if description and _TECH_WHITELIST.search(description[:500]):
        return True
    return False
