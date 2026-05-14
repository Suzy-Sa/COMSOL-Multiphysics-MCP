#!/usr/bin/env python
"""Generate and evaluate a local COMSOL PDF RAG recall dataset."""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from statistics import mean
from typing import Iterable

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from comsol_agent_mcp.config import KNOWLEDGE_DB_DIR
from comsol_agent_mcp.knowledge.retriever import rag_search


DEFAULT_DATASET_PATH = KNOWLEDGE_DB_DIR / "eval" / "rag_eval.json"
DEFAULT_REPORT_PATH = KNOWLEDGE_DB_DIR / "eval" / "rag_eval_report.json"

MODULE_QUERIES = {
    "ACDC_Module": [
        ("electrostatic terminal capacitance boundary condition", ["terminal", "capacitance", "ground", "electric potential"]),
        ("magnetic fields coil current boundary condition", ["coil", "magnetic", "current"]),
        ("electric insulation zero charge electrostatics", ["electric insulation", "zero charge", "electrostatics"]),
    ],
    "Heat_Transfer_Module": [
        ("HeatFluxBoundary q0 temperature boundary", ["heat flux", "q0", "temperature"]),
        ("thermal insulation convective heat flux boundary", ["thermal insulation", "convective", "heat flux"]),
        ("heat transfer temperature boundary condition", ["temperature", "boundary", "heat transfer"]),
    ],
    "CFD_Module": [
        ("laminar flow inlet outlet boundary condition", ["laminar", "inlet", "outlet"]),
        ("no slip wall boundary fluid flow", ["no slip", "wall", "fluid"]),
        ("pressure outlet velocity inlet CFD", ["pressure", "outlet", "velocity", "inlet"]),
    ],
    "Structural_Mechanics_Module": [
        ("solid mechanics fixed constraint boundary load", ["fixed constraint", "boundary load", "solid mechanics"]),
        ("prescribed displacement structural mechanics boundary", ["prescribed displacement", "solid mechanics"]),
        ("von Mises stress solid mechanics result", ["von mises", "stress", "solid"]),
    ],
    "COMSOL_Multiphysics": [
        ("model.param().set COMSOL Java API parameter", ["model.param().set", "parameter"]),
        ("parametric sweep study COMSOL", ["parametric sweep", "study"]),
        ("mesh size setting tutorial COMSOL", ["mesh size", "element size", "mesh"]),
        ("selection explicit box cylinder COMSOL entities", ["selection", "explicit", "box"]),
    ],
    "RF_Module": [
        ("RF port boundary condition scattering parameter", ["port", "scattering", "s-parameter"]),
        ("electromagnetic waves frequency domain boundary", ["electromagnetic waves", "frequency domain"]),
    ],
    "Wave_Optics_Module": [
        ("wave optics port boundary condition", ["port", "wave optics"]),
        ("beam envelope wave optics boundary", ["beam envelope", "wave optics"]),
    ],
    "Battery_Design_Module": [
        ("battery electrode electrolyte boundary condition", ["electrode", "electrolyte", "battery"]),
        ("lithium ion battery current density", ["lithium", "current density"]),
    ],
    "Electrochemistry_Module": [
        ("electrochemistry electrode surface reaction boundary", ["electrode surface", "electrode reaction"]),
        ("tertiary current distribution electrolyte potential", ["current distribution", "electrolyte potential"]),
    ],
    "Microfluidics_Module": [
        ("microfluidics laminar flow inlet pressure", ["microfluidics", "laminar", "pressure"]),
        ("creeping flow wall boundary microfluidics", ["creeping flow", "wall"]),
    ],
    "MEMS_Module": [
        ("MEMS electrostatics solid mechanics coupling", ["mems", "electrostatics", "solid mechanics"]),
        ("piezoelectric devices MEMS boundary condition", ["piezoelectric", "mems"]),
    ],
    "Acoustics_Module": [
        ("acoustics pressure boundary radiation condition", ["pressure", "radiation", "acoustics"]),
        ("sound hard boundary acoustics", ["sound hard", "acoustics"]),
    ],
}


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate and evaluate COMSOL RAG recall cases.")
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET_PATH)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT_PATH)
    parser.add_argument("--max-cases", type=int, default=60)
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--generate-only", action="store_true")
    parser.add_argument("--evaluate-only", action="store_true")
    args = parser.parse_args()

    if not args.evaluate_only:
        cases = generate_dataset(max_cases=args.max_cases)
        args.dataset.parent.mkdir(parents=True, exist_ok=True)
        args.dataset.write_text(json.dumps({"cases": cases}, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"Generated {len(cases)} cases: {args.dataset}")
    else:
        cases = json.loads(args.dataset.read_text(encoding="utf-8")).get("cases", [])
        print(f"Loaded {len(cases)} cases: {args.dataset}")

    if args.generate_only:
        return 0

    report = evaluate_cases(cases, top_k=args.top_k)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print_summary(report)
    print(f"Report written: {args.report}")
    return 0 if report["summary"]["recall_at_k"] >= 0.75 else 1


def generate_dataset(max_cases: int) -> list[dict]:
    chunks = _load_index_chunks()
    by_module: dict[str, list[dict]] = defaultdict(list)
    for chunk in chunks:
        by_module[chunk.get("module", "")].append(chunk)

    cases: list[dict] = []
    for module, query_specs in MODULE_QUERIES.items():
        candidates = by_module.get(module, [])
        for query, keywords in query_specs:
            match = _best_chunk_for_keywords(candidates, keywords)
            if not match:
                continue
            cases.append(_case_from_chunk(query, keywords, match, candidates))
            if len(cases) >= max_cases:
                return cases

    if len(cases) < max_cases:
        seen_queries = {case["query"] for case in cases}
        module_names = sorted(name for name in by_module if name)
        cursors = {module: 0 for module in module_names}
        made_progress = True
        while len(cases) < max_cases and made_progress:
            made_progress = False
            for module in module_names:
                module_chunks = by_module[module]
                cursor = cursors[module]
                while cursor < len(module_chunks):
                    chunk = module_chunks[cursor]
                    cursor += 1
                    query = _query_from_chunk(chunk)
                    if not query or query in seen_queries:
                        continue
                    cases.append(_case_from_chunk(query, [], chunk, module_chunks))
                    seen_queries.add(query)
                    made_progress = True
                    break
                cursors[module] = cursor
                if len(cases) >= max_cases:
                    break
    return cases


def evaluate_cases(cases: list[dict], top_k: int) -> dict:
    evaluated = []
    hits = 0
    reciprocal_ranks: list[float] = []
    precision_values: list[float] = []
    for case in cases:
        response = rag_search(case["query"], n_results=top_k, module=case.get("module"))
        results = response.get("results", []) if response.get("success") else []
        first_rank = None
        relevant_count = 0
        compact_results = []
        for index, result in enumerate(results, start=1):
            relevant = _result_matches_case(result, case)
            if relevant:
                relevant_count += 1
                first_rank = first_rank or index
            compact_results.append(
                {
                    "rank": index,
                    "source": result.get("source"),
                    "page_start": result.get("page_start"),
                    "page_end": result.get("page_end"),
                    "chunk_type": result.get("chunk_type"),
                    "score": result.get("score"),
                    "relevant": relevant,
                }
            )
        hit = first_rank is not None
        hits += 1 if hit else 0
        reciprocal_ranks.append(1 / first_rank if first_rank else 0.0)
        precision_values.append(relevant_count / max(len(results), 1))
        evaluated.append(
            {
                **case,
                "hit": hit,
                "first_relevant_rank": first_rank,
                "relevant_in_top_k": relevant_count,
                "results": compact_results,
                "error": response.get("error"),
            }
        )
    summary = {
        "case_count": len(cases),
        "top_k": top_k,
        "recall_at_k": round(hits / max(len(cases), 1), 4),
        "mrr": round(mean(reciprocal_ranks) if reciprocal_ranks else 0.0, 4),
        "precision_at_k": round(mean(precision_values) if precision_values else 0.0, 4),
        "hits": hits,
        "misses": len(cases) - hits,
    }
    return {"summary": summary, "cases": evaluated}


def print_summary(report: dict) -> None:
    summary = report["summary"]
    print("RAG Recall Evaluation")
    print("=" * 32)
    for key, value in summary.items():
        print(f"{key}: {value}")
    misses = [case for case in report["cases"] if not case["hit"]]
    if misses:
        print("\nMisses:")
        for case in misses[:10]:
            print(f"- {case['query']} [{case['module']}] expected {case['expected_source']} p{case['expected_page_start']}-{case['expected_page_end']}")


def _load_index_chunks() -> list[dict]:
    import chromadb

    client = chromadb.PersistentClient(path=str(KNOWLEDGE_DB_DIR))
    collection = client.get_collection("comsol_docs")
    output: list[dict] = []
    limit = 5000
    offset = 0
    while True:
        batch = collection.get(limit=limit, offset=offset, include=["documents", "metadatas"])
        ids = batch.get("ids", [])
        if not ids:
            break
        documents = batch.get("documents", [])
        metadatas = batch.get("metadatas", [])
        for index, chunk_id in enumerate(ids):
            meta = metadatas[index] or {}
            text = documents[index] or ""
            if _is_useful_chunk(text, meta):
                output.append({"id": chunk_id, "text": text, **meta})
        offset += len(ids)
    return output


def _is_useful_chunk(text: str, meta: dict) -> bool:
    if len(text) < 300:
        return False
    lower = text.lower()
    if any(term in lower for term in ["contact comsol", "contents |", "index |", "references |"]):
        return False
    return bool(meta.get("source") and meta.get("page_start"))


def _best_chunk_for_keywords(chunks: Iterable[dict], keywords: list[str]) -> dict | None:
    best = None
    best_score = 0
    for chunk in chunks:
        text = chunk.get("text", "").lower()
        score = sum(2 if keyword.lower() in text else 0 for keyword in keywords)
        score += 1 if chunk.get("chunk_type") == "page" else 0
        score += min(len(text) // 600, 2)
        if score > best_score:
            best = chunk
            best_score = score
    return best if best_score >= max(2, len(keywords)) else None


def _case_from_chunk(query: str, keywords: list[str], chunk: dict, module_chunks: Iterable[dict]) -> dict:
    page_start = int(chunk.get("page_start") or chunk.get("page") or 0)
    page_end = int(chunk.get("page_end") or page_start)
    relevant_locations = _relevant_locations(query, keywords, module_chunks)
    if not relevant_locations:
        relevant_locations = [{"source": chunk.get("source"), "page_start": page_start, "page_end": page_end}]
    return {
        "query": query,
        "module": chunk.get("module"),
        "expected_source": chunk.get("source"),
        "expected_page_start": page_start,
        "expected_page_end": page_end,
        "expected_chunk_id": chunk.get("id"),
        "expected_chunk_type": chunk.get("chunk_type", "page"),
        "relevant_locations": relevant_locations,
        "keywords": keywords,
        "evidence_excerpt": _compact_text(chunk.get("text", ""))[:500],
    }


def _relevant_locations(query: str, keywords: list[str], chunks: Iterable[dict]) -> list[dict]:
    query_terms = [term for term in re.findall(r"[A-Za-z][A-Za-z0-9_.()]*", query.lower()) if len(term) >= 4]
    keyword_terms = [keyword.lower() for keyword in keywords]
    grouped: dict[tuple[str, int, int], int] = {}
    for chunk in chunks:
        text = chunk.get("text", "").lower()
        keyword_hits = sum(1 for keyword in keyword_terms if keyword in text)
        query_hits = sum(1 for term in set(query_terms) if term in text)
        if keyword_terms:
            if keyword_hits < max(1, min(2, len(keyword_terms))):
                continue
            score = keyword_hits * 3 + query_hits
        else:
            if query_hits < max(2, min(4, len(set(query_terms)))):
                continue
            score = query_hits
        page_start = int(chunk.get("page_start") or chunk.get("page") or 0)
        page_end = int(chunk.get("page_end") or page_start)
        key = (chunk.get("source"), page_start, page_end)
        grouped[key] = max(grouped.get(key, 0), score)
    ranked = sorted(grouped.items(), key=lambda item: item[1], reverse=True)[:80]
    return [
        {"source": source, "page_start": page_start, "page_end": page_end, "score": score}
        for (source, page_start, page_end), score in ranked
    ]


def _query_from_chunk(chunk: dict) -> str:
    section = (chunk.get("section_title") or chunk.get("chapter") or "").strip()
    terms = _extract_high_value_terms(chunk.get("text", ""))
    if section and terms:
        return f"{section} {' '.join(terms[:3])}"
    if len(terms) >= 3:
        return " ".join(terms[:5])
    return ""


def _extract_high_value_terms(text: str) -> list[str]:
    candidates = re.findall(r"\b[A-Z][A-Za-z0-9]{3,}(?:\s+[A-Z][A-Za-z0-9]{3,}){0,3}\b|model\.[A-Za-z0-9_.()]+|\b[a-z]{4,}\.[A-Za-z0-9_.]+\b", text)
    seen = set()
    output = []
    for item in candidates:
        normalized = item.strip()
        key = normalized.lower()
        if key not in seen and len(normalized) <= 80:
            output.append(normalized)
            seen.add(key)
    return output


def _result_matches_case(result: dict, case: dict) -> bool:
    result_start = int(result.get("page_start") or result.get("page") or 0)
    result_end = int(result.get("page_end") or result_start)
    relevant_locations = case.get("relevant_locations") or [
        {
            "source": case["expected_source"],
            "page_start": case["expected_page_start"],
            "page_end": case["expected_page_end"],
        }
    ]
    for location in relevant_locations:
        if result.get("source") != location["source"]:
            continue
        expected_start = int(location["page_start"])
        expected_end = int(location["page_end"])
        if result_start <= expected_end and result_end >= expected_start:
            return True
    return False


def _compact_text(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


if __name__ == "__main__":
    raise SystemExit(main())
