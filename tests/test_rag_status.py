import json

from comsol_agent_mcp.knowledge.pdf_processor import (
    FormulaCandidate,
    PDFProcessor,
    TableCandidate,
    TextBlock,
    VisualRegion,
    _looks_like_toc_or_index_continuation_page,
    _looks_like_toc_or_index_page,
)
from comsol_agent_mcp.knowledge.mineru_adapter import MinerUAdapter
from comsol_agent_mcp.knowledge import retriever
from comsol_agent_mcp.knowledge.retriever import (
    VectorRetriever,
    _package_chunk_metadata,
    _search_metadata,
    heuristic_rerank_score,
    rag_list_modules,
    rag_status,
)
from comsol_agent_mcp.knowledge.embeddings import DashScopeEmbeddingConfig, DashScopeEmbeddingFunction, EmbeddingConfigurationError


def test_pdf_processor_handles_missing_directory(tmp_path):
    processor = PDFProcessor(tmp_path / "missing")
    assert processor.get_pdf_files() == []
    assert processor.get_available_modules() == []


def test_rag_status_shape():
    status = rag_status()
    assert status["success"] is True
    assert "dependencies" in status
    assert "pdf_count" in status
    assert status["embedding"]["model"] == "text-embedding-v4"
    assert status["embedding"]["dimension"] == 1024
    assert status["rerank"]["fetch_k"] == 40
    assert status["rerank"]["default_return_k"] == 5
    assert status["chunking"]["method"] == "token_sentence_formula_visual_v3"
    assert "max_chunk_tokens" in status["chunking"]
    assert "section_title" in status["chunking"]["metadata_fields"]
    assert "page_image_paths" in status["chunking"]["metadata_fields"]
    assert "formula_image_paths" in status["chunking"]["metadata_fields"]
    assert "formula_ocr" in status
    assert "pdf_parser" in status
    assert status["pdf_parser"]["backend"] in {"hybrid", "pymupdf", "mineru"}


def test_rag_list_modules_shape():
    result = rag_list_modules()
    assert result["success"] is True
    assert "modules" in result
    assert "count" in result


def test_pdf_processor_adds_section_and_domain_metadata():
    processor = PDFProcessor()
    chunks = processor.split_into_chunks(
        "Terminal Boundary\n"
        "Electrostatic terminal boundary conditions use Terminal and Ground. "
        "The expression es.intWe can be used with 2*es.intWe/V0^2 for capacitance. "
        "model.param().set can define V0. " * 8,
        source="ACDC_Module/Guide.pdf",
        module="ACDC_Module",
        page=10,
    )
    assert chunks
    first = chunks[0]
    assert first.page == 10
    assert first.metadata["chunk_type"] == "page"
    assert first.metadata["page_start"] == 10
    assert first.metadata["page_end"] == 10
    assert first.metadata["chunk_index"] == 0
    assert "electrostatics" in first.metadata["physics_hint"]
    assert "Terminal" in first.metadata["boundary_terms"]
    assert "es.intWe" in first.metadata["expression_terms"]
    assert "has_formula" in first.metadata
    assert "visual_count" in first.metadata
    assert first.metadata["parser_backend"] == "pymupdf_v3"


class FakeCollection:
    def __init__(self):
        self.requested_n_results = None

    def count(self):
        return 100

    def query(self, query_texts, n_results, where, include):
        self.requested_n_results = n_results
        return {
            "documents": [[
                "generic documentation about meshes",
                "HeatFluxBoundary uses q0 for heat flux boundary conditions and TemperatureBoundary uses T0",
                "another unrelated page",
            ]],
            "metadatas": [[
                {"source": "COMSOL_Multiphysics/COMSOL_ReferenceManual.pdf", "module": "COMSOL_Multiphysics", "page": 1, "page_start": 1, "page_end": 1, "chunk_type": "page"},
                {"source": "Heat_Transfer_Module/HeatTransferModuleUsersGuide.pdf", "module": "Heat_Transfer_Module", "page": 42, "page_start": 42, "page_end": 42, "chunk_type": "page"},
                {"source": "CFD_Module/CFDModuleUsersGuide.pdf", "module": "CFD_Module", "page": 5, "page_start": 5, "page_end": 5, "chunk_type": "page"},
            ]],
            "distances": [[0.2, 0.45, 0.1]],
        }


