"""Convert compiled PDF manuscripts into multi-part Markdown files for the dealt paper decks.

Usage:
    python tools/regenerate_dealt_papers.py \
        --paper1 /path/to/paper1_tosem.pdf \
        --paper1-supplement /path/to/paper1_tosem_supplement.pdf \
        --paper4 /path/to/paper4_jair.pdf \
        --out src/agent_comms/team/paper
"""

from __future__ import annotations

import argparse
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

MAX_PART_BYTES = 42_000

_PAGE_HEADER_PATTERNS = (
    re.compile(r"^ACM\s+Trans\.\s+Softw\.\s+Eng\.\s+Methodol\..*$"),
    re.compile(r"^Journal\s+of\s+Artificial\s+Intelligence\s+Research,\s+Vol\..*$"),
    re.compile(r"^\d+\s+Tristan\s+Simas$"),
    re.compile(r"^Tristan\s+Simas\s+\d+$"),
    re.compile(r"^Semantic\s+Completeness\s+for\s+Correct\s+Maintenance.*\d+$"),
    re.compile(r"^Proving\s+Unnecessary\s+Complexity\s*[•·]\s*\d*$"),
    re.compile(r"^\d+\s*[•·]\s*Simas$"),
    re.compile(r"^[•·]\s*Simas$"),
    re.compile(r"^Simas\s*[•·]\s*\d*$"),
    re.compile(r"^\d+:\d+$"),
)

_SECTION_HEADING = re.compile(r"^(\d+(?:\.\d+)*)\s+([A-Z][^\n]{2,110})$")
_UNNUMBERED_HEADINGS = frozenset({
    "Abstract",
    "References",
    "Acknowledgments",
    "Acknowledgements",
    "Data-Availability Statement",
    "Data and Code Availability",
    "Declaration of AI Use and Author Contribution",
    "Notation (supplementary appendix)",
})


@dataclass(frozen=True)
class PaperSpec:
    slug: str
    title: str
    subtitle: str
    pdf: Path
    out_dir: Path
    part_prefix: str
    pad_digits: int = 1


def _strip_margin_line_numbers(pages: list[str]) -> list[str]:
    """Remove standalone ACM/JAIR review margin line-number runs and running headers."""
    cleaned_pages: list[str] = []
    for page in pages:
        raw_lines = [line.rstrip() for line in page.splitlines()]
        out: list[str] = []
        i = 0
        while i < len(raw_lines):
            stripped = raw_lines[i].strip()
            if not stripped:
                out.append("")
                i += 1
                continue
            if any(pat.match(stripped) for pat in _PAGE_HEADER_PATTERNS):
                i += 1
                continue
            # Standalone integer lines (margin review line numbers or bare page numbers).
            if re.fullmatch(r"\d{1,4}", stripped):
                i += 1
                continue
            # Leading review line number separated from text on same line is uncommon in
            # pdftotext stream mode, so keep normal lines intact.
            out.append(stripped)
            i += 1
        cleaned_pages.append("\n".join(out))
    return cleaned_pages


def _normalize_markdown(text: str) -> str:
    """Promote numbered sections to Markdown headings and collapse excessive blank lines."""
    lines = text.splitlines()
    paragraphs: list[str] = []
    buf: list[str] = []

    def flush() -> None:
        if not buf:
            return
        joined = " ".join(buf)
        joined = re.sub(r"-\s+([a-z])", r"\1", joined)
        joined = re.sub(r"\s{2,}", " ", joined).strip()
        if joined:
            paragraphs.append(joined)
        buf.clear()

    for line in lines:
        s = line.strip()
        if not s:
            flush()
            continue
        if s in _UNNUMBERED_HEADINGS:
            flush()
            paragraphs.append(f"## {s}")
            continue
        m = _SECTION_HEADING.match(s)
        if m and not s.endswith(".") and not re.match(r"^\d+\s+(RCN|SDN|ACF|NHF|EVO|BWR|SCT|IPE|OPT|DQ|DC|UB|PM|PBA|DSC|SYM|EX|OU|EH|LMS|SK|IS|QT|IC|EF|DP|ACT|TOL|BLK|SLF|UND|TST|DEC|AVG|AGP|CAP|CPL|HVD|SCM|PD|IDD|OWM|IMR|SEF|RBF|RLC|OLC|MGH|UMS|SIN|SIP|NRH|DRP|LRR|GRI|SCC|BAP|INT|CND|CSD)", s):
            num, heading = m.group(1), m.group(2)
            depth = num.count(".")
            # Guard against citation/reference lines like "1993 ACM Conference..."
            if len(num.split(".")[0]) <= 2 and int(num.split(".")[0]) <= 30:
                flush()
                prefix = "##" if depth == 0 else ("###" if depth == 1 else "####")
                paragraphs.append(f"{prefix} {num} {heading}")
                continue
        if re.match(r"^(Fig\.|Table)\s+\d+\.", s):
            flush()
            paragraphs.append(f"*{s}*")
            continue
        buf.append(s)
    flush()
    return "\n\n".join(paragraphs) + "\n"


