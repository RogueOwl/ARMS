#!/usr/bin/env python3
"""Change the compliance checklist, which ARMS only ships encrypted.

    scripts/compliance.py export FILE   write it as readable JSON
    scripts/compliance.py check FILE    check every reference against the PDFs
    scripts/compliance.py seal FILE     check it, then encrypt it into arms/compliance.dat

It needs the PDFs in arms.compliance.DOCUMENTS, and `check` the other
publications it refers to as well, in --publications. The JSON is as sensitive
as those are, and this repository is public, so it's refused inside it.

A reference is {190-11|3-8d(1)|25|words from there}: publication, paragraph,
page of the PDF, and words that `check` must find in that paragraph on that
page. {#Title} stands for the number of the check with that title. Changing a
title loses the results saved for that check.

A check's "every" is the number of months until it's due again. Without one it
isn't on a schedule, as for those done daily, weekly or when something happens.
A guide with "print": true can be printed after the shortcomings.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from arms import compliance  # noqa: E402


def normalize(text: str) -> str:
    # pdftotext is unpredictable about spaces and hyphens.
    text = text.translate(str.maketrans("\u2010\u2011\u2012\u2013\u2014\u2018\u2019\u201c\u201d", "-----''\"\""))
    return re.sub(r"[\s\-]", "", text).lower()


def paragraphs(path: Path) -> list[tuple[int, str, str]]:
    """(page, paragraph it's in, text) of each line of a regulation."""
    text = subprocess.run(["pdftotext", "-q", "-enc", "UTF-8", str(path), "-"], capture_output=True, check=True)
    levels = ["", "", "", ""]  # such as 3-8, d, (1), (a)
    lines = []
    blocks = text.stdout.decode("utf-8", "replace").translate(str.maketrans("\u2010\u2011\u2012\u2013\u2014", "-----"))
    for page, content in enumerate(blocks.split("\f"), start=1):
        for line in content.split("\n"):
            contents = page < 9 and re.search(r"page \d+\b", line)
            if not contents and (match := re.match(r"([0-9A-Z]{1,2}) ?- ?(\d+)\. ", line)):
                levels = [f"{match[1]}-{match[2]}", "", "", ""]
            elif line.startswith("Glossary") and page > 20:
                levels = ["Glossary", "", "", ""]
            elif levels[0] != "Glossary":
                if match := re.match(r"([a-z])\. ", line):
                    levels[1:] = [match[1], "", ""]
                elif match := re.match(r"\((\d+)\) ", line):
                    levels[2:] = [f"({match[1]})", ""]
                elif match := re.match(r"\(([a-z]{1,2})\) ", line):
                    levels[3:] = [f"({match[1]})"]
            lines.append((page, "".join(levels), normalize(line)))
            # A heading that ended up behind other text, but not a mention of a paragraph.
            inside = re.findall(r"(?<!and )(?<!paragraphs )(?<!paragraph )(?<=\S )([A-Z0-9]{1,2}) ?- ?(\d+)\. (?=[A-Z])", line)
            if inside and not contents:
                levels = ["-".join(inside[-1]), "", "", ""]
    return lines


def check(data: dict, folder: Path) -> list[str]:
    checklist = compliance.Checklist(b"", data)
    problems = []
    titles = {item.title for item in checklist.items}
    source = json.dumps(data, ensure_ascii=False)
    problems += [f"No check is called {title!r}" for title in re.findall(r"\{#([^{}]+)\}", source) if title not in titles]
    if len(titles) != len(checklist.items):
        problems.append("Two checks have the same title")
    problems += [
        f"{item.title}: \"every\" must be a number of months"
        for item in checklist.items
        if type(item.every) is not int or item.every < 0
    ]
    texts: dict[str, list] = {}
    for reference in checklist.references(_strings(data)):
        name = checklist.describe(reference)
        if reference.publication not in texts:
            path = checklist.find_publication(folder, reference)
            texts[reference.publication] = paragraphs(path) if path else []
        lines = texts[reference.publication]
        # A paragraph may run over several lines.
        found = "".join(text for page, paragraph, text in lines if (page, paragraph) == (reference.page, reference.paragraph))
        if normalize(reference.phrase) not in found:
            problems.append(f"{name}: not found there: {reference.phrase!r}")
    return problems


def _strings(value) -> str:
    if isinstance(value, dict):
        return " ".join(map(_strings, value.values()))
    if isinstance(value, list):
        return " ".join(map(_strings, value))
    return str(value)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=["export", "check", "seal"])
    parser.add_argument("file", type=Path)
    parser.add_argument("--publications", type=Path, default=Path("/opt/arms/publications"))
    args = parser.parse_args()
    if REPO in args.file.resolve().parents:
        sys.exit("Keep that file outside the repository, which is public.")
    if args.action == "export":
        try:
            key = compliance.document_key(args.publications)
        except compliance.Locked as exc:
            sys.exit(str(exc))
        packed = compliance.unseal(key, compliance.DATA.read_bytes(), "checklist")
        data = json.loads(compliance.zlib.decompress(packed))
        with open(args.file, "x", opener=lambda path, flags: os.open(path, flags, 0o600), encoding="utf-8") as file:
            json.dump(data, file, indent=1, ensure_ascii=False)
        return
    data = json.loads(args.file.read_text(encoding="utf-8"))
    problems = check(data, args.publications)
    if problems:
        sys.exit("\n".join(problems))
    print("Every reference is right.")
    if args.action == "seal":
        try:
            compliance.write(args.publications, data)
        except compliance.Locked as exc:
            sys.exit(str(exc))
        print(f"Wrote {compliance.DATA}")


if __name__ == "__main__":
    main()