def test_pdf_processor_adds_cross_page_chunks():
    processor = PDFProcessor()
    pages = [
        {"page": 1, "text": "Intro\n" + "A long electrostatic terminal paragraph continues across the page. " * 12},
        {"page": 2, "text": "The continuation explains Ground and Terminal boundary settings. " * 12},
    ]
    chunks = processor.create_cross_page_chunks(
        pages,
        source="ACDC_Module/Guide.pdf",
        module="ACDC_Module",
        page_images={2: ["knowledge_base/page_images/guide/page_0002_diagram_01.png"]},
    )
    assert chunks
    chunk = chunks[0]
    assert chunk.metadata["chunk_type"] == "cross_page"
    assert chunk.metadata["page_start"] == 1
    assert chunk.metadata["page_end"] == 2
    assert chunk.metadata["is_cross_page"] is True
    assert "page_0002_diagram_01.png" in chunk.metadata["page_image_paths"]


def test_chunking_preserves_sentence_boundaries_when_token_limit_is_reached(monkeypatch):
    monkeypatch.setattr(PDFProcessor, "MAX_CHUNK_TOKENS", 18)
    monkeypatch.setattr(PDFProcessor, "CHUNK_OVERLAP_TOKENS", 0)
    monkeypatch.setattr(PDFProcessor, "MIN_CHUNK_SIZE", 20)
    processor = PDFProcessor()
    text = (
        "Sentence one has several words and ends cleanly. "
        "Sentence two has several words and also ends cleanly. "
        "Sentence three has several words and ends cleanly."
    )
    chunks = processor.split_into_chunks(text, "Guide.pdf", "Module", page=1)
    assert len(chunks) >= 2
    assert all(chunk.text.endswith(".") for chunk in chunks)
    assert "Sentence tw" not in chunks[0].text[-20:]


def test_oversized_unit_records_split_reason(monkeypatch):
    monkeypatch.setattr(PDFProcessor, "MAX_CHUNK_TOKENS", 8)
    monkeypatch.setattr(PDFProcessor, "CHUNK_OVERLAP_TOKENS", 0)
    monkeypatch.setattr(PDFProcessor, "MIN_CHUNK_SIZE", 20)
    processor = PDFProcessor()
    text = " ".join(f"word{i}" for i in range(40))
    chunks = processor.split_into_chunks(text, "Guide.pdf", "Module", page=1)
    assert chunks
    assert any(chunk.metadata["split_reason"] == "oversized_unit" for chunk in chunks)


def test_formula_is_embedded_in_context_and_formula_chunk():
    processor = PDFProcessor()
    formula = FormulaCandidate(
        formula_id="p42-eq1",
        page=42,
        text="C = 2*es.intWe/V0^2",
        latex=r"C = \frac{2W_e}{V_0^2}",
        image_path="knowledge_base/formula_images/p42-eq1.png",
    )
    page = {
        "page": 42,
        "text": (
            "The capacitance can be computed from the stored electric energy.\n\n"
            "C = 2*es.intWe/V0^2\n\n"
            "Use the terminal voltage V0 for normalization."
        ),
        "formulas": [formula],
    }
    chunks = processor.split_into_chunks(
        page["text"],
        "ACDC_Module/Guide.pdf",
        "ACDC_Module",
        page=42,
        formulas=[formula],
    )
    formula_chunks = processor.create_formula_chunks(page, "ACDC_Module/Guide.pdf", "ACDC_Module")
    assert any("$$" in chunk.text and "Equation p42-eq1" in chunk.text for chunk in chunks)
    assert formula_chunks[0].metadata["chunk_type"] == "formula"
    assert formula_chunks[0].metadata["has_formula"] is True
    assert "p42-eq1.png" in formula_chunks[0].metadata["formula_image_paths"]


