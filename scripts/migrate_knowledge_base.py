"""Migrate the two editorial Markdown files, or check their generated views."""
import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app import studio_kb_store as kb


def migrate(directory, check=False):
    book = kb.load(directory)
    if book is None:
        if check:
            raise ValueError("尚未迁移知识库")
        book = kb.build(directory)
        for doc in kb.DOCS:
            if kb.render(book, doc).encode() != (directory / (doc + ".md")).read_bytes():
                raise ValueError(f"{doc} 无损回读失败")
        kb.guardrails(book)
        kb.commit(directory, book)
    elif not check and any("handoff_note" not in e and kb.initial_shared_note(e) for e in book["entries"]):
        # An early v1 catalog can acquire the curated handoff field without reimporting the generated Markdown.
        from copy import deepcopy
        book = deepcopy(book)
        for entry in book["entries"]:
            entry.setdefault("handoff_note", kb.initial_shared_note(entry))
        book["revision"] += 1
        kb.commit(directory,book)
    for doc in kb.DOCS:
        if kb.render(book, doc).encode() != (directory / (doc + ".md")).read_bytes():
            raise ValueError(f"{doc}.md 与总库不同，请先保全人工修改再合并")
    return len(book["entries"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=ROOT / "docs/knowledge")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    print(f"{migrate(args.directory, args.check)} entries")
