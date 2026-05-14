"""PDF processing for COMSOL documentation RAG."""

from __future__ import annotations

import json
import logging
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Generator, Optional

from ..config import (
    COMSOL_RAG_CHUNK_OVERLAP_TOKENS,
    COMSOL_RAG_ENABLE_FORMULA_OCR,
    COMSOL_RAG_MAX_CHUNK_TOKENS,
    COMSOL_RAG_MINERU_COMPLEXITY_THRESHOLD,
    COMSOL_RAG_MINERU_MODE,
    COMSOL_RAG_PDF_BACKEND,
    COMSOL_RAG_RENDER_VISUAL_CROPS,
    KNOWLEDGE_DB_DIR,
    PDF_DIR,
)
from .mineru_adapter import MinerUAdapter, MinerUBlock, mineru_status

logger = logging.getLogger(__name__)


BOUNDARY_PATTERNS = [
    "Ground",
    "ElectricPotential",
    "Terminal",
    "HeatFluxBoundary",
    "TemperatureBoundary",
    "ConvectiveHeatFlux",
    "InletBoundary",
    "OutletBoundary",
    "Fixed",
    "BoundaryLoad",
]

API_PATTERNS = [
    r"model\.param\(\)\.set",
    r"model\.component\(\)",
    r"model\.geom\(\)",
    r"model\.physics\(\)",
    r"model\.study\(\)",
    r"model\.result\(\)",
    r"\bq0\b",
    r"\bT0\b",
    r"\bU0\b",
    r"\bp0\b",
    r"\bV0\b",
]

EXPRESSION_PATTERNS = [
    r"\bes\.normE\b",
    r"\bes\.V\b",
    r"\bes\.intWe\b",
    r"\bspf\.U\b",
    r"\bsolid\.mises\b",
    r"\bht\.qx\b",
    r"\bT\b",
]

MATH_SYMBOL_PATTERN = re.compile(r"[=+\-*/^_<>()[\]{}]|\\[A-Za-z]+")
EQUATION_NUMBER_PATTERN = re.compile(r"^\(?\d+(?:[.-]\d+)+\)?$|^Eq\.?\s*\(?\d+(?:[.-]\d+)+\)?$", re.IGNORECASE)
COMSOL_EXPRESSION_PATTERN = re.compile(r"\b[a-z]{1,8}\.[A-Za-z][A-Za-z0-9_]*\b|[A-Za-z]\w*\([^)]*\)")
SENTENCE_END_PATTERN = re.compile(r"(?<=[.!?])\s+")


@dataclass
class DocumentChunk:
    text: str
    source: str
    module: str
    chapter: Optional[str] = None
    page: Optional[int] = None
    chunk_id: str = ""
    metadata: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "text": self.text,
            "source": self.source,
            "module": self.module,
            "chapter": self.chapter,
            "page": self.page,
            "chunk_id": self.chunk_id,
            "metadata": self.metadata,
        }


@dataclass
class TextBlock:
    text: str
    bbox: tuple[float, float, float, float] | None = None
    kind: str = "paragraph"


@dataclass
class FormulaCandidate:
    formula_id: str
    page: int
    text: str
    latex: str
    bbox: tuple[float, float, float, float] | None = None
    image_path: str = ""
    raw_text: str = ""


@dataclass
class VisualRegion:
    kind: str
    bbox: tuple[float, float, float, float]
    image_path: str = ""
    caption: str = ""


@dataclass
class TableCandidate:
    table_id: str
    page: int
    text: str = ""
    html: str = ""
    caption: str = ""
    bbox: tuple[float, float, float, float] | None = None


@dataclass
class ChunkUnit:
    text: str
    kind: str = "sentence"
    section_title: Optional[str] = None
    formula: Optional[FormulaCandidate] = None

    @property
    def token_count(self) -> int:
        return _estimate_tokens(self.text)