def test_formula_detection_ignores_web_links():
    from comsol_agent_mcp.knowledge.pdf_processor import _looks_like_formula

    assert not _looks_like_formula("Product Download: www.comsol.com/product-download")
    assert not _looks_like_formula("Support Knowledge Base: https://www.comsol.com/support/knowledgebase")


def test_header_footer_page_numbers_are_filtered_without_dropping_formula_numbers():
    processor = PDFProcessor()
    repeated = {"comsol multiphysics reference manual", "chapter # electrostatics"}
    assert processor._is_header_footer_block("COMSOL Multiphysics Reference Manual", (10, 12, 300, 25), 800, repeated)
    assert processor._is_header_footer_block("12", (280, 770, 300, 790), 800, repeated)
    assert not processor._is_header_footer_block("(3-12)", (260, 400, 310, 420), 800, repeated)


def test_visual_bbox_filters_decorative_items_and_keeps_captioned_figures():
    processor = PDFProcessor()

    class PageRect:
        width = 600
        height = 800

    page_area = PageRect.width * PageRect.height
    caption = TextBlock("Figure 2-1: Electric field lines.", (80, 360, 300, 382), "caption")
    tiny_logo = (20, 20, 55, 45)
    thin_line = (80, 100, 520, 103)
    captioned = (80, 170, 360, 330)
    assert not processor._is_useful_visual_bbox(tiny_logo, PageRect, page_area, [caption], "image")
    assert not processor._is_useful_visual_bbox(thin_line, PageRect, page_area, [caption], "diagram")
    assert processor._is_useful_visual_bbox(captioned, PageRect, page_area, [caption], "image")


def test_toc_pages_are_detected_so_visual_crops_can_skip_them():
    toc_blocks = [
        TextBlock("C o n t e n t s", (80, 60, 220, 80)),
        TextBlock("C h a p t e r 1 : I n t r o d u c t i o n", (80, 110, 430, 130)),
        TextBlock("What Can the AC/DC Module Do?. . . . . . . . . . . . . . . . 20", (80, 150, 520, 170)),
        TextBlock("AC/DC Module Physics Interface Guide . . . . . . . . . . . . 21", (80, 178, 520, 198)),
        TextBlock("Common Physics Interface and Feature Settings and Nodes . . . . 31", (80, 206, 520, 226)),
        TextBlock("Maxwell's Equations. . . . . . . . . . . . . . . . . . . . . 40", (80, 234, 520, 254)),
        TextBlock("Boundary Conditions . . . . . . . . . . . . . . . . . . . . 43", (80, 262, 520, 282)),
        TextBlock("Material Properties . . . . . . . . . . . . . . . . . . . . 48", (80, 290, 520, 310)),
    ]
    normal_blocks = [
        TextBlock("Electric field visualization", (80, 60, 260, 80)),
        TextBlock("Figure 2-1: Electric field lines near a terminal.", (80, 360, 420, 382)),
        TextBlock(
            "The plot shows the local field distribution around the conductor and helps choose boundary conditions.",
            (80, 410, 520, 450),
        ),
        TextBlock("Use Terminal and Ground to define the electrostatic potential difference.", (80, 470, 520, 500)),
        TextBlock("This page contains explanatory prose, not a navigation list.", (80, 520, 520, 550)),
        TextBlock("The result can be compared with capacitance calculations.", (80, 570, 520, 600)),
    ]
    assert _looks_like_toc_or_index_page(toc_blocks)
    assert not _looks_like_toc_or_index_page(normal_blocks)


