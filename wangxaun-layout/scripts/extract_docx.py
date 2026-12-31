"""Extract ordered Word body text and referenced pictures for Xiumi layout."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from shutil import copyfileobj
import json
import posixpath
import re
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
CAPTION_STYLES = {"caption", "题注", "图注"}
FIGURE_FIELD = re.compile(r'\bSEQ\s+(?:"(?:Figure|图)"|(?:Figure|图)(?=\s|$))', re.IGNORECASE)
FIGURE_LABEL = re.compile(r"^(?:图\s*|Figure\s+|Fig\.\s*)\d[\d.\-–]*(?:[:：.、\s]|$)", re.IGNORECASE)
TABLE_LABEL = re.compile(r"^(?:表\s*|Table\s+)\d", re.IGNORECASE)


def body_paragraphs(element, container=None):
    if element.tag in HIDDEN:
        return
    if element.tag == WORD + "p":
        yield element, container
        return
    for child in element:
        yield from body_paragraphs(child, element)


def is_on(flag):
    return flag is not None and flag.get(WORD + "val", "1").lower() not in ("false", "0", "off")


def paragraph_parts(paragraph, relationships=None, bold_styles=()):
    # Keep the original part indices. Runs are hints for the fast plan, not a
    # replacement for checking Word's inherited styles, links and revisions.
    p_style = paragraph.find(f"{WORD}pPr/{WORD}pStyle")
    paragraph_bold = p_style is not None and p_style.get(WORD + "val") in bold_styles

    def walk(node, bold=paragraph_bold, href=None):
        if node.tag in HIDDEN or node.tag == WORD + "p":
            return
        if node.tag == WORD + "r":
            flag = node.find(f"{WORD}rPr/{WORD}b")
            style = node.find(f"{WORD}rPr/{WORD}rStyle")
            if flag is not None:
                bold = is_on(flag)
            elif style is not None and style.get(WORD + "val") in bold_styles:
                bold = not bold
        if node.tag == WORD + "hyperlink":
            href = (relationships or {}).get(node.get(REL + "id"), {}).get("Target")
        if node.tag == WORD + "t":
            yield {"text": node.text or "", "bold": bold, "href": href}
            return
        if node.tag in {WORD + "br", WORD + "cr", WORD + "tab"}:
            yield {"text": "\t" if node.tag == WORD + "tab" else "\n", "bold": bold, "href": href}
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
            yield from walk(child, bold, href)

    parts = []
    for child in paragraph:
        for part in walk(child):
            if "text" not in part:
                parts.append(part)
                continue
            if not parts or "text" not in parts[-1]:
                parts.append({"text": "", "runs": []})
            parts[-1]["text"] += part["text"]
            runs = parts[-1]["runs"]
            if runs and (runs[-1]["bold"], runs[-1]["href"]) == (part["bold"], part["href"]):
                runs[-1]["text"] += part["text"]
            else:
                runs.append(part)
    return parts


def word_styles(archive, members):
    result = set(CAPTION_STYLES)
    bold_styles = set()
    if "word/styles.xml" not in members:
        return result, bold_styles
    try:
        styles = ElementTree.fromstring(archive.read("word/styles.xml"))
    except ElementTree.ParseError:
        return result, bold_styles
    toggles = {}
    for style in styles.findall(WORD + "style"):
        name = style.find(WORD + "name")
        style_id = style.get(WORD + "styleId")
        if style_id and name is not None and name.get(WORD + "val", "").casefold() in CAPTION_STYLES:
            result.add(style_id.casefold())
        if style_id and style.get(WORD + "type") in ("character", "paragraph"):
            base = style.find(WORD + "basedOn")
            toggles[style_id] = (base.get(WORD + "val") if base is not None else None,
                                 is_on(style.find(f"{WORD}rPr/{WORD}b")))
    # w:b toggles in a style chain. A directly formatted run instead sets an absolute value.
    for style_id in toggles:
        current, active, seen = style_id, False, set()
        while current in toggles and current not in seen:
            seen.add(current)
            current, toggle = toggles[current]
            active ^= toggle
        if active and current not in seen:
            bold_styles.add(style_id)
    return result, bold_styles


def caption_source(paragraph, text, styles):
    if TABLE_LABEL.match(text):
        return None
    fields = [node.get(WORD + "instr", "") for node in paragraph.iter(WORD + "fldSimple")]
    fields.append("".join(node.text or "" for node in paragraph.iter(WORD + "instrText")))
    if any(FIGURE_FIELD.search(field) for field in fields):
        return "word_field"
    style = paragraph.find(f"{WORD}pPr/{WORD}pStyle")
    if style is not None and style.get(WORD + "val", "").casefold() in styles:
        return "word_style"
    if FIGURE_LABEL.match(text):
        return "adjacent_label"
    return None


def extract(source, output):
    with ZipFile(source) as archive:
        document = ElementTree.fromstring(archive.read("word/document.xml"))
        body = document.find(WORD + "body")
        if body is None:
            raise ValueError("The Word document has no supported body.")
        rel_path = "word/_rels/document.xml.rels"
        members = set(archive.namelist())
        caption_styles, bold_styles = word_styles(archive, members)
        relationships = {}
        if rel_path in members:
            root = ElementTree.fromstring(archive.read(rel_path))
            relationships = {item.get("Id"): item.attrib for item in root}

        assets = {}
        paragraphs = []
        images = []
        warnings = []
        previous_container = None
        previous_images = []
        for index, (paragraph, container) in enumerate(body_paragraphs(body), start=1):
            parts = paragraph_parts(paragraph, relationships, bold_styles)
            occurrences = []
            for part_index, part in enumerate(parts):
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
                else:
                    if archive_path not in assets:
                        suffix = Path(archive_path).suffix.lower()
                        assets[archive_path] = f"image-{len(assets) + 1:02d}{suffix}"
                    part["file"] = assets[archive_path]
                occurrences.append({"file": part["file"], "paragraph": index, "part": part_index, "caption": None})
            paragraphs.append({"index": index, "parts": parts})
            images.extend(occurrences)

            text = "".join(part.get("text", "") for part in parts).strip()
            if container is previous_container and len(previous_images) == 1 and text and not occurrences:
                source_type = caption_source(paragraph, text, caption_styles)
                if source_type:
                    previous_images[0].update(caption=text, captionParagraph=index, captionSource=source_type)
            if container is not previous_container or occurrences or text:
                previous_images = occurrences
            previous_container = container

        for tag, label in [("tbl", "tables"), ("hyperlink", "hyperlinks"), ("ins", "tracked revisions"),
                           ("del", "tracked revisions"), ("commentRangeStart", "comments"),
                           ("txbxContent", "text boxes")]:
            if document.find(".//" + WORD + tag) is not None:
                note = f"Check {label} against the Word source."
                if note not in warnings:
                    warnings.append(note)

        output.mkdir(parents=True, exist_ok=False)
        # Filenames and occurrence order are assigned above. Only independent
        # member streams run concurrently; a failed CRC must prevent the manifest.
        def copy_asset(entry):
            archive_path, filename = entry
            with archive.open(archive_path) as src, (output / filename).open("xb") as dst:
                copyfileobj(src, dst, length=1024*1024)

        if len(assets) > 1:
            with ThreadPoolExecutor(max_workers=4) as pool:
                list(pool.map(copy_asset, assets.items()))
        elif assets:
            copy_asset(next(iter(assets.items())))
        manifest = {"paragraphs": paragraphs, "images": images, "warnings": warnings}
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
