#!/usr/bin/env python
"""Build or inspect the COMSOL PDF RAG knowledge base."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from comsol_agent_mcp.knowledge.retriever import rag_build, rag_list_modules, rag_search, rag_status
from comsol_agent_mcp.config import KNOWLEDGE_DB_DIR


def main() -> int:
    parser = argparse.ArgumentParser(description="Build COMSOL Multiphysics MCP PDF knowledge base")
    parser.add_argument("--status", action="store_true", help="Show status only")
    parser.add_argument("--rebuild", action="store_true", help="Clear and rebuild database")
    parser.add_argument("--limit", type=int, default=None, help="Limit number of PDFs for smoke tests")
    parser.add_argument(
        "--from-package",
        type=Path,
        default=None,
        help="Build from a pre-cleaned rag_embedding_package directory containing chunks.jsonl",
    )
    args = parser.parse_args()

    status = rag_status()
    print("COMSOL Multiphysics MCP Knowledge Base")
    print("=" * 44)
    print(f"PDF directory: {status.get('pdf_dir')}")
    print(f"Database directory: {status.get('db_dir')}")
    print(f"PDF files: {status.get('pdf_count')}")
    print(f"PDF modules: {status.get('pdf_modules_available')}")
    print(f"Dependencies: {status.get('dependencies')}")
    print(f"Embedding: {status.get('embedding')}")
    print(f"Compatibility: {status.get('compatibility')}")
    print(f"Build state: {status.get('build_state')}")
    print(f"Vector store: {status.get('vector_store')}")

    if args.status:
        modules = rag_list_modules()
        print("\nModules preview:")
        for module in modules.get("modules", [])[:20]:
            print(f"- {module['name']} ({module['file_count']} files)")
        return 0

    result = rag_build(
        rebuild=args.rebuild,
        limit=args.limit,
        from_package=str(args.from_package) if args.from_package else None,
    )
    print("\nBuild result:")
    print(result)
    if result.get("status") == "paused":
        print("\nBuild paused:")
        print(f"- Error: {result.get('error')}")
        print(f"- State file: {KNOWLEDGE_DB_DIR / 'build_state.json'}")
        print(f"- Resume: {result.get('resume_hint')}")

    if result.get("success"):
        smoke = rag_search("electrostatic boundary condition", n_results=2, module="ACDC_Module")
        print("\nSmoke search:")
        print({"success": smoke.get("success"), "count": smoke.get("count"), "error": smoke.get("error")})
    return 0 if result.get("success") else 1


if __name__ == "__main__":
    raise SystemExit(main())