def test_toc_continuation_pages_are_detected_after_toc_has_started():
    continuation_blocks = [
        TextBlock("The Joule Heating and Thermal Expansion Interface", (80, 80, 420, 100)),
        TextBlock("Electromagnetic Heating . . . . . . . . . . . . . . . . . . . 511", (80, 130, 520, 150)),
        TextBlock("Overview of Electromagnetics-Structure Interaction Interfaces 513", (80, 180, 520, 200)),
        TextBlock("The Magnetohydrodynamics Interface", (80, 230, 420, 250)),
        TextBlock("Magnetohydrodynamics . . . . . . . . . . . . . . . . . . . . 518", (80, 280, 520, 300)),
        TextBlock("C h a p t e r 8 : G l o s s a r y", (80, 330, 420, 350)),
        TextBlock("Glossary of Terms", (80, 380, 260, 400)),
        TextBlock("Index", (80, 430, 160, 450)),
    ]
    normal_blocks = [
        TextBlock("Electromagnetic Heating", (80, 80, 280, 100)),
        TextBlock("The Joule Heating interface couples electric currents and heat transfer.", (80, 130, 520, 160)),
        TextBlock("Figure 1: Temperature distribution in a conductor.", (80, 300, 420, 320)),
        TextBlock("Use the multiphysics node when both interfaces share a domain.", (80, 360, 520, 390)),
    ]
    assert _looks_like_toc_or_index_continuation_page(continuation_blocks)
    assert not _looks_like_toc_or_index_continuation_page(normal_blocks)


def test_search_metadata_exposes_v3_fields():
    meta = retriever._search_metadata(
        {
            "page": 7,
            "page_image_paths": "a.png|b.png",
            "formula_image_paths": "eq.png",
            "has_formula": True,
            "formula_count": 1,
            "formula_latex": "C = 2W/V^2",
            "formula_raw_text": "C = 2*es.intWe/V0^2",
            "visual_count": 2,
            "visual_kinds": "image,diagram",
            "visual_regions_json": "[]",
            "split_reason": "",
            "parser_backend": "hybrid",
            "parse_quality": "ok",
            "complexity_score": 4,
            "mineru_cache_key": "abc",
            "mineru_used": True,
            "mineru_error": "",
            "table_html": "<table></table>",
            "table_caption": "Settings",
        }
    )
    assert meta["page_image_paths"] == ["a.png", "b.png"]
    assert meta["formula_image_paths"] == ["eq.png"]
    assert meta["has_formula"] is True
    assert meta["formula_count"] == 1
    assert meta["parser_backend"] == "hybrid"
    assert meta["mineru_used"] is True
    assert meta["mineru_error"] == ""
    assert meta["table_caption"] == "Settings"


def test_package_chunk_metadata_maps_precleaned_fields():
    chunk = {
        "chunk_id": "ACDC_Module_ACDCModuleUsersGuide__c000005",
        "doc_id": "ACDC_Module_ACDCModuleUsersGuide",
        "source_pdf": "ACDC_Module/ACDCModuleUsersGuide.pdf",
        "module": "ACDC_Module",
        "chunk_type": "table_chunk",
        "title": "AC/DC Module Physics Interface Guide",
        "section_path": ["Introduction", "About the AC/DC Module"],
        "page_start": 22,
        "page_end": 22,
        "text": "Terminal and Ground settings use es.V and es.intWe.\n\n| TAG | ec |",
        "embedding_text": "Introduction > About the AC/DC Module\nTerminal and Ground settings",
        "image_links": ["assets/tables/doc/table.jpg"],
        "table_ids": ["tbl1"],
        "formula_ids": [],
        "token_count": 42,
        "split_reason": "table_atom",
    }
    metadata = _package_chunk_metadata(chunk)
    assert metadata["source"] == "ACDC_Module/ACDCModuleUsersGuide.pdf"
    assert metadata["chapter"] == "AC/DC Module Physics Interface Guide"
    assert metadata["section_title"] == "AC/DC Module Physics Interface Guide"
    assert metadata["page"] == 22
    assert metadata["page_start"] == 22
    assert metadata["page_end"] == 22
    assert metadata["page_image_paths"] == "assets/tables/doc/table.jpg"
    assert metadata["section_path_text"] == "Introduction > About the AC/DC Module"
    assert metadata["section_path"] == '["Introduction","About the AC/DC Module"]'
    assert metadata["table_ids"] == '["tbl1"]'
    assert metadata["chunk_type"] == "table_chunk"
    assert metadata["chunk_index"] == 5
    assert "Ground" in metadata["boundary_terms"]
    assert "es.intWe" in metadata["expression_terms"]
    exposed = _search_metadata(metadata)
    assert exposed["section_path"] == ["Introduction", "About the AC/DC Module"]
    assert exposed["image_links"] == ["assets/tables/doc/table.jpg"]
    assert exposed["table_ids"] == ["tbl1"]
    assert exposed["token_count"] == 42


