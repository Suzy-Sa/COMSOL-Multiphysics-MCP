"""Optional MinerU integration for PDF RAG parsing."""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from ..config import (
    COMSOL_RAG_MINERU_CACHE_DIR,
    COMSOL_RAG_MINERU_COMMAND,
    COMSOL_RAG_MINERU_TIMEOUT_SEC,
)

logger = logging.getLogger(__name__)


@dataclass
class MinerUBlock:
    type: str
    text: str = ""
    page: Optional[int] = None
    bbox: Optional[tuple[float, float, float, float]] = None
    html: str = ""
    caption: str = ""
    image_path: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class MinerUParseResult:
    success: bool
    cache_key: str
    cache_dir: Path
    blocks: list[MinerUBlock] = field(default_factory=list)
    error: str = ""
    reused_cache: bool = False


class MinerUAdapter:
    def __init__(
        self,
        command: str = COMSOL_RAG_MINERU_COMMAND,
        cache_dir: str | Path = COMSOL_RAG_MINERU_CACHE_DIR,
        timeout_sec: float = COMSOL_RAG_MINERU_TIMEOUT_SEC,
    ):
        self.command = command
        self.cache_dir = Path(cache_dir)
        self.timeout_sec = timeout_sec

    def is_available(self) -> bool:
        return bool(shutil.which(self.command))

    def cache_key_for_pdf(self, pdf_path: Path) -> str:
        digest = hashlib.sha256()
        with pdf_path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()[:24]

    def parse_pdf(self, pdf_path: Path) -> MinerUParseResult:
        cache_key = self.cache_key_for_pdf(pdf_path)
        cache_dir = self.cache_dir / cache_key
        if not self.is_available():
            return MinerUParseResult(False, cache_key, cache_dir, error=f"MinerU command not found: {self.command}")
        try:
            if self._has_parse_output(cache_dir):
                return self._read_cached_result(cache_key, cache_dir, reused_cache=True)
            cache_dir.mkdir(parents=True, exist_ok=True)
            command = [self.command, "-p", str(pdf_path), "-o", str(cache_dir)]
            completed = subprocess.run(
                command,
                cwd=str(pdf_path.parent),
                capture_output=True,
                text=True,
                timeout=self.timeout_sec,
                check=False,
            )
            if completed.returncode != 0:
                error = (completed.stderr or completed.stdout or "").strip()
                return MinerUParseResult(False, cache_key, cache_dir, error=error[:1200])
            if not self._has_parse_output(cache_dir):
                return MinerUParseResult(False, cache_key, cache_dir, error="MinerU completed but no content_list/middle output was found.")
            return self._read_cached_result(cache_key, cache_dir, reused_cache=False)
        except subprocess.TimeoutExpired:
            return MinerUParseResult(False, cache_key, cache_dir, error=f"MinerU timed out after {self.timeout_sec} seconds.")
        except Exception as exc:
            logger.warning("MinerU parse failed for %s: %s", pdf_path, exc)
            return MinerUParseResult(False, cache_key, cache_dir, error=str(exc))

    def _has_parse_output(self, cache_dir: Path) -> bool:
        return self._find_json(cache_dir, "content_list.json") is not None or self._find_json(cache_dir, "middle.json") is not None

    def _read_cached_result(self, cache_key: str, cache_dir: Path, *, reused_cache: bool) -> MinerUParseResult:
        content_path = self._find_json(cache_dir, "content_list.json")
        middle_path = self._find_json(cache_dir, "middle.json")
        try:
            if content_path:
                content = json.loads(content_path.read_text(encoding="utf-8"))
                blocks = self._blocks_from_content_list(content, content_path.parent)
                return MinerUParseResult(True, cache_key, cache_dir, blocks=blocks, reused_cache=reused_cache)
            if middle_path:
                middle = json.loads(middle_path.read_text(encoding="utf-8"))
                blocks = self._blocks_from_middle(middle, middle_path.parent)
                return MinerUParseResult(True, cache_key, cache_dir, blocks=blocks, reused_cache=reused_cache)
        except Exception as exc:
            return MinerUParseResult(False, cache_key, cache_dir, error=f"Unable to read MinerU output: {exc}", reused_cache=reused_cache)
        return MinerUParseResult(False, cache_key, cache_dir, error="No readable MinerU output found.", reused_cache=reused_cache)

    def _find_json(self, cache_dir: Path, filename: str) -> Optional[Path]:
        if not cache_dir.exists():
            return None
        direct = cache_dir / filename
        if direct.exists():
            return direct
        matches = sorted(cache_dir.rglob(filename))
        return matches[0] if matches else None

    def _blocks_from_content_list(self, content: Any, base_dir: Path) -> list[MinerUBlock]:
        items = content.get("content") if isinstance(content, dict) else content
        if not isinstance(items, list):
            return []
        blocks: list[MinerUBlock] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            block_type = str(item.get("type") or item.get("category") or "text").lower()
            if block_type in {"header", "footer", "page_number", "page_footnote"}:
                continue
            page = _int_or_none(item.get("page_idx", item.get("page", item.get("page_no"))))
            text = _first_text(item, ["text", "content", "latex", "equation", "table_body"])
            html = _first_text(item, ["table_html", "html"])
            caption = _caption_text(item)
            image_path = _resolve_path(base_dir, _first_text(item, ["img_path", "image_path", "path"]))
            blocks.append(
                MinerUBlock(
                    type=_normalize_block_type(block_type),
                    text=text,
                    page=page + 1 if page == 0 else page,
                    bbox=_bbox_tuple(item.get("bbox") or item.get("poly")),
                    html=html,
                    caption=caption,
                    image_path=image_path,
                    raw=item,
                )
            )
        return blocks

    def _blocks_from_middle(self, middle: Any, base_dir: Path) -> list[MinerUBlock]:
        pages = middle.get("pdf_info") if isinstance(middle, dict) else None
        if not isinstance(pages, list):
            return []
        blocks: list[MinerUBlock] = []
        for page_index, page_info in enumerate(pages, start=1):
            page_blocks = page_info.get("preproc_blocks") or page_info.get("para_blocks") or page_info.get("blocks") or []
            if not isinstance(page_blocks, list):
                continue
            for item in page_blocks:
                if not isinstance(item, dict):
                    continue
                block_type = str(item.get("type") or item.get("block_type") or "text").lower()
                if block_type in {"header", "footer", "page_number", "page_footnote"}:
                    continue
                text = _block_text_from_middle(item)
                html = _first_text(item, ["table_html", "html"])
                caption = _caption_text(item)
                image_path = _resolve_path(base_dir, _first_text(item, ["img_path", "image_path", "path"]))
                blocks.append(
                    MinerUBlock(
                        type=_normalize_block_type(block_type),
                        text=text,
                        page=page_index,
                        bbox=_bbox_tuple(item.get("bbox") or item.get("poly")),
                        html=html,
                        caption=caption,
                        image_path=image_path,
                        raw=item,
                    )
                )
        return blocks


