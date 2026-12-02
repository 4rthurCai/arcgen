"""Describe reference images once, concurrently, as exact visible UI evidence."""

import base64
import hashlib
import io
import json
import re
import tempfile
from itertools import groupby
from pathlib import Path
from threading import Lock

from PIL import Image

from arcgen import llm, log
from arcgen.config import VISION_MODEL
from arcgen.parallel import parallel_map

PROMPT = """Describe this web page screenshot as evidence for rebuilding its UI.
Return {"layout": "...", "page_heading": "...", "elements": ["..."], "style": "...", "readout_groups": []}.
page_heading: transcribe the visible primary heading of the main content exactly, or use null if absent or unclear.
On a record detail page transcribe the record title. Do not infer it from the filename, breadcrumb or navigation.
layout: regions (header, navigation, sidebar, main, footer) and their arrangement.
elements: every visible control and text in reading order. Quote visible text exactly,
including capitalization and punctuation, and name the control type: text input, password
input, dropdown, radio group (with options), checkbox, button, link, tab, heading, label,
table (with column headers), list, card, image, icon. Mention placeholders you can read.
style: colors, typography, spacing, notable visual treatment.
readout_groups: for adjacent labelled data values in one row or panel, list their visible captions in order,
without the example values. Keep spelling and punctuation. Omit groups with unclear captions.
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
    manifest = cache.with_suffix('.fingerprints.json')
    try:
        saved = json.loads(manifest.read_text(encoding='utf-8'))
        if isinstance(saved, dict) and saved.get('version') == 1:
            previous, known = saved['fingerprints'], saved['descriptions']
        else:
            # Compatibility with the original two-file cache.
            previous = saved
            known = json.loads(cache.read_text(encoding='utf-8'))
    except (OSError, ValueError, KeyError):
        previous, known = {}, {}
    if not isinstance(previous, dict) or not isinstance(known, dict):
        previous, known = {}, {}
    root = directory.resolve()
    fingerprints, paths, result = {}, {}, {}
    prefix = (VISION_MODEL + '\0' + PROMPT + '\0').encode()
    for reference in dict.fromkeys(references):
        try:
            path = (root / reference).resolve()
            if Path(reference).is_absolute() or not path.is_relative_to(root):
                raise ValueError("reference image must be inside the supplied requirements directory")
            digest = hashlib.sha256(prefix)
            with path.open('rb') as stream:
                for block in iter(lambda: stream.read(65536), b''):
                    digest.update(block)
        except (OSError, ValueError, RuntimeError) as error:
            log.info(f'vision skipped reference {reference}: {error}')
            continue
        fingerprints[reference] = digest.hexdigest()
        paths[reference] = path
        if reference in known and previous.get(reference) == fingerprints[reference]:
            result[reference] = known[reference]
    pending = [reference for reference in paths if reference not in result]
    checkpoint_lock = Lock()

    def checkpoint():
        cache.parent.mkdir(parents=True, exist_ok=True)
        # One atomic resume record keeps evidence and fingerprints inseparable.
        # The public description file is a compatible, disposable projection.
        saved = {'version': 1, 'fingerprints': {ref: fingerprints[ref] for ref in result},
            'descriptions': result}
        _replace_json(manifest, saved)
        _replace_json(cache, result)

    def one(reference):
        content = [{"type": "text", "text": PROMPT},
            {"type": "image_url", "image_url": {"url": encode(paths[reference]), "detail": "high"}}]
        # Transcription needs no reasoning: in Keep b8bcf90a41bf, 33K of the 42K output tokens of 20 vision
        # calls were thinking (0.34 of 2.14 CNY).
        description = llm.ask_json("You extract exact visible UI evidence from screenshots.", content, f"vision {reference}",
            model=VISION_MODEL, thinking=False)
        with checkpoint_lock:
            result[reference] = description
            checkpoint()
        return description

    for reference, description in zip(pending, parallel_map(one, pending)):
        if isinstance(description, Exception):
            log.info(f"vision {reference} failed: {description}")
            continue
    checkpoint()
    return result


def _replace_json(path, value):
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                prefix=path.name + '.', suffix='.tmp', delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(value, stream, ensure_ascii=False, indent=2)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def caption_groups(item):
    groups = item.get('readout_groups')
    if not isinstance(groups, list):
        # Older transcriptions sometimes quote adjacent caption/value examples on one line.
        groups = []
        for line in item.get('elements') or []:
            if not isinstance(line, str) or not re.match(r'^\s*(?:metadata|metrics|statistics|readouts)\s*:', line, re.I):
                continue
            examples = re.findall(r"""(["'])([^"'\n]+)\1""", line)
            captions = [re.fullmatch(r'([^\d]+?)\s+\d.*', text) for _, text in examples]
            if len(captions) >= 3 and all(captions):
                groups.append([match[1].strip() for match in captions])
    return [group for group in groups if isinstance(group, list) and 3 <= len(group) <= 12
        and all(isinstance(c, str) and 0 < len(c.strip()) <= 64 for c in group) and len(set(group)) == len(group)]


_ELEMENT_TYPE = re.compile(r"([A-Za-z][A-Za-z /-]{0,40}): (.+)")
_UI_TYPE = re.compile(r"(?:^|[ /-])(?:links?|buttons?|labels?|headings?|headers?|texts?|icons?|images?|"
    r"items?|fields?|options?|cells?|rows?|tabs?|inputs?|cards?|badges?|checkbox(?:es)?|radio)$", re.I)


def _element_lines(elements):
    """Keep the reading order and spelling; adjacent transcribed items often repeat the same type."""
    lines = [str(element) for element in elements]
    if any(line.splitlines() != [line] for line in lines):
        return "\n".join(f"- {line}" for line in lines)

    def kind(line):
        match = _ELEMENT_TYPE.fullmatch(line)
        return match[1] if match and _UI_TYPE.search(match[1]) else None

    parts = []
    for prefix, items in groupby(lines, key=kind):
        items = list(items)
        flat = "\n".join(f"- {item}" for item in items)
        if prefix and len(items) > 1:
            values = (item[len(prefix) + 2:] for item in items)
            grouped = f"- {prefix} (each):\n" + "\n".join(f"  {value}" for value in values)
            if len(grouped) < len(flat):
                flat = grouped
        parts.append(flat)
    return "\n".join(parts)


def summary(descriptions: dict, references) -> str:
    parts = []
    for reference in references:
        item = descriptions.get(reference)
        if item:
            title = item.get('page_heading')
            heading = f"\nVisible main heading: {title}" if isinstance(title, str) and title.strip() else ''
            parts.append(f"[{reference}]\nLayout: {item.get('layout', '')}{heading}\nElements:\n"
                + _element_lines(item.get("elements", []))
                + ''.join('\nVisible data captions: ' + ' | '.join(group) for group in caption_groups(item))
                + f"\nStyle: {item.get('style', '')}")
    return "\n\n".join(parts)