def test_package_batch_embeds_embedding_text_but_stores_display_text(monkeypatch, tmp_path):
    captured = {}

    class FakeEmbedding:
        def embed(self, texts):
            captured["embedding_texts"] = texts
            return [[0.1] * 4 for _ in texts]

    class FakeCollection:
        def upsert(self, **kwargs):
            captured["upsert"] = kwargs

    vector = VectorRetriever(pdf_dir=tmp_path / "pdf", db_dir=tmp_path / "kb")
    vector._collection = FakeCollection()
    vector._embedding_fn = FakeEmbedding()
    vector._add_package_chunk_batch([
        {
            "chunk_id": "doc__c000001",
            "doc_id": "doc",
            "source_pdf": "Module/doc.pdf",
            "module": "Module",
            "chunk_type": "concept_chunk",
            "title": "Title",
            "section_path": ["Title"],
            "page_start": 1,
            "page_end": 1,
            "text": "display text",
            "embedding_text": "Title\ndisplay text",
            "image_links": [],
            "table_ids": [],
            "formula_ids": [],
            "token_count": 3,
        }
    ])
    assert captured["embedding_texts"] == ["Title\ndisplay text"]
    assert captured["upsert"]["documents"] == ["display text"]
    assert captured["upsert"]["ids"] == ["doc__c000001"]
    assert captured["upsert"]["embeddings"] == [[0.1] * 4]


def test_complexity_score_triggers_for_formula_dense_page():
    processor = PDFProcessor()

    class Rect:
        width = 600
        height = 800

    class Page:
        rect = Rect()

    formulas = [
        FormulaCandidate(f"p1-eq{i}", 1, f"a{i}=b{i}", f"a{i}=b{i}")
        for i in range(3)
    ]
    blocks = [TextBlock("a = b", (100, 100, 240, 120))]
    score = processor.analyze_page_complexity(Page(), blocks, formulas, [])
    assert score >= 2


def test_should_use_mineru_when_page_exceeds_threshold(monkeypatch):
    monkeypatch.setattr("comsol_agent_mcp.knowledge.pdf_processor.COMSOL_RAG_MINERU_MODE", "selective")
    monkeypatch.setattr("comsol_agent_mcp.knowledge.pdf_processor.COMSOL_RAG_MINERU_COMPLEXITY_THRESHOLD", 3)
    processor = PDFProcessor()
    assert processor._should_use_mineru([{"page": 1, "complexity_score": 3}])
    assert not processor._should_use_mineru([{"page": 1, "complexity_score": 2}])


def test_hybrid_falls_back_when_mineru_unavailable(monkeypatch, tmp_path):
    pdf_path = tmp_path / "guide.pdf"
    pdf_path.write_bytes(b"%PDF-test")
    processor = PDFProcessor(pdf_dir=tmp_path, db_dir=tmp_path / "kb")

    monkeypatch.setattr(
        processor,
        "extract_pages",
        lambda pdf, render_visual_pages=True: iter([
            {
                "page": 1,
                "text": "This is a fallback page about Terminal boundary conditions. " * 5,
                "formulas": [],
                "visual_regions": [],
                "page_image_paths": [],
                "complexity_score": 5,
            }
        ]),
    )

    class FakeAdapter:
        def parse_pdf(self, pdf):
            return type("Result", (), {"success": False, "error": "not installed"})()

    monkeypatch.setattr("comsol_agent_mcp.knowledge.pdf_processor.MinerUAdapter", lambda: FakeAdapter())
    chunks = processor.process_pdf_hybrid(pdf_path)
    assert chunks
    assert chunks[0].metadata["parse_quality"] == "fallback"
    assert chunks[0].metadata["mineru_used"] is False


