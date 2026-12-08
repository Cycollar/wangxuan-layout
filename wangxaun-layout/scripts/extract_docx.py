"""Extract ordered Word body text and referenced pictures for Xiumi layout."""

import argparse
import json
import posixpath
from pathlib import Path
from urllib.parse import unquote
from xml.etree import ElementTree
from zipfile import ZipFile


WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
DRAWING = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
WORD_DRAWING = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"
VML = "{urn:schemas-microsoft-com:vml}"
HIDDEN = {WORD + "del", WORD + "moveFrom"}


def body_paragraphs(element):
    if element.tag in HIDDEN:
        return
    if element.tag == WORD + "p":
        yield element
        return
    for child in element:
        yield from body_paragraphs(child)


def paragraph_parts(paragraph):
    def walk(node):
        if node.tag in HIDDEN or node.tag == WORD + "p":
            return
        if node.tag == WORD + "t":
            yield {"text": node.text or ""}
            return
        if node.tag in {WORD + "br", WORD + "cr", WORD + "tab"}:
            yield {"text": "\t" if node.tag == WORD + "tab" else "\n"}
            return
        if node.tag in {WORD + "drawing", WORD + "pict"}:
            props = node.find(".//" + WORD_DRAWING + "docPr")
            alt = props.get("descr") or props.get("title") if props is not None else None
            for element in node.iter():
                if element.tag == DRAWING + "blip":
                    rel_id = element.get(REL + "embed") or element.get(REL + "link")
                elif element.tag == VML + "imagedata":
                    rel_id = element.get(REL + "id")
                else:
                    continue
                yield {"relationship": rel_id, "alt": alt}
            return
        for child in node:
            yield from walk(child)

    parts = []
    for child in paragraph:
        for part in walk(child):
            if "text" in part and parts and "text" in parts[-1]:
                parts[-1]["text"] += part["text"]
            else:
                parts.append(part)
    return parts


def extract(source, output):
    with ZipFile(source) as archive:
        document = ElementTree.fromstring(archive.read("word/document.xml"))
        body = document.find(WORD + "body")
        if body is None:
            raise ValueError("The Word document has no supported body.")
        rel_path = "word/_rels/document.xml.rels"
        members = set(archive.namelist())
        relationships = {}
        if rel_path in members:
            root = ElementTree.fromstring(archive.read(rel_path))
            relationships = {item.get("Id"): item.attrib for item in root}

        assets = {}
        paragraphs = []
        warnings = []
        for index, paragraph in enumerate(body_paragraphs(body), start=1):
            parts = paragraph_parts(paragraph)
            for part in parts:
                if "relationship" not in part:
                    continue
                relation = relationships.get(part["relationship"], {})
                target = unquote(relation.get("Target", ""))
                archive_path = posixpath.normpath(
                    target.lstrip("/") if target.startswith("/") else "word/" + target
                )
                if relation.get("TargetMode") == "External" or archive_path not in members:
                    warnings.append(f"Paragraph {index}: image must be checked in Word.")
                    part["file"] = None
                    continue
                if archive_path not in assets:
                    suffix = Path(archive_path).suffix.lower()
                    assets[archive_path] = f"image-{len(assets) + 1:02d}{suffix}"
                part["file"] = assets[archive_path]
            paragraphs.append({"index": index, "parts": parts})

        for tag, label in [("tbl", "tables"), ("hyperlink", "hyperlinks"), ("ins", "tracked revisions"),
                           ("del", "tracked revisions"), ("commentRangeStart", "comments"),
                           ("txbxContent", "text boxes")]:
            if document.find(".//" + WORD + tag) is not None:
                note = f"Check {label} against the Word source."
                if note not in warnings:
                    warnings.append(note)

        output.mkdir(parents=True, exist_ok=False)
        for archive_path, filename in assets.items():
            (output / filename).write_bytes(archive.read(archive_path))
        manifest = {"paragraphs": paragraphs, "warnings": warnings}
        (output / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    return len(paragraphs), len(assets), warnings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Input DOCX")
    parser.add_argument("output", type=Path, help="New directory for manifest and images")
    args = parser.parse_args()
    paragraphs, images, warnings = extract(args.source, args.output)
    print(f"{paragraphs} paragraphs, {images} embedded images")
    for warning in warnings:
        print(warning)


if __name__ == "__main__":
    main()