class PDFProcessor:
    MIN_CHUNK_SIZE = 200
    MAX_CHUNK_SIZE = 1600
    CHUNK_OVERLAP = 250
    CROSS_PAGE_CONTEXT_CHARS = 650
    PAGE_IMAGE_ZOOM = 1.6
    FORMULA_IMAGE_ZOOM = 2.4
    MAX_CHUNK_TOKENS = max(120, COMSOL_RAG_MAX_CHUNK_TOKENS)
    CHUNK_OVERLAP_TOKENS = max(0, min(COMSOL_RAG_CHUNK_OVERLAP_TOKENS, MAX_CHUNK_TOKENS // 2))
    RENDER_VISUAL_CROPS = COMSOL_RAG_RENDER_VISUAL_CROPS

    def __init__(self, pdf_dir: str | Path = PDF_DIR, db_dir: str | Path = KNOWLEDGE_DB_DIR):
        self.pdf_dir = Path(pdf_dir)
        self.db_dir = Path(db_dir)
        self.page_image_dir = self.db_dir / "page_images"
        self.formula_image_dir = self.db_dir / "formula_images"
        self._latex_ocr = None
        self._latex_ocr_loaded = False

    def get_pdf_files(self) -> list[Path]:
        if not self.pdf_dir.exists():
            return []
        return sorted(self.pdf_dir.rglob("*.pdf"))

    def get_module_name(self, pdf_path: Path) -> str:
        parent = pdf_path.parent.name
        return parent if parent and parent != "pdf" else pdf_path.stem

    def extract_text_from_pdf(self, pdf_path: Path) -> Generator[tuple[int, str], None, None]:
        for page in self.extract_pages(pdf_path, render_visual_pages=False):
            if page["text"].strip():
                yield page["page"], page["text"]

    def clean_text(self, text: str) -> str:
        text = text.replace("\x00", " ")
        text = re.sub(r"[ \t]{2,}", " ", text)
        text = re.sub(r"\n{3,}", "\n\n", text)
        text = re.sub(r"^\s*\d+\s*$", "", text, flags=re.MULTILINE)
        return text.strip()

    def split_into_chunks(
        self,
        text: str,
        source: str,
        module: str,
        page: Optional[int] = None,
        *,
        formulas: Optional[list[FormulaCandidate]] = None,
        page_image_paths: Optional[list[str]] = None,
        visual_regions: Optional[list[VisualRegion]] = None,
        extra_metadata: Optional[dict] = None,
    ) -> list[DocumentChunk]:
        text = self.clean_text(text)
        if len(text) < self.MIN_CHUNK_SIZE and not formulas:
            return []
        formulas = formulas or []
        page_image_paths = page_image_paths or []
        visual_regions = visual_regions or []
        units = self._chunk_units(text, formulas)
        chunks: list[DocumentChunk] = []
        chunk_index = 0
        active_section: Optional[str] = None
        current: list[ChunkUnit] = []
        current_tokens = 0

        def flush(split_reason: str = "") -> None:
            nonlocal chunk_index, current, current_tokens, active_section
            if not current:
                return
            chunk_text = "\n\n".join(unit.text.strip() for unit in current if unit.text.strip()).strip()
            if len(chunk_text) >= self.MIN_CHUNK_SIZE or any(unit.kind == "formula" for unit in current):
                formula_items = [unit.formula for unit in current if unit.formula is not None]
                chunks.append(
                    self._make_chunk(
                        chunk_text,
                        source,
                        module,
                        page,
                        chunk_index,
                        active_section,
                        page_image_paths=page_image_paths,
                        formula_candidates=formula_items,
                        visual_regions=visual_regions,
                        split_reason=split_reason,
                        extra_metadata=extra_metadata,
                    )
                )
                chunk_index += 1
            overlap_units = self._overlap_units(current)
            current = overlap_units
            current_tokens = sum(unit.token_count for unit in current)

        for unit in units:
            if unit.kind == "heading":
                active_section = unit.text.strip()
            unit_tokens = unit.token_count
            if unit_tokens > self.MAX_CHUNK_TOKENS:
                flush()
                for piece in self._split_oversized_unit(unit):
                    chunks.append(
                        self._make_chunk(
                            piece.text,
                            source,
                            module,
                            page,
                            chunk_index,
                            active_section,
                            page_image_paths=page_image_paths,
                            formula_candidates=[piece.formula] if piece.formula else [],
                            visual_regions=visual_regions,
                            split_reason="oversized_unit",
                            extra_metadata=extra_metadata,
                        )
                    )
                    chunk_index += 1
                current = []
                current_tokens = 0
                continue
            if current and current_tokens + unit_tokens > self.MAX_CHUNK_TOKENS:
                flush()
            current.append(unit)
            current_tokens += unit_tokens
        flush()
        return chunks

    def _make_chunk(
        self,
        chunk_text: str,
        source: str,
        module: str,
        page: Optional[int],
        chunk_index: int,
        section_title: Optional[str],
        *,
        chunk_type: str = "page",
        page_start: Optional[int] = None,
        page_end: Optional[int] = None,
        page_image_paths: Optional[list[str]] = None,
        formula_candidates: Optional[list[FormulaCandidate]] = None,
        visual_regions: Optional[list[VisualRegion]] = None,
        split_reason: str = "",
        extra_metadata: Optional[dict] = None,
    ) -> DocumentChunk:
        safe_source = source.replace("/", "_").replace("\\", "_").replace(".pdf", "")
        start_page = page_start if page_start is not None else page
        end_page = page_end if page_end is not None else page
        formulas = [item for item in (formula_candidates or []) if item is not None]
        visuals = visual_regions or []
        visual_paths = [path for path in (page_image_paths or []) if path]
        formula_paths = [item.image_path for item in formulas if item.image_path]
        formula_latex = [item.latex or item.text for item in formulas if (item.latex or item.text)]
        formula_raw = [item.raw_text or item.text for item in formulas if (item.raw_text or item.text)]
        metadata = {
            "section_title": section_title or "",
            "chunk_index": chunk_index,
            "chunk_type": chunk_type,
            "page_start": start_page or 0,
            "page_end": end_page or start_page or page or 0,
            "is_cross_page": chunk_type == "cross_page",
            "page_image_paths": "|".join(visual_paths),
            "visual_count": len(visuals),
            "visual_kinds": ",".join(sorted({region.kind for region in visuals})),
            "visual_regions_json": _compact_json(
                [
                    {"kind": region.kind, "bbox": _round_bbox(region.bbox), "image_path": region.image_path}
                    for region in visuals
                ]
            ),
            "has_formula": bool(formulas),
            "formula_count": len(formulas),
            "formula_latex": "\n".join(formula_latex),
            "formula_raw_text": "\n".join(formula_raw),
            "formula_image_paths": "|".join(formula_paths),
            "split_reason": split_reason,
            "parser_backend": "pymupdf_v3",
            "parse_quality": "ok",
            "complexity_score": 0,
            "mineru_cache_key": "",
            "mineru_used": False,
            "mineru_error": "",
            "table_html": "",
            "table_caption": "",
            "physics_hint": ",".join(_physics_hints(chunk_text, module)),
            "api_terms": ",".join(_extract_terms(chunk_text, API_PATTERNS)),
            "boundary_terms": ",".join(_extract_terms(chunk_text, BOUNDARY_PATTERNS)),
            "expression_terms": ",".join(_extract_terms(chunk_text, EXPRESSION_PATTERNS)),
        }
        if extra_metadata:
            metadata.update(_metadata_safe(extra_metadata))
        page_part = f"p{start_page or 0}" if chunk_type == "page" else f"p{start_page or 0}-{end_page or 0}"
        return DocumentChunk(
            text=chunk_text,
            source=source,
            module=module,
            chapter=section_title,
            page=page,
            chunk_id=f"{safe_source}_{page_part}_{chunk_type}_c{chunk_index}",
            metadata=metadata,
        )

    def _chunk_units(self, text: str, formulas: list[FormulaCandidate]) -> list[ChunkUnit]:
        units: list[ChunkUnit] = []
        sections = self._split_page_sections(text)
        formula_lookup = {_normalized_fingerprint(item.text): item for item in formulas if item.text}
        used_formula_ids: set[str] = set()
        for section_title, section_text in sections:
            if section_title:
                units.append(ChunkUnit(section_title, "heading", section_title))
            for block in _paragraphs(section_text):
                formula = self._matching_formula(block, formula_lookup)
                if formula:
                    used_formula_ids.add(formula.formula_id)
                    units.append(ChunkUnit(self._formula_markdown(formula), "formula", section_title, formula))
                    continue
                if _looks_like_caption(block):
                    units.append(ChunkUnit(block, "caption", section_title))
                    continue
                for sentence in self._split_sentences(block):
                    if sentence.strip():
                        units.append(ChunkUnit(sentence.strip(), "sentence", section_title))
        for formula in formulas:
            if formula.formula_id not in used_formula_ids:
                units.append(ChunkUnit(self._formula_markdown(formula), "formula", None, formula))
        return units

    def _matching_formula(self, block: str, formula_lookup: dict[str, FormulaCandidate]) -> Optional[FormulaCandidate]:
        fingerprint = _normalized_fingerprint(block)
        if not fingerprint:
            return None
        if fingerprint in formula_lookup:
            return formula_lookup[fingerprint]
        for key, formula in formula_lookup.items():
            if len(key) >= 12 and (key in fingerprint or fingerprint in key):
                return formula
        return None

    def _formula_markdown(self, formula: FormulaCandidate) -> str:
        body = (formula.latex or formula.text).strip()
        if not body:
            body = formula.text.strip()
        return f"Equation {formula.formula_id}:\n$$ {body} $$"

    def _split_sentences(self, block: str) -> list[str]:
        block = re.sub(r"\s+", " ", block).strip()
        if not block:
            return []
        pieces = SENTENCE_END_PATTERN.split(block)
        if len(pieces) == 1:
            return [block]
        output: list[str] = []
        cursor = 0
        for piece in pieces:
            piece = piece.strip()
            if not piece:
                continue
            idx = block.find(piece, cursor)
            cursor = idx + len(piece) if idx >= 0 else cursor
            output.append(piece)
        return output

    def _overlap_units(self, units: list[ChunkUnit]) -> list[ChunkUnit]:
        if self.CHUNK_OVERLAP_TOKENS <= 0:
            return []
        output: list[ChunkUnit] = []
        tokens = 0
        for unit in reversed(units):
            if unit.kind == "heading" and output:
                continue
            tokens += unit.token_count
            output.insert(0, unit)
            if tokens >= self.CHUNK_OVERLAP_TOKENS:
                break
        return output

    def _split_oversized_unit(self, unit: ChunkUnit) -> list[ChunkUnit]:
        words = re.findall(r"\S+\s*", unit.text)
        pieces: list[ChunkUnit] = []
        current = ""
        current_tokens = 0
        for word in words:
            word_tokens = _estimate_tokens(word)
            if current and current_tokens + word_tokens > self.MAX_CHUNK_TOKENS:
                pieces.append(ChunkUnit(current.strip(), unit.kind, unit.section_title, unit.formula))
                current = word
                current_tokens = word_tokens
            else:
                current += word
                current_tokens += word_tokens
        if current.strip():
            pieces.append(ChunkUnit(current.strip(), unit.kind, unit.section_title, unit.formula))
        return pieces

    def _split_page_sections(self, text: str) -> list[tuple[Optional[str], str]]:
        lines = text.splitlines()
        sections: list[tuple[Optional[str], list[str]]] = []
        current_title: Optional[str] = None
        current_lines: list[str] = []
        for line in lines:
            stripped = line.strip()
            if self._looks_like_heading(stripped) and len("\n".join(current_lines)) >= self.MIN_CHUNK_SIZE:
                sections.append((current_title, current_lines))
                current_title = stripped
                current_lines = []
            else:
                if self._looks_like_heading(stripped):
                    current_title = stripped
                current_lines.append(line)
        if current_lines:
            sections.append((current_title, current_lines))
        return [(title, "\n".join(lines).strip()) for title, lines in sections if "\n".join(lines).strip()]

    def _looks_like_heading(self, line: str) -> bool:
        if not line or len(line) > 110:
            return False
        if _is_page_number_or_header_noise(line):
            return False
        if re.match(r"^\d+(\.\d+){0,3}\s+[A-Z][A-Za-z0-9 ,:/()\-]+$", line):
            return True
        if re.match(r"^[A-Z][A-Za-z0-9 ,:/()\-]{5,}$", line) and not line.endswith("."):
            words = line.split()
            return len(words) <= 10 and sum(1 for word in words if word[:1].isupper()) >= max(1, len(words) // 2)
        return False

    def process_pdf(self, pdf_path: Path) -> list[DocumentChunk]:
        backend = COMSOL_RAG_PDF_BACKEND if COMSOL_RAG_PDF_BACKEND in {"pymupdf", "mineru", "hybrid"} else "hybrid"
        if backend == "pymupdf":
            return self.process_pdf_pymupdf(pdf_path)
        return self.process_pdf_hybrid(pdf_path, force_mineru=(backend == "mineru"))

    def process_pdf_pymupdf(self, pdf_path: Path) -> list[DocumentChunk]:
        module = self.get_module_name(pdf_path)
        try:
            source = str(pdf_path.relative_to(self.pdf_dir))
        except ValueError:
            source = str(pdf_path)
        pages = list(self.extract_pages(pdf_path, render_visual_pages=True))
        return self._chunks_from_pages(pages, source, module)

    def process_pdf_hybrid(self, pdf_path: Path, *, force_mineru: bool = False) -> list[DocumentChunk]:
        module = self.get_module_name(pdf_path)
        try:
            source = str(pdf_path.relative_to(self.pdf_dir))
        except ValueError:
            source = str(pdf_path)
        pymupdf_pages = list(self.extract_pages(pdf_path, render_visual_pages=True))
        adapter = MinerUAdapter()
        mineru_result = None
        use_mineru = force_mineru or self._should_use_mineru(pymupdf_pages)
        if use_mineru:
            mineru_result = adapter.parse_pdf(pdf_path)
        if mineru_result and mineru_result.success:
            mineru_pages = self._pages_from_mineru_blocks(mineru_result.blocks, source, mineru_result.cache_key)
            merged_pages = self._merge_mineru_pages(pymupdf_pages, mineru_pages, force_mineru=force_mineru)
            return self._chunks_from_pages(merged_pages, source, module)

        fallback_pages = []
        fallback_reason = mineru_result.error if mineru_result else ("not_complex" if not force_mineru else "mineru_not_used")
        for page in pymupdf_pages:
            page = dict(page)
            page["parser_backend"] = "pymupdf_v3" if not use_mineru else "hybrid"
            page["parse_quality"] = "ok" if not use_mineru else "fallback"
            page["mineru_used"] = False
            page["mineru_error"] = fallback_reason[:500]
            fallback_pages.append(page)
        return self._chunks_from_pages(fallback_pages, source, module)

    def _chunks_from_pages(self, pages: list[dict], source: str, module: str) -> list[DocumentChunk]:
        chunks: list[DocumentChunk] = []
        text_pages = [page for page in pages if page.get("text", "").strip()]
        page_images = {
            page["page"]: page.get("page_image_paths", [])
            for page in pages
        }
        visual_regions = {page["page"]: page.get("visual_regions", []) for page in pages}
        for page in text_pages:
            page_chunks = self.split_into_chunks(
                page["text"],
                source,
                module,
                page["page"],
                formulas=page.get("formulas", []),
                page_image_paths=page_images.get(page["page"], []),
                visual_regions=visual_regions.get(page["page"], []),
                extra_metadata=self._page_parse_metadata(page),
            )
            chunks.extend(page_chunks)
            chunks.extend(self.create_formula_chunks(page, source, module, len(chunks)))
            chunks.extend(self.create_table_chunks(page, source, module, len(chunks)))
            chunks.extend(self.create_visual_chunks(page, source, module, len(chunks)))
        chunks.extend(self.create_cross_page_chunks(text_pages, source, module, page_images))
        return chunks

    def _page_parse_metadata(self, page: dict) -> dict:
        return {
            "parser_backend": page.get("parser_backend", "pymupdf_v3"),
            "parse_quality": page.get("parse_quality", "ok"),
            "complexity_score": int(page.get("complexity_score", 0) or 0),
            "mineru_cache_key": page.get("mineru_cache_key", ""),
            "mineru_used": bool(page.get("mineru_used", False)),
            "mineru_error": page.get("mineru_error", ""),
        }

    def create_formula_chunks(self, page: dict, source: str, module: str, start_index: int = 0) -> list[DocumentChunk]:
        formulas: list[FormulaCandidate] = page.get("formulas", []) or []
        if not formulas:
            return []
        sentences = self._split_sentences(re.sub(r"\s+", " ", page.get("text", "")))
        chunks: list[DocumentChunk] = []
        for offset, formula in enumerate(formulas):
            context = _formula_context(formula.text, sentences)
            text = "\n\n".join(part for part in [context, self._formula_markdown(formula)] if part).strip()
            chunks.append(
                self._make_chunk(
                    text,
                    source,
                    module,
                    page.get("page"),
                    start_index + offset,
                    None,
                    chunk_type="formula",
                    page_start=page.get("page"),
                    page_end=page.get("page"),
                    formula_candidates=[formula],
                    visual_regions=[],
                    extra_metadata=self._page_parse_metadata(page),
                )
            )
        return chunks

    def create_table_chunks(self, page: dict, source: str, module: str, start_index: int = 0) -> list[DocumentChunk]:
        tables: list[TableCandidate] = page.get("tables", []) or []
        chunks: list[DocumentChunk] = []
        for offset, table in enumerate(tables):
            body = table.html or table.text
            if not body.strip():
                continue
            text = "\n\n".join(part for part in [f"Table {table.table_id}: {table.caption}".strip(), body] if part.strip())
            chunks.append(
                self._make_chunk(
                    text,
                    source,
                    module,
                    page.get("page"),
                    start_index + offset,
                    None,
                    chunk_type="table",
                    page_start=page.get("page"),
                    page_end=page.get("page"),
                    extra_metadata={
                        **self._page_parse_metadata(page),
                        "table_html": table.html,
                        "table_caption": table.caption,
                    },
                )
            )
        return chunks

    def create_visual_chunks(self, page: dict, source: str, module: str, start_index: int = 0) -> list[DocumentChunk]:
        regions: list[VisualRegion] = page.get("visual_regions", []) or []
        chunks: list[DocumentChunk] = []
        for offset, region in enumerate(regions):
            if not region.caption and not region.image_path:
                continue
            text = "\n\n".join(
                part
                for part in [
                    f"Figure p{page.get('page')}-img{offset + 1}:",
                    f"Caption: {region.caption}" if region.caption else "",
                    f"Image path: {region.image_path}" if region.image_path else "",
                ]
                if part
            )
            chunks.append(
                self._make_chunk(
                    text,
                    source,
                    module,
                    page.get("page"),
                    start_index + offset,
                    None,
                    chunk_type="visual",
                    page_start=page.get("page"),
                    page_end=page.get("page"),
                    page_image_paths=[region.image_path] if region.image_path else [],
                    visual_regions=[region],
                    extra_metadata=self._page_parse_metadata(page),
                )
            )
        return chunks

    def extract_pages(self, pdf_path: Path, render_visual_pages: bool = False) -> Generator[dict, None, None]:
        try:
            import fitz
        except ImportError:
            logger.error("pymupdf is not installed.")
            return
        try:
            doc = fitz.open(pdf_path)
            try:
                source = str(pdf_path.relative_to(self.pdf_dir))
            except ValueError:
                source = str(pdf_path)
            repeated_noise = self._document_repeated_noise(doc)
            in_navigation_section = False
            for page_index in range(len(doc)):
                page = doc[page_index]
                page_num = page_index + 1
                text_blocks = self.extract_clean_text_blocks(page, repeated_noise)
                is_navigation_page = _looks_like_toc_or_index_page(text_blocks) or (
                    in_navigation_section and _looks_like_toc_or_index_continuation_page(text_blocks)
                )
                in_navigation_section = is_navigation_page
                formulas = [] if is_navigation_page else self.extract_formula_candidates(doc, page_index, page_num, source, text_blocks)
                clean_text = "" if is_navigation_page else self._page_text_with_formulas(text_blocks, formulas)
                visual_regions: list[VisualRegion] = []
                if render_visual_pages and self.RENDER_VISUAL_CROPS and not is_navigation_page:
                    visual_regions = self.detect_visual_regions(page, text_blocks)
                    self.render_visual_regions(doc, page_index, source, visual_regions)
                page_image_paths = [region.image_path for region in visual_regions if region.image_path]
                yield {
                    "page": page_num,
                    "text": clean_text,
                    "has_visual_content": bool(visual_regions),
                    "page_image_path": "|".join(page_image_paths),
                    "page_image_paths": page_image_paths,
                    "visual_regions": visual_regions,
                    "formulas": formulas,
                    "tables": [],
                    "text_blocks": text_blocks,
                    "parser_backend": "pymupdf_v3",
                    "parse_quality": "ok",
                    "complexity_score": self.analyze_page_complexity(page, text_blocks, formulas, visual_regions),
                    "mineru_cache_key": "",
                    "mineru_used": False,
                }
            doc.close()
        except Exception as exc:
            logger.error("Error processing %s: %s", pdf_path, exc)

    def _document_repeated_noise(self, doc) -> set[str]:
        counts: dict[str, int] = {}
        page_count = len(doc)
        sample_count = min(page_count, 80)
        if sample_count < 4:
            return set()
        for page_index in range(sample_count):
            page = doc[page_index]
            height = float(page.rect.height)
            try:
                for block in page.get_text("blocks"):
                    text = _normalize_line(str(block[4] if len(block) > 4 else ""))
                    if not text or len(text) > 120 or _is_formula_number(text):
                        continue
                    y0 = float(block[1])
                    y1 = float(block[3])
                    if y1 < height * 0.12 or y0 > height * 0.88:
                        key = _noise_key(text)
                        if key:
                            counts[key] = counts.get(key, 0) + 1
            except Exception:
                continue
        threshold = max(3, math.ceil(sample_count * 0.18))
        return {key for key, count in counts.items() if count >= threshold}

    def extract_clean_text_blocks(self, page, repeated_noise: Optional[set[str]] = None) -> list[TextBlock]:
        repeated_noise = repeated_noise or set()
        page_height = float(page.rect.height)
        blocks: list[TextBlock] = []
        try:
            raw_blocks = page.get_text("blocks")
        except Exception:
            raw_blocks = []
        for block in raw_blocks:
            if len(block) < 5:
                continue
            x0, y0, x1, y1, raw_text = block[:5]
            text = self.clean_text(str(raw_text))
            if not text:
                continue
            if self._is_header_footer_block(text, (x0, y0, x1, y1), page_height, repeated_noise):
                continue
            kind = "caption" if _looks_like_caption(text) else "paragraph"
            blocks.append(TextBlock(text=text, bbox=(float(x0), float(y0), float(x1), float(y1)), kind=kind))
        return sorted(blocks, key=lambda item: ((item.bbox or (0, 0, 0, 0))[1], (item.bbox or (0, 0, 0, 0))[0]))

    def analyze_page_complexity(
        self,
        page,
        text_blocks: list[TextBlock],
        formulas: list[FormulaCandidate],
        visual_regions: list[VisualRegion],
    ) -> int:
        score = 0
        text = "\n".join(block.text for block in text_blocks)
        if len(formulas) >= 3:
            score += 2
        if _looks_like_table_page(text, text_blocks):
            score += 2
        if len(text.strip()) < 100 and visual_regions:
            score += 3
        if _looks_multicolumn(text_blocks, getattr(page, "rect", None)):
            score += 2
        if _looks_fragmented_text(text_blocks):
            score += 2
        if _looks_suspicious_text(text):
            score += 3
        if len(visual_regions) >= 2 and len(formulas) >= 1:
            score += 2
        if len(COMSOL_EXPRESSION_PATTERN.findall(text)) >= 4:
            score += 1
        return score

    def _should_use_mineru(self, pages: list[dict]) -> bool:
        if COMSOL_RAG_MINERU_MODE == "off":
            return False
        if COMSOL_RAG_MINERU_MODE == "all":
            return True
        return any(int(page.get("complexity_score", 0) or 0) >= COMSOL_RAG_MINERU_COMPLEXITY_THRESHOLD for page in pages)

    def _pages_from_mineru_blocks(self, blocks: list[MinerUBlock], source: str, cache_key: str) -> dict[int, dict]:
        pages: dict[int, dict] = {}
        for block in blocks:
            page_num = block.page or 1
            page = pages.setdefault(
                page_num,
                {
                    "page": page_num,
                    "text_parts": [],
                    "formulas": [],
                    "tables": [],
                    "visual_regions": [],
                    "page_image_paths": [],
                    "parser_backend": "mineru",
                    "parse_quality": "ok",
                    "complexity_score": COMSOL_RAG_MINERU_COMPLEXITY_THRESHOLD,
                    "mineru_cache_key": cache_key,
                    "mineru_used": True,
                },
            )
            if block.type == "equation":
                formula_id = f"p{page_num}-mineru-eq{len(page['formulas']) + 1}"
                formula = FormulaCandidate(
                    formula_id=formula_id,
                    page=page_num,
                    text=block.text,
                    latex=block.text,
                    bbox=block.bbox,
                    image_path=block.image_path,
                    raw_text=block.text,
                )
                page["formulas"].append(formula)
                page["text_parts"].append(self._formula_markdown(formula))
            elif block.type == "table":
                table_id = f"p{page_num}-table{len(page['tables']) + 1}"
                table = TableCandidate(
                    table_id=table_id,
                    page=page_num,
                    text=block.text,
                    html=block.html,
                    caption=block.caption,
                    bbox=block.bbox,
                )
                page["tables"].append(table)
                page["text_parts"].append("\n\n".join(part for part in [block.caption, block.html or block.text] if part))
            elif block.type == "image":
                bbox = block.bbox or (0.0, 0.0, 0.0, 0.0)
                region = VisualRegion("image", bbox, block.image_path, block.caption)
                page["visual_regions"].append(region)
                if block.image_path:
                    page["page_image_paths"].append(block.image_path)
                if block.caption:
                    page["text_parts"].append(block.caption)
            else:
                if block.text:
                    page["text_parts"].append(block.text)
        for page in pages.values():
            page["text"] = self.clean_text("\n\n".join(part for part in page.pop("text_parts", []) if part))
            page["has_visual_content"] = bool(page.get("visual_regions"))
            page["page_image_path"] = "|".join(page.get("page_image_paths", []))
        return pages

    def _merge_mineru_pages(self, pymupdf_pages: list[dict], mineru_pages: dict[int, dict], *, force_mineru: bool = False) -> list[dict]:
        output: list[dict] = []
        for page in pymupdf_pages:
            page_num = page.get("page")
            mineru_page = mineru_pages.get(page_num)
            if mineru_page and (force_mineru or int(page.get("complexity_score", 0) or 0) >= COMSOL_RAG_MINERU_COMPLEXITY_THRESHOLD):
                merged = dict(page)
                merged.update(mineru_page)
                merged["parser_backend"] = "mineru" if force_mineru else "hybrid"
                merged["complexity_score"] = max(
                    int(page.get("complexity_score", 0) or 0),
                    int(mineru_page.get("complexity_score", 0) or 0),
                )
                output.append(merged)
            else:
                fallback = dict(page)
                fallback["parser_backend"] = "pymupdf_v3"
                fallback["mineru_used"] = False
                output.append(fallback)
        extra_pages = [page for page_num, page in mineru_pages.items() if page_num not in {item.get("page") for item in pymupdf_pages}]
        output.extend(extra_pages)
        return sorted(output, key=lambda item: int(item.get("page", 0) or 0))

    def _is_header_footer_block(
        self,
        text: str,
        bbox: tuple[float, float, float, float],
        page_height: float,
        repeated_noise: set[str],
    ) -> bool:
        compact = _normalize_line(text)
        if not compact:
            return True
        if _is_formula_number(compact):
            return False
        y0, y1 = bbox[1], bbox[3]
        in_margin = y1 < page_height * 0.10 or y0 > page_height * 0.90
        if _is_page_number_or_header_noise(compact) and in_margin:
            return True
        if in_margin and _noise_key(compact) in repeated_noise:
            return True
        if re.fullmatch(r"\d+\s*[|/-]\s*Chapter\s+\d+.*", compact, flags=re.IGNORECASE):
            return True
        return False

    def _page_text_with_formulas(self, blocks: list[TextBlock], formulas: list[FormulaCandidate]) -> str:
        output: list[str] = []
        formula_by_text = {_normalized_fingerprint(item.text): item for item in formulas if item.text}
        used: set[str] = set()
        for block in blocks:
            formula = self._matching_formula(block.text, formula_by_text)
            if formula:
                output.append(self._formula_markdown(formula))
                used.add(formula.formula_id)
            else:
                output.append(block.text)
        for formula in formulas:
            if formula.formula_id not in used:
                output.append(self._formula_markdown(formula))
        return self.clean_text("\n\n".join(output))

    def extract_formula_candidates(
        self,
        doc,
        page_index: int,
        page_num: int,
        source: str,
        text_blocks: list[TextBlock],
    ) -> list[FormulaCandidate]:
        formulas: list[FormulaCandidate] = []
        seen: set[str] = set()
        for block in text_blocks:
            if not block.bbox:
                continue
            if not _looks_like_formula(block.text, block.bbox, doc[page_index].rect.width):
                continue
            formula_id = f"p{page_num}-eq{len(formulas) + 1}"
            image_path = self.render_formula_image(doc, page_index, source, formula_id, block.bbox)
            latex = self.ocr_formula(image_path) or _normalize_formula_text(block.text)
            key = _normalized_fingerprint(latex or block.text)
            if not key or key in seen:
                continue
            seen.add(key)
            formulas.append(
                FormulaCandidate(
                    formula_id=formula_id,
                    page=page_num,
                    text=block.text,
                    latex=latex,
                    bbox=block.bbox,
                    image_path=image_path,
                )
            )
        return formulas

    def ocr_formula(self, image_path: str) -> str:
        if not image_path or COMSOL_RAG_ENABLE_FORMULA_OCR in {"0", "false", "off", "disabled", "none"}:
            return ""
        if not self._latex_ocr_loaded:
            self._latex_ocr_loaded = True
            try:
                from pix2text import LatexOCR

                self._latex_ocr = LatexOCR()
            except Exception as exc:
                logger.info("Formula OCR unavailable; using formula text fallback: %s", exc)
                self._latex_ocr = None
        if self._latex_ocr is None:
            return ""
        try:
            result = self._latex_ocr(image_path)
            if isinstance(result, str):
                return result.strip()
            if isinstance(result, dict):
                return str(result.get("text") or result.get("latex") or "").strip()
            return str(result).strip()
        except Exception as exc:
            logger.info("Formula OCR failed for %s: %s", image_path, exc)
            return ""

    def render_formula_image(
        self,
        doc,
        page_index: int,
        source: str,
        formula_id: str,
        bbox: tuple[float, float, float, float] | None,
    ) -> str:
        if bbox is None:
            return ""
        try:
            import fitz
        except ImportError:
            return ""
        safe_source = _safe_path_stem(source)
        output_dir = self.formula_image_dir / safe_source
        output_dir.mkdir(parents=True, exist_ok=True)
        output_path = output_dir / f"{formula_id}.png"
        if output_path.exists():
            return str(output_path)
        page = doc[page_index]
        rect = _padded_rect(fitz, bbox, page.rect, 8)
        matrix = fitz.Matrix(self.FORMULA_IMAGE_ZOOM, self.FORMULA_IMAGE_ZOOM)
        pixmap = page.get_pixmap(matrix=matrix, clip=rect, alpha=False)
        pixmap.save(str(output_path))
        return str(output_path)

    def detect_visual_regions(self, page, text_blocks: Optional[list[TextBlock]] = None) -> list[VisualRegion]:
        text_blocks = text_blocks or []
        page_rect = page.rect
        page_area = float(page_rect.width * page_rect.height)
        candidates: list[VisualRegion] = []
        try:
            for block in page.get_text("dict").get("blocks", []):
                if block.get("type") != 1 or not block.get("bbox"):
                    continue
                bbox = tuple(float(v) for v in block["bbox"])
                if self._is_useful_visual_bbox(bbox, page_rect, page_area, text_blocks, "image"):
                    candidates.append(VisualRegion("image", bbox))
        except Exception:
            pass
        drawing_boxes = self._drawing_regions(page)
        for bbox in drawing_boxes:
            if self._is_useful_visual_bbox(bbox, page_rect, page_area, text_blocks, "diagram"):
                candidates.append(VisualRegion("diagram", bbox))
        return _merge_visual_regions(candidates, page_area)

    def _drawing_regions(self, page) -> list[tuple[float, float, float, float]]:
        boxes: list[tuple[float, float, float, float]] = []
        try:
            for drawing in page.get_drawings():
                rect = drawing.get("rect")
                if rect is None:
                    continue
                bbox = (float(rect.x0), float(rect.y0), float(rect.x1), float(rect.y1))
                width = bbox[2] - bbox[0]
                height = bbox[3] - bbox[1]
                if width < 10 or height < 10:
                    continue
                boxes.append(bbox)
        except Exception:
            return []
        return _cluster_boxes(boxes, max_gap=18)

    def _is_useful_visual_bbox(
        self,
        bbox: tuple[float, float, float, float],
        page_rect,
        page_area: float,
        text_blocks: list[TextBlock],
        kind: str,
    ) -> bool:
        x0, y0, x1, y1 = bbox
        width = x1 - x0
        height = y1 - y0
        area = width * height
        if width < 80 or height < 60 or area < page_area * 0.015:
            return False
        if y1 < page_rect.height * 0.12 or y0 > page_rect.height * 0.90:
            return False
        if area > page_area * 0.80:
            return False
        caption_near = any(_looks_like_caption(block.text) and _vertical_gap(bbox, block.bbox) <= 80 for block in text_blocks if block.bbox)
        if kind == "image" and (area >= page_area * 0.025 or caption_near):
            return True
        if kind == "diagram" and (area >= page_area * 0.035 or caption_near):
            return True
        return False

    def render_visual_regions(self, doc, page_index: int, source: str, regions: list[VisualRegion]) -> None:
        try:
            import fitz
        except ImportError:
            return
        safe_source = _safe_path_stem(source)
        output_dir = self.page_image_dir / safe_source
        output_dir.mkdir(parents=True, exist_ok=True)
        page = doc[page_index]
        for index, region in enumerate(regions, start=1):
            output_path = output_dir / f"page_{page_index + 1:04d}_{region.kind}_{index:02d}.png"
            region.image_path = str(output_path)
            if output_path.exists():
                continue
            rect = _padded_rect(fitz, region.bbox, page.rect, 10)
            matrix = fitz.Matrix(self.PAGE_IMAGE_ZOOM, self.PAGE_IMAGE_ZOOM)
            pixmap = page.get_pixmap(matrix=matrix, clip=rect, alpha=False)
            pixmap.save(str(output_path))

    def page_has_visual_content(self, page) -> bool:
        return bool(self.detect_visual_regions(page))

    def render_page_image(self, doc, page_index: int, source: str) -> str:
        try:
            import fitz
        except ImportError:
            return ""
        safe_source = _safe_path_stem(source)
        output_dir = self.page_image_dir / safe_source
        output_dir.mkdir(parents=True, exist_ok=True)
        output_path = output_dir / f"page_{page_index + 1:04d}.png"
        if output_path.exists():
            return str(output_path)
        page = doc[page_index]
        matrix = fitz.Matrix(self.PAGE_IMAGE_ZOOM, self.PAGE_IMAGE_ZOOM)
        pixmap = page.get_pixmap(matrix=matrix, alpha=False)
        pixmap.save(str(output_path))
        return str(output_path)

    def create_cross_page_chunks(
        self,
        pages: list[dict],
        source: str,
        module: str,
        page_images: Optional[dict[int, list[str] | str]] = None,
    ) -> list[DocumentChunk]:
        chunks: list[DocumentChunk] = []
        page_images = page_images or {}
        for index in range(len(pages) - 1):
            left = pages[index]
            right = pages[index + 1]
            left_text = self.clean_text(left.get("text", ""))
            right_text = self.clean_text(right.get("text", ""))
            if len(left_text) < self.MIN_CHUNK_SIZE // 2 or len(right_text) < self.MIN_CHUNK_SIZE // 2:
                continue
            tail = _complete_sentence_tail(left_text, self.CHUNK_OVERLAP_TOKENS * 2 or 120)
            head = _complete_sentence_head(right_text, self.CHUNK_OVERLAP_TOKENS * 2 or 120)
            bridge_text = self.clean_text(f"{tail}\n\n{head}")
            if len(bridge_text) < self.MIN_CHUNK_SIZE:
                continue
            if _normalized_fingerprint(tail) == _normalized_fingerprint(head):
                continue
            image_paths = _as_path_list(page_images.get(left["page"])) + _as_path_list(page_images.get(right["page"]))
            chunks.append(
                self._make_chunk(
                    bridge_text,
                    source,
                    module,
                    left["page"],
                    len(chunks),
                    None,
                    chunk_type="cross_page",
                    page_start=left["page"],
                    page_end=right["page"],
                    page_image_paths=image_paths,
                )
            )
        return chunks

    def process_all_pdfs(self, limit: Optional[int] = None) -> list[DocumentChunk]:
        pdf_files = self.get_pdf_files()
        if limit is not None:
            pdf_files = pdf_files[:limit]
        chunks: list[DocumentChunk] = []
        for pdf_path in pdf_files:
            chunks.extend(self.process_pdf(pdf_path))
        return chunks

    def get_available_modules(self) -> list[dict]:
        modules: dict[str, dict] = {}
        for pdf_path in self.get_pdf_files():
            module = self.get_module_name(pdf_path)
            modules.setdefault(module, {"name": module, "files": [], "file_count": 0})
            modules[module]["files"].append(pdf_path.name)
            modules[module]["file_count"] += 1
        return sorted(modules.values(), key=lambda item: item["name"])


def check_pdf_dependencies() -> dict:
    deps = {"pymupdf": False, "chromadb": False, "pix2text": False, "mineru": False}
    try:
        import fitz  # noqa: F401

        deps["pymupdf"] = True
    except ImportError:
        pass
    try:
        import chromadb  # noqa: F401

        deps["chromadb"] = True
    except ImportError:
        pass
    try:
        import pix2text  # noqa: F401

        deps["pix2text"] = True
    except ImportError:
        pass
    deps["mineru"] = bool(mineru_status().get("available"))
    return deps


def _safe_path_stem(value: str) -> str:
    stem = value.replace("/", "_").replace("\\", "_")
    stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", stem)
    return stem.replace(".pdf", "")[:180]


def _normalized_fingerprint(value: str) -> str:
    return re.sub(r"\W+", "", value or "").lower()


def _normalize_line(value: str) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def _noise_key(value: str) -> str:
    normalized = _normalize_line(value).lower()
    normalized = re.sub(r"\d+", "#", normalized)
    normalized = re.sub(r"\W+", " ", normalized).strip()
    return normalized


def _is_page_number_or_header_noise(value: str) -> bool:
    stripped = _normalize_line(value)
    if re.fullmatch(r"\d{1,4}", stripped):
        return True
    if re.fullmatch(r"(?:page\s*)?\d+\s*[|/]\s*\d+", stripped, flags=re.IGNORECASE):
        return True
    if re.fullmatch(r"\d+\s*[|/-]\s*(?:chapter|appendix)\b.*", stripped, flags=re.IGNORECASE):
        return True
    if re.fullmatch(r"(?:comsol|ac/dc|cfd|heat transfer|.*module).*(?:user.?s guide|reference manual)", stripped, flags=re.IGNORECASE):
        return True
    return False


def _is_formula_number(value: str) -> bool:
    return bool(EQUATION_NUMBER_PATTERN.match(_normalize_line(value)))


def _looks_like_formula(text: str, bbox: tuple[float, float, float, float] | None = None, page_width: float = 0) -> bool:
    stripped = _normalize_line(text)
    if not stripped or len(stripped) > 500:
        return False
    if _looks_like_web_or_contact_line(stripped):
        return False
    if _looks_like_caption(stripped):
        return False
    if _is_formula_number(stripped):
        return False
    symbol_count = len(MATH_SYMBOL_PATTERN.findall(stripped))
    token_count = max(len(re.findall(r"\w+|\S", stripped)), 1)
    math_density = symbol_count / token_count
    has_equation_number = bool(re.search(r"\(\d+(?:[.-]\d+)+\)\s*$", stripped))
    has_expression = bool(COMSOL_EXPRESSION_PATTERN.search(stripped))
    has_equality = "=" in stripped or "<=" in stripped or ">=" in stripped
    centered = False
    if bbox and page_width:
        x0, _, x1, _ = bbox
        center = (x0 + x1) / 2
        centered = abs(center - (page_width / 2)) < page_width * 0.18
    return (has_equality and (math_density >= 0.14 or centered)) or has_equation_number or (has_expression and math_density >= 0.10)


def _looks_like_web_or_contact_line(text: str) -> bool:
    stripped = _normalize_line(text).lower()
    if re.search(r"\b(?:https?://|www\.|[\w.-]+@[\w.-]+\.[a-z]{2,})", stripped):
        return True
    if re.search(r"\b[a-z0-9.-]+\.(?:com|org|net|edu|gov|io|se|cn)(?:/|\b)", stripped):
        return True
    return False


def _normalize_formula_text(text: str) -> str:
    value = _normalize_line(text)

    value = re.sub(r"\s+", " ", value)
    return value.strip()


def _looks_like_caption(text: str) -> bool:
    stripped = _normalize_line(text)
    return bool(re.match(r"^(Figure|Fig\.|Table)\s+\d", stripped, flags=re.IGNORECASE))


def _looks_like_toc_or_index_page(blocks: list[TextBlock]) -> bool:
    if len(blocks) < 6:
        return False
    lines = [_normalize_line(block.text) for block in blocks if _normalize_line(block.text)]
    if len(lines) < 6:
        return False
    normalized_lines = [_deletterspaced_line(line) for line in lines]
    page_head = " ".join(normalized_lines[:4]).lower()
    has_navigation_heading = bool(re.search(r"\b(contents|table of contents|index)\b", page_head, flags=re.IGNORECASE))
    leader_entries = sum(1 for line in normalized_lines if _looks_like_toc_entry(line))
    trailing_page_entries = sum(
        1
        for line in normalized_lines
        if re.search(r"\b\d{1,4}\s*$", line) and len(line.split()) >= 2 and not _looks_like_formula(line)
    )
    chapter_entries = sum(1 for line in normalized_lines if re.search(r"\b(chapter|appendix)\s+\d+\b", line, flags=re.IGNORECASE))
    entry_ratio = max(leader_entries, trailing_page_entries) / max(len(normalized_lines), 1)
    return (has_navigation_heading and (leader_entries >= 4 or trailing_page_entries >= 8)) or (
        leader_entries >= 8 and leader_entries / max(len(normalized_lines), 1) >= 0.35
    ) or (
        chapter_entries >= 2 and entry_ratio >= 0.45 and max(leader_entries, trailing_page_entries) >= 8
    )


def _looks_like_toc_or_index_continuation_page(blocks: list[TextBlock]) -> bool:
    if not blocks:
        return True
    lines = [_deletterspaced_line(block.text) for block in blocks if _normalize_line(block.text)]
    if not lines:
        return True
    leader_entries = sum(1 for line in lines if _looks_like_toc_entry(line))
    trailing_page_entries = sum(
        1
        for line in lines
        if re.search(r"\b\d{1,4}\s*$", line) and len(line.split()) >= 3 and not _looks_like_formula(line)
    )
    navigation_headings = sum(
        1
        for line in lines
        if re.search(r"\b(chapter|appendix|index|glossary|overview|reference)\b", line, flags=re.IGNORECASE)
        and len(line.split()) <= 10
    )
    entry_count = max(leader_entries, trailing_page_entries)
    entry_ratio = entry_count / max(len(lines), 1)
    return (
        entry_count >= 2
        and entry_ratio >= 0.25
        and navigation_headings >= 1
        and not any(_looks_like_caption(line) for line in lines)
    )


def _looks_like_toc_entry(line: str) -> bool:
    if len(line) > 220:
        return False
    if re.search(r"(?:\.\s*){4,}\d{1,4}\s*$", line):
        return True
    if re.search(r"\s{2,}\d{1,4}\s*$", line) and len(line.split()) >= 3:
        return True
    return False


def _deletterspaced_line(line: str) -> str:
    value = _normalize_line(line)
    tokens = value.split()
    output: list[str] = []
    pending: list[str] = []

    def flush_pending() -> None:
        nonlocal pending
        if pending:
            output.append("".join(pending) if len(pending) >= 3 else " ".join(pending))
            pending = []

    for token in tokens:
        if re.fullmatch(r"[A-Za-z]", token):
            pending.append(token)
        else:
            flush_pending()
            output.append(token)
    flush_pending()
    return " ".join(output)


def _paragraphs(text: str) -> list[str]:
    paragraphs = [part.strip() for part in re.split(r"\n\s*\n", text or "") if part.strip()]
    if len(paragraphs) <= 1:
        paragraphs = [part.strip() for part in (text or "").splitlines() if part.strip()]
    return paragraphs


def _estimate_tokens(text: str) -> int:
    if not text:
        return 0
    ascii_tokens = re.findall(r"[A-Za-z0-9_.()]+|[^\sA-Za-z0-9_.()]", text)
    return max(1, len(ascii_tokens))


def _extract_terms(text: str, patterns: list[str]) -> list[str]:
    terms: list[str] = []
    for pattern in patterns:
        flags = 0 if "\\" in pattern else re.IGNORECASE
        if re.search(pattern, text, flags=flags):
            cleaned = pattern.replace(r"\b", "").replace("\\", "")
            terms.append(cleaned)
    return sorted(set(terms))


def _physics_hints(text: str, module: str) -> list[str]:
    lower = f"{module} {text}".lower()
    hints = []
    if any(term in lower for term in ["electrostatic", "electric potential", "terminal", "ground", "acdc"]):
        hints.append("electrostatics")
    if any(term in lower for term in ["heat transfer", "thermal", "temperature", "heat flux"]):
        hints.append("heat_transfer")
    if any(term in lower for term in ["laminar flow", "fluid flow", "inlet", "outlet", "navier"]):
        hints.append("fluid_flow")
    if any(term in lower for term in ["solid mechanics", "stress", "strain", "von mises", "fixed constraint"]):
        hints.append("solid_mechanics")
    return sorted(set(hints))


def _round_bbox(bbox: tuple[float, float, float, float]) -> list[float]:
    return [round(value, 2) for value in bbox]


def _compact_json(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _metadata_safe(metadata: dict) -> dict:
    safe: dict = {}
    for key, value in metadata.items():
        if value is None:
            safe[key] = ""
        elif isinstance(value, (str, int, float, bool)):
            safe[key] = value
        else:
            safe[key] = _compact_json(value)
    return safe


def _padded_rect(fitz_module, bbox: tuple[float, float, float, float], page_rect, pad: float):
    x0, y0, x1, y1 = bbox
    return fitz_module.Rect(
        max(page_rect.x0, x0 - pad),
        max(page_rect.y0, y0 - pad),
        min(page_rect.x1, x1 + pad),
        min(page_rect.y1, y1 + pad),
    )


def _vertical_gap(left: tuple[float, float, float, float], right: tuple[float, float, float, float] | None) -> float:
    if right is None:
        return 999999.0
    if left[3] < right[1]:
        return right[1] - left[3]
    if right[3] < left[1]:
        return left[1] - right[3]
    return 0.0


def _intersects_or_close(a: tuple[float, float, float, float], b: tuple[float, float, float, float], gap: float) -> bool:
    return not (a[2] + gap < b[0] or b[2] + gap < a[0] or a[3] + gap < b[1] or b[3] + gap < a[1])


def _union_bbox(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def _cluster_boxes(boxes: list[tuple[float, float, float, float]], max_gap: float = 12) -> list[tuple[float, float, float, float]]:
    clusters: list[tuple[float, float, float, float]] = []
    for bbox in boxes:
        merged = False
        for index, existing in enumerate(clusters):
            if _intersects_or_close(existing, bbox, max_gap):
                clusters[index] = _union_bbox(existing, bbox)
                merged = True
                break
        if not merged:
            clusters.append(bbox)
    return clusters


def _merge_visual_regions(regions: list[VisualRegion], page_area: float) -> list[VisualRegion]:
    merged: list[VisualRegion] = []
    for region in sorted(regions, key=lambda item: (item.bbox[1], item.bbox[0])):
        attached = False
        for index, existing in enumerate(merged):
            if _intersects_or_close(existing.bbox, region.bbox, 14):
                kind = existing.kind if existing.kind == region.kind else "visual"
                merged[index] = VisualRegion(kind, _union_bbox(existing.bbox, region.bbox), existing.image_path)
                attached = True
                break
        if not attached:
            merged.append(region)
    output: list[VisualRegion] = []
    for region in merged:
        width = region.bbox[2] - region.bbox[0]
        height = region.bbox[3] - region.bbox[1]
        if width * height >= page_area * 0.015 and len(output) < 12:
            output.append(region)
    return output


def _as_path_list(value) -> list[str]:
    if isinstance(value, str):
        return [item for item in value.split("|") if item]
    if isinstance(value, list):
        return [str(item) for item in value if item]
    return []


def _looks_like_table_page(text: str, blocks: list[TextBlock]) -> bool:
    lower = text.lower()
    table_terms = ["setting", "description", "expression", "unit", "value", "name"]
    term_hits = sum(1 for term in table_terms if term in lower)
    short_blocks = sum(1 for block in blocks if len(block.text.split()) <= 5)
    return term_hits >= 3 or (short_blocks >= 12 and len(blocks) >= 16)


def _looks_multicolumn(blocks: list[TextBlock], rect) -> bool:
    if rect is None or len(blocks) < 8:
        return False
    width = float(getattr(rect, "width", 0) or 0)
    if width <= 0:
        return False
    left = 0
    right = 0
    for block in blocks:
        if not block.bbox:
            continue
        center = (block.bbox[0] + block.bbox[2]) / 2
        if center < width * 0.45:
            left += 1
        elif center > width * 0.55:
            right += 1
    return left >= 4 and right >= 4


def _looks_fragmented_text(blocks: list[TextBlock]) -> bool:
    if len(blocks) < 18:
        return False
    short = sum(1 for block in blocks if len(block.text.strip()) <= 18)
    return short / max(len(blocks), 1) >= 0.45


def _looks_suspicious_text(text: str) -> bool:
    if not text:
        return False
    replacement_count = text.count("\ufffd")
    odd_ratio = len(re.findall(r"[^A-Za-z0-9\s.,;:()_\-/+=<>\\\[\]{}]", text)) / max(len(text), 1)
    return replacement_count >= 3 or odd_ratio > 0.18


def _complete_sentence_tail(text: str, token_budget: int) -> str:
    sentences = [item.strip() for item in SENTENCE_END_PATTERN.split(re.sub(r"\s+", " ", text)) if item.strip()]
    output: list[str] = []
    tokens = 0
    for sentence in reversed(sentences):
        tokens += _estimate_tokens(sentence)
        output.insert(0, sentence)
        if tokens >= token_budget:
            break
    return " ".join(output).strip()


def _complete_sentence_head(text: str, token_budget: int) -> str:
    sentences = [item.strip() for item in SENTENCE_END_PATTERN.split(re.sub(r"\s+", " ", text)) if item.strip()]
    output: list[str] = []
    tokens = 0
    for sentence in sentences:
        tokens += _estimate_tokens(sentence)
        output.append(sentence)
        if tokens >= token_budget:
            break
    return " ".join(output).strip()


def _formula_context(formula_text: str, sentences: list[str]) -> str:
    formula_key = _normalized_fingerprint(formula_text)
    if not formula_key:
        return ""
    for index, sentence in enumerate(sentences):
        sentence_key = _normalized_fingerprint(sentence)
        if formula_key in sentence_key or sentence_key in formula_key:
            start = max(0, index - 1)
            end = min(len(sentences), index + 2)
            return " ".join(sentences[start:end]).strip()
    return " ".join(sentences[:2]).strip()