def test_mineru_pages_generate_table_formula_and_visual_chunks(tmp_path):
    processor = PDFProcessor(pdf_dir=tmp_path, db_dir=tmp_path / "kb")
    blocks = [
        type("Block", (), {"type": "text", "page": 1, "text": "The capacitance formula is below.", "bbox": None, "html": "", "caption": "", "image_path": ""})(),
        type("Block", (), {"type": "equation", "page": 1, "text": "C = 2*es.intWe/V0^2", "bbox": (1, 2, 3, 4), "html": "", "caption": "", "image_path": "eq.png"})(),
        type("Block", (), {"type": "table", "page": 1, "text": "Name Description", "bbox": None, "html": "<table><tr><td>Name</td></tr></table>", "caption": "Settings", "image_path": ""})(),
        type("Block", (), {"type": "image", "page": 1, "text": "", "bbox": (10, 20, 200, 220), "html": "", "caption": "Figure 1: Field plot.", "image_path": "img.png"})(),
    ]
    pages = processor._pages_from_mineru_blocks(blocks, "Guide.pdf", "cache123")
    chunks = processor._chunks_from_pages(list(pages.values()), "Guide.pdf", "Module")
    chunk_types = {chunk.metadata["chunk_type"] for chunk in chunks}
    assert "formula" in chunk_types
    assert "table" in chunk_types
    assert "visual" in chunk_types
    assert any(chunk.metadata["mineru_used"] for chunk in chunks)


def test_mineru_adapter_reuses_content_list_cache(tmp_path):
    pdf_path = tmp_path / "doc.pdf"
    pdf_path.write_bytes(b"pdf-bytes")
    adapter = MinerUAdapter(command="missing-mineru", cache_dir=tmp_path / "cache")
    key = adapter.cache_key_for_pdf(pdf_path)
    cache_dir = tmp_path / "cache" / key
    cache_dir.mkdir(parents=True)
    (cache_dir / "content_list.json").write_text(
        json.dumps([
            {"type": "text", "text": "Hello", "page_idx": 0},
            {"type": "page_number", "text": "1", "page_idx": 0},
            {"type": "equation", "text": "a=b", "page_idx": 0},
        ]),
        encoding="utf-8",
    )
    result = adapter._read_cached_result(key, cache_dir, reused_cache=True)
    assert result.success
    assert result.reused_cache
    assert [block.type for block in result.blocks] == ["text", "equation"]


def test_vector_search_fetches_configured_pool_and_reranks_to_top5():
    collection = FakeCollection()
    vector = VectorRetriever()
    vector._collection = collection
    results = vector.search("HeatFluxBoundary q0 temperature boundary", n_results=5)
    assert collection.requested_n_results == 40
    assert len(results) == 3
    assert results[0].source.startswith("Heat_Transfer_Module")
    assert results[0].fetch_k == 40
    assert results[0].rerank_method == "heuristic"
    assert results[0].score == results[0].rerank_score
    assert results[0].retrieval_score <= 1.0


def test_heuristic_rerank_prefers_comsol_boundary_terms():
    weak = heuristic_rerank_score(
        query="HeatFluxBoundary q0 temperature boundary",
        text="This page mentions a mesh sequence and a study.",
        source="COMSOL_Multiphysics/COMSOL_ReferenceManual.pdf",
        module="COMSOL_Multiphysics",
        retrieval_score=0.8,
    )
    strong = heuristic_rerank_score(
        query="HeatFluxBoundary q0 temperature boundary",
        text="HeatFluxBoundary sets q0 and TemperatureBoundary sets T0 for heat transfer boundary conditions.",
        source="Heat_Transfer_Module/HeatTransferModuleUsersGuide.pdf",
        module="Heat_Transfer_Module",
        retrieval_score=0.55,
    )
    assert strong > weak


