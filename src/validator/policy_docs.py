"""Parses the policy documents into a rule index: rule ID, title, text, document."""

import re
from dataclasses import dataclass
from pathlib import Path

# A rule starts at a bold heading such as "**ALC-01 — Alcohol requires ... context.**".
_RULE_HEADING = re.compile(r"\*\*([A-Z]+-\d{2}) — (.+?)\.\*\*")
_SECTION_HEADING = re.compile(r"^#{1,6} ", re.MULTILINE)


@dataclass(frozen=True)
class DocRule:
    rule_id: str
    title: str
    text: str  # the rule from its heading to the next rule or section, as plain text
    doc: str  # file name of the policy document
    lead: str  # the rule's first paragraph, with its Markdown emphasis kept


def plain(text: str) -> str:
    """Strip Markdown emphasis marks and collapse whitespace, so quotes compare word for word."""
    return " ".join(text.replace("*", "").split())


def parse_policy_docs(docs_dir: Path) -> dict[str, DocRule]:
    """Index every rule in every ``*.md`` file under ``docs_dir`` by rule ID."""
    rules: dict[str, DocRule] = {}
    for path in sorted(docs_dir.glob("*.md")):
        text = path.read_text(encoding="utf-8")
        headings = list(_RULE_HEADING.finditer(text))
        sections = [m.start() for m in _SECTION_HEADING.finditer(text)]
        for index, heading in enumerate(headings):
            # The rule's text ends at the next rule, the next section heading, or the end of the file.
            ends = [len(text)]
            if index + 1 < len(headings):
                ends.append(headings[index + 1].start())
            ends.extend(s for s in sections if s > heading.start())
            body = text[heading.start() : min(ends)]
            rule_id = heading.group(1)
            if rule_id in rules:
                raise ValueError(f"{rule_id} is defined in both {rules[rule_id].doc} and {path.name}")
            rules[rule_id] = DocRule(
                rule_id=rule_id,
                title=plain(heading.group(2)),
                text=plain(body),
                doc=path.name,
                lead=re.split(r"\n\s*\n", body, maxsplit=1)[0],
            )
    return rules
