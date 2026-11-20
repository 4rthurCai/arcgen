"""Describe reference images once, concurrently, as exact visible UI evidence."""

import base64
import io
import json
from pathlib import Path

from PIL import Image

from arcgen import llm, log
from arcgen.config import VISION_MODEL
from arcgen.parallel import parallel_map

PROMPT = """Describe this web page screenshot as evidence for rebuilding its UI.
Return {"layout": "...", "page_heading": "...", "elements": ["..."], "style": "..."}.
page_heading: transcribe the visible primary heading of the main content exactly, or use null if absent or unclear.
On a record detail page transcribe the record title. Do not infer it from the filename, breadcrumb or navigation.
layout: regions (header, navigation, sidebar, main, footer) and their arrangement.
elements: every visible control and text in reading order. Quote visible text exactly,
including capitalization and punctuation, and name the control type: text input, password
input, dropdown, radio group (with options), checkbox, button, link, tab, heading, label,
table (with column headers), list, card, image, icon. Mention placeholders you can read.
style: colors, typography, spacing, notable visual treatment.
Write in English but keep quoted UI text in its original language. Do not guess unreadable text."""


def encode(path: Path) -> str:
    image = Image.open(path)
    image = image.convert("RGB")
    image.thumbnail((1600, 1600))
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=85)
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


def describe(directory: Path, references: list[str], cache: Path) -> dict:
    """Return {reference: description}; failures degrade to an empty description."""
    known = json.loads(cache.read_text(encoding="utf-8")) if cache.is_file() else {}
    pending = [reference for reference in references if reference not in known]

    def one(reference):
        content = [{"type": "text", "text": PROMPT},
            {"type": "image_url", "image_url": {"url": encode(directory / reference), "detail": "high"}}]
        # Transcription needs no reasoning: in Keep b8bcf90a41bf, 33K of the 42K output tokens of 20 vision
        # calls were thinking (0.34 of 2.14 CNY).
        return llm.ask_json("You extract exact visible UI evidence from screenshots.", content, f"vision {reference}",
            model=VISION_MODEL, thinking=False)

    for reference, result in zip(pending, parallel_map(one, pending)):
        if isinstance(result, Exception):
            log.info(f"vision {reference} failed: {result}")
            continue
        known[reference] = result
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(known, ensure_ascii=False, indent=2), encoding="utf-8")
    return known


def summary(descriptions: dict, references) -> str:
    parts = []
    for reference in references:
        item = descriptions.get(reference)
        if item:
            title = item.get('page_heading')
            heading = f"\nVisible main heading: {title}" if isinstance(title, str) and title.strip() else ''
            parts.append(f"[{reference}]\nLayout: {item.get('layout', '')}{heading}\nElements:\n"
                + "\n".join(f"- {element}" for element in item.get("elements", []))
                + f"\nStyle: {item.get('style', '')}")
    return "\n\n".join(parts)