def test_rag_search_default_return_k_and_metadata(monkeypatch):
    class FakeRetriever:
        def search(self, query, n_results, module_filter=None):
            assert n_results == 5
            assert module_filter == "Heat_Transfer_Module"
            return [
                retriever.SearchResult(
                    text=f"result {i} HeatFluxBoundary q0",
                    source="Heat_Transfer_Module/HeatTransferModuleUsersGuide.pdf",
                    module="Heat_Transfer_Module",
                    chapter=None,
                    page=i,
                    score=1.0 - i * 0.01,
                    retrieval_score=0.8,
                    rerank_score=1.0 - i * 0.01,
                )
                for i in range(5)
            ]

    monkeypatch.setattr(retriever, "rag_status", lambda: {"vector_store": {"count": 10}})
    monkeypatch.setattr(retriever, "get_retriever", lambda: FakeRetriever())
    response = retriever.rag_search("HeatFluxBoundary q0", module="Heat_Transfer_Module")
    assert response["success"] is True
    assert response["count"] == 5
    assert response["fetch_k"] == 40
    assert response["rerank_method"] == "heuristic"
    assert response["results"][0]["rerank_score"] == response["results"][0]["score"]
    assert "metadata" in response["results"][0]
    assert "chunk_type" in response["results"][0]


def test_dashscope_embedding_requires_api_key():
    try:
        DashScopeEmbeddingFunction(config=DashScopeEmbeddingConfig(api_key=""))
    except EmbeddingConfigurationError as exc:
        assert "DASHSCOPE_API_KEY" in str(exc)
    else:
        raise AssertionError("Expected missing DashScope key to fail")


def test_dashscope_embedding_sends_model_and_dimension(monkeypatch):
    captured = {}

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, traceback):
            return False

        def read(self):
            return json.dumps(
                {
                    "data": [
                        {"index": 0, "embedding": [0.1] * 1024},
                        {"index": 1, "embedding": [0.2] * 1024},
                    ]
                }
            ).encode("utf-8")

    def fake_urlopen(request, timeout):
        captured["timeout"] = timeout
        captured["payload"] = json.loads(request.data.decode("utf-8"))
        captured["authorization"] = request.headers.get("Authorization")
        return FakeResponse()

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    embedding = DashScopeEmbeddingFunction(
        config=DashScopeEmbeddingConfig(api_key="test-key", batch_size=2, retry_count=0)
    )
    vectors = embedding.embed(["one", "two"])
    assert captured["payload"]["model"] == "text-embedding-v4"
    assert captured["payload"]["dimensions"] == 1024
    assert captured["payload"]["input"] == ["one", "two"]
    assert captured["authorization"] == "Bearer test-key"
    assert len(vectors) == 2
    assert len(vectors[0]) == 1024


def test_missing_api_key_pauses_build_state(tmp_path, monkeypatch):
    monkeypatch.setattr(retriever, "get_embedding_config", lambda validate=False: DashScopeEmbeddingConfig(api_key=""))
    vector = VectorRetriever(pdf_dir=tmp_path / "pdf", db_dir=tmp_path / "kb")
    result = vector.rebuild_from_pdfs()
    assert result["status"] == "paused"
    assert result["success"] is False
    state = vector.read_build_state()
    assert state["status"] == "paused"
    assert state["stage"] == "configuration"
    assert state["failure_type"] == "configuration_error"
    assert "DASHSCOPE_API_KEY" in state["failure_reason"]


def test_manifest_detects_legacy_chroma_without_manifest(tmp_path):
    db_dir = tmp_path / "kb"
    db_dir.mkdir()
    (db_dir / "chroma.sqlite3").write_text("legacy", encoding="utf-8")
    vector = VectorRetriever(pdf_dir=tmp_path / "pdf", db_dir=db_dir)
    compatibility = vector.check_manifest_compatibility()
    assert compatibility["compatible"] is False
    assert compatibility["legacy_db_exists"] is True


def test_dedupe_keeps_highest_duplicate_result():
    items = [
        retriever.SearchResult("same text " * 40, "a.pdf", "mod", None, 1, 0.9, 0.8, 0.9, {"page_start": 1, "page_end": 1}),
        retriever.SearchResult("same text " * 40, "a.pdf", "mod", None, 1, 0.7, 0.7, 0.7, {"page_start": 1, "page_end": 1}),
        retriever.SearchResult("different text " * 40, "b.pdf", "mod", None, 2, 0.6, 0.6, 0.6, {"page_start": 2, "page_end": 2}),
    ]
    results = retriever._dedupe_and_diversify(items, 5)
    assert len(results) == 2
    assert results[0].score == 0.9