def _split_parts(body: str, max_bytes: int = MAX_PART_BYTES) -> list[str]:
    """Split markdown paragraphs into balanced chunks each under ``max_bytes``."""
    blocks = [b for b in body.split("\n\n") if b.strip()]
    parts: list[list[str]] = []
    current: list[str] = []
    current_bytes = 0
    for block in blocks:
        block_bytes = len(block.encode("utf-8")) + 2
        if current and current_bytes + block_bytes > max_bytes:
            parts.append(current)
            current = [block]
            current_bytes = block_bytes
        else:
            current.append(block)
            current_bytes += block_bytes
    if current:
        parts.append(current)
    return ["\n\n".join(chunk) + "\n" for chunk in parts]


def convert_paper(spec: PaperSpec) -> list[Path]:
    raw = subprocess.check_output(["pdftotext", str(spec.pdf), "-"], text=True)
    pages = raw.split("\x0c")
    cleaned = "\n\n".join(_strip_margin_line_numbers(pages))
    markdown = _normalize_markdown(cleaned)
    chunks = _split_parts(markdown)

    spec.out_dir.mkdir(parents=True, exist_ok=True)
    for old in spec.out_dir.glob(f"{spec.part_prefix}-*-of-*.md"):
        old.unlink()

    total = len(chunks)
    written: list[Path] = []
    for index, chunk in enumerate(chunks, start=1):
        idx_str = f"{index:0{spec.pad_digits}d}"
        tot_str = f"{total:0{spec.pad_digits}d}"
        out_path = spec.out_dir / f"{spec.part_prefix}-{idx_str}-of-{tot_str}.md"
        header = (
            f"# {spec.title}\n\n"
            f"{spec.subtitle}: part {index} of {total}. Read the parts in order. "
            f"Figures and tables are PNG files in `figures/`.\n\n"
        )
        out_path.write_text(header + chunk, encoding="utf-8")
        written.append(out_path)
    return written


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--paper1", type=Path, required=True)
    parser.add_argument("--paper1-supplement", type=Path)
    parser.add_argument("--paper4", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    specs = [
        PaperSpec(
            slug="semantic-completeness",
            title="Semantic Completeness for Correct Maintenance: A Strict Hierarchy of Typing and Inheritance",
            subtitle="Paper1 (TOSEM submission), converted to text",
            pdf=args.paper1,
            out_dir=args.out / "semantic-completeness",
            part_prefix="semantic-completeness",
        ),
        PaperSpec(
            slug="less-is-harder",
            title="Less Is Harder Than More: Proving Unnecessary Complexity",
            subtitle="Paper4 (JAIR submission), converted to text",
            pdf=args.paper4,
            out_dir=args.out / "less-is-harder",
            part_prefix="less-is-harder",
        ),
    ]
    if args.paper1_supplement is not None:
        specs.append(
            PaperSpec(
                slug="semantic-completeness-supplement",
                title="Semantic Completeness for Correct Maintenance — Supplementary Material",
                subtitle="Paper1 (TOSEM submission) supplement, converted to text",
                pdf=args.paper1_supplement,
                out_dir=args.out / "semantic-completeness" / "supplement",
                part_prefix="supplement",
                pad_digits=2,
            )
        )

    for spec in specs:
        paths = convert_paper(spec)
        sizes = [p.stat().st_size for p in paths]
        print(f"{spec.slug}: wrote {len(paths)} parts (max {max(sizes)} bytes, total {sum(sizes)} bytes)")


if __name__ == "__main__":
    main()
