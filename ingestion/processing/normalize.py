"""Turn a job's HTML into plain text.

Each job needs two versions of its description:
- `strip_html`: a short one to show on the site, the first real paragraph and up
  to 5 bullets.
- `full_text`: a long one that is not saved. pipeline.py reads the skills, work
  type and experience level from it.

Lever sends its text in separate parts, so its fetcher builds both versions
itself with `first_paragraph` and `extract_bullets`.
"""
import html as html_lib

from bs4 import BeautifulSoup

BLOCK_TAGS = ["p", "li", "h1", "h2", "h3", "h4", "h5", "h6"]
MAX_BULLETS = 5
# Anything shorter is probably a heading ("About us"), not a real paragraph.
MIN_PARA_CHARS = 40


def _unescape(raw: str) -> str:
    """Turn codes like `&lt;p&gt;` back into `<p>`.

    Some sources encode their HTML more than once, so repeat until nothing
    changes, at most 5 times."""
    if not raw:
        return ""
    unescaped = raw
    for _ in range(5):
        prev = unescaped
        unescaped = html_lib.unescape(prev)
        if unescaped == prev:
            break
    return unescaped


def _parse_lines(raw: str) -> list[str]:
    """One line per paragraph, heading or list item. List items start with "• ".

    Text outside those tags, such as directly in a <div>, is left out. A <p>
    inside an <li> is read twice: once as the bullet, once as a paragraph."""
    unescaped = _unescape(raw)
    if not unescaped:
        return []
    soup = BeautifulSoup(unescaped, "html.parser")
    lines = []
    for el in soup.find_all(BLOCK_TAGS):
        text = el.get_text(" ", strip=True)
        if not text:
            continue
        lines.append(f"• {text}" if el.name == "li" else text)
    return lines


def _flatten(raw: str) -> str:
    """All the text in one line. Used when the HTML has none of the BLOCK_TAGS."""
    unescaped = _unescape(raw)
    if not unescaped:
        return ""
    soup = BeautifulSoup(unescaped, "html.parser")
    return soup.get_text(separator=" ", strip=True)


def full_text(raw: str) -> str:
    """Every line of the description, for finding skills and the like."""
    lines = _parse_lines(raw)
    return "\n".join(lines) if lines else _flatten(raw)


def strip_html(raw: str) -> str:
    """Short description for the site. It does more than remove tags: it also cuts
    the text down, see `_summarize`."""
    if not raw:
        return ""
    lines = _parse_lines(raw)
    if not lines:
        return _flatten(raw)
    return "\n".join(_summarize(lines))


def first_paragraph(text: str, min_chars: int = MIN_PARA_CHARS) -> str:
    """First line of plain text long enough to be a real paragraph. If there is
    none, the first 500 characters."""
    for para in text.split("\n"):
        para = para.strip()
        if len(para) >= min_chars:
            return para
    return text.strip()[:500]


def extract_bullets(html: str, max_bullets: int = MAX_BULLETS) -> list[str]:
    """The first list items in the HTML, each starting with "• "."""
    if not html:
        return []
    soup = BeautifulSoup(html_lib.unescape(html), "html.parser")
    bullets = []
    for li in soup.find_all("li"):
        text = li.get_text(" ", strip=True)
        if text:
            bullets.append(f"• {text}")
        if len(bullets) >= max_bullets:
            break
    return bullets


def _summarize(lines: list[str]) -> list[str]:
    """Keep the first real paragraph and the first list, up to MAX_BULLETS bullets.

    Stops at the first normal line after a bullet, because that is where the
    first list ends.

    Known weak spot: with a <p> inside each <li>, the repeated line looks like
    the end of the list, so only one bullet is kept (most Ashby jobs)."""
    out = []
    took_para = False
    bullets = 0
    in_bullets = False

    for line in lines:
        is_bullet = line.startswith("• ")
        if is_bullet:
            if bullets >= MAX_BULLETS:
                continue
            out.append(line)
            bullets += 1
            in_bullets = True
        else:
            if in_bullets:
                break
            if not took_para and len(line) >= MIN_PARA_CHARS:
                out.append(line)
                took_para = True

    return out