def mineru_status(command: str = COMSOL_RAG_MINERU_COMMAND, cache_dir: str | Path = COMSOL_RAG_MINERU_CACHE_DIR) -> dict:
    path = shutil.which(command)
    return {
        "available": bool(path),
        "command": command,
        "command_path": path or "",
        "cache_dir": str(cache_dir),
        "timeout_sec": COMSOL_RAG_MINERU_TIMEOUT_SEC,
    }


def _normalize_block_type(value: str) -> str:
    normalized = value.lower().replace("-", "_")
    if normalized in {"equation", "interline_equation", "inline_equation", "formula"}:
        return "equation"
    if normalized in {"table", "table_body"}:
        return "table"
    if normalized in {"image", "figure", "chart"}:
        return "image"
    if normalized in {"list", "list_item"}:
        return "list"
    if normalized in {"code", "algorithm"}:
        return "code"
    if normalized in {"title", "heading"}:
        return "heading"
    return "text"


def _first_text(item: dict, keys: list[str]) -> str:
    for key in keys:
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, list):
            text = " ".join(str(part).strip() for part in value if str(part).strip())
            if text:
                return text
    return ""


def _caption_text(item: dict) -> str:
    caption = item.get("caption") or item.get("image_caption") or item.get("table_caption")
    if isinstance(caption, str):
        return caption.strip()
    if isinstance(caption, list):
        return " ".join(str(part).strip() for part in caption if str(part).strip())
    return ""


def _block_text_from_middle(item: dict) -> str:
    direct = _first_text(item, ["text", "content", "latex"])
    if direct:
        return direct
    lines = item.get("lines") or []
    pieces: list[str] = []
    if isinstance(lines, list):
        for line in lines:
            if not isinstance(line, dict):
                continue
            spans = line.get("spans") or []
            for span in spans if isinstance(spans, list) else []:
                if isinstance(span, dict):
                    text = _first_text(span, ["text", "content", "latex"])
                    if text:
                        pieces.append(text)
    return " ".join(pieces).strip()


def _bbox_tuple(value) -> Optional[tuple[float, float, float, float]]:
    if isinstance(value, (list, tuple)) and len(value) >= 4:
        try:
            if len(value) == 4 and all(isinstance(item, (int, float)) for item in value):
                return (float(value[0]), float(value[1]), float(value[2]), float(value[3]))
            xs = [float(point[0]) for point in value if isinstance(point, (list, tuple)) and len(point) >= 2]
            ys = [float(point[1]) for point in value if isinstance(point, (list, tuple)) and len(point) >= 2]
            if xs and ys:
                return (min(xs), min(ys), max(xs), max(ys))
        except Exception:
            return None
    return None


def _resolve_path(base_dir: Path, value: str) -> str:
    if not value:
        return ""
    path = Path(value)
    if path.is_absolute():
        return str(path)
    return str((base_dir / path).resolve())


def _int_or_none(value) -> Optional[int]:
    try:
        if value is None or value == "":
            return None
        return int(value)
    except (TypeError, ValueError):
        return None
