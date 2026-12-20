"""Presentation helpers shared by ARIA's verified record responses."""
import datetime as dt
import re


def date_label(value):
    if isinstance(value, dt.datetime):
        return f"{date_label(value.date())}, {value.strftime('%I:%M %p').lstrip('0')}"+(f" {value.tzname()}" if value.tzinfo else "")
    if isinstance(value, dt.date):
        return f"{value:%B} {value.day}, {value.year}"
    try:
        raw = str(value)
        if re.fullmatch(r"\d{4}-\d{2}", raw):
            return dt.date.fromisoformat(raw+"-01").strftime("%B %Y")
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
            return date_label(dt.date.fromisoformat(raw))
        if re.match(r"^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}", raw):
            return date_label(dt.datetime.fromisoformat(raw))
    except ValueError:
        pass
    return str(value)


def date_range(start, end):
    first,last=date_label(start),date_label(end)
    return first if first==last else f"{first} – {last}"


def quantity(count, singular, plural=None):
    return f"{count} {singular if count==1 else (plural or singular+'s')}"


def table(headers, rows):
    """Markdown format with literal pipe/newline characters kept inside cells."""
    def cell(value):
        return str(value).replace("\\","\\\\").replace("|","\\|").replace("\r"," ").replace("\n"," ")
    line=lambda values: "| "+" | ".join(map(cell,values))+" |"
    return "\n".join([line(headers),line(["---"]*len(headers)),*(line(row) for row in rows)])
