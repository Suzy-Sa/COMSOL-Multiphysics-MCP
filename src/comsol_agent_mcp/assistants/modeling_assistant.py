"""Question-to-workflow/RAG guidance for COMSOL modeling tasks."""

from __future__ import annotations

import re
from collections import Counter
from typing import Any, Optional

from ..knowledge import embedded
from ..knowledge import retriever
from ..workflows.templates import get_template


PHYSICS_KEYWORDS = {
    "electrostatics": [
        "electrostatic",
        "electric potential",
        "voltage",
        "capacitance",
        "capacitor",
        "terminal",
        "ground",
        "electric field",
        "es.",
        "静电",
        "电势",
        "电压",
        "电容",
        "电场",
        "接地",
        "端子",
    ],
    "heat_transfer": [
        "heat",
        "thermal",
        "temperature",
        "heat flux",
        "convection",
        "cooling",
        "ht.",
        "温度",
        "热",
        "传热",
        "热通量",
        "散热",
        "对流",
    ],
    "fluid_flow": [
        "fluid",
        "flow",
        "laminar",
        "inlet",
        "outlet",
        "velocity",
        "pressure",
        "spf.",
        "流体",
        "流动",
        "层流",
        "入口",
        "出口",
        "速度",
        "压力",
    ],
    "solid_mechanics": [
        "solid",
        "stress",
        "strain",
        "deformation",
        "displacement",
        "fixed",
        "boundary load",
        "mises",
        "solid.",
        "固体",
        "应力",
        "应变",
        "变形",
        "位移",
        "固定",
        "载荷",
    ],
}

STAGE_KEYWORDS = {
    "parameters": ["parameter", "param", "sweep", "unit", "参数", "变量", "扫描", "单位"],
    "geometry": ["geometry", "block", "cylinder", "sphere", "import cad", "几何", "圆柱", "长方体", "导入"],
    "materials": ["material", "silicon", "water", "copper", "材料", "硅", "水", "铜"],
    "physics": ["physics", "interface", "add physics", "物理场", "接口"],
    "boundaries": ["boundary", "condition", "selection", "terminal", "ground", "inlet", "outlet", "fixed", "边界", "条件", "选择", "入口", "出口", "接地", "端子"],
    "mesh": ["mesh", "element", "tetrahedral", "网格", "单元"],
    "study": ["study", "stationary", "time dependent", "parametric", "研究", "稳态", "瞬态", "参数化"],
    "solve": ["solve", "solver", "converge", "convergence", "求解", "收敛"],
    "results": ["result", "evaluate", "plot", "export", "expression", "field", "结果", "评估", "绘图", "导出", "表达式"],
    "save_version": ["save", "version", "保存", "版本"],
}

MODULES_BY_PHYSICS = {
    "electrostatics": ["ACDC_Module", "COMSOL_Multiphysics"],
    "heat_transfer": ["Heat_Transfer_Module", "COMSOL_Multiphysics"],
    "fluid_flow": ["CFD_Module", "Microfluidics_Module", "COMSOL_Multiphysics"],
    "solid_mechanics": ["Structural_Mechanics_Module", "MEMS_Module", "COMSOL_Multiphysics"],
    "general": ["COMSOL_Multiphysics"],
}

BOUNDARY_TERMS = [
    "Ground",
    "ElectricPotential",
    "Terminal",
    "SurfaceChargeDensity",
    "ZeroCharge",
    "TemperatureBoundary",
    "HeatFluxBoundary",
    "ConvectiveHeatFlux",
    "ThermalInsulation",
    "InletBoundary",
    "OutletBoundary",
    "Wall",
    "Symmetry",
    "Fixed",
    "Roller",
    "BoundaryLoad",
    "Displacement",
]

API_OR_PROPERTY_TERMS = [
    "model.param().set",
    "model.component()",
    "model.geom()",
    "model.physics()",
    "model.study()",
    "model.result()",
    "q0",
    "T0",
    "U0",
    "p0",
    "V0",
    "h",
    "Text",
]

RESULT_EXPRESSION_TERMS = [
    "es.normE",
    "es.V",
    "es.intWe",
    "T",
    "ht.qx",
    "ht.gradT",
    "spf.U",
    "p",
    "u",
    "v",
    "w",
    "solid.mises",
    "solid.disp",
    "solid.u",
    "solid.v",
    "solid.w",
]


def _normalize(text: str) -> str:
    return (text or "").strip().lower()


def _keyword_hits(text: str, keywords: list[str]) -> list[str]:
    lower = _normalize(text)
    return [keyword for keyword in keywords if keyword.lower() in lower]


def _score_physics(question: str) -> tuple[str, list[dict], list[str], float]:
    scores = []
    for physics_type, keywords in PHYSICS_KEYWORDS.items():
        hits = _keyword_hits(question, keywords)
        scores.append({"physics_type": physics_type, "score": len(hits), "matched_keywords": hits})
    scores.sort(key=lambda item: item["score"], reverse=True)
    best = scores[0] if scores and scores[0]["score"] > 0 else {"physics_type": "general", "score": 0, "matched_keywords": []}
    total = sum(item["score"] for item in scores) or 1
    confidence = round(best["score"] / total, 3) if best["score"] else 0.2
    candidates = [item for item in scores if item["score"] > 0]
    return best["physics_type"], candidates, best["matched_keywords"], confidence


def _score_stage(question: str) -> tuple[str, list[str]]:
    stage_scores = []
    for stage, keywords in STAGE_KEYWORDS.items():
        hits = _keyword_hits(question, keywords)
        stage_scores.append((stage, hits))
    stage_scores.sort(key=lambda item: len(item[1]), reverse=True)
    if stage_scores and stage_scores[0][1]:
        return stage_scores[0][0], stage_scores[0][1]
    return "requirements", []


def _build_queries(question: str, physics_type: str, workflow_stage: str) -> list[str]:
    template = get_template(physics_type) or get_template("general") or {}
    queries = [question.strip()]
    queries.extend(template.get("rag_queries", []))
    if workflow_stage != "requirements":
        queries.append(f"{physics_type} {workflow_stage} COMSOL")
    seen = set()
    unique = []
    for query in queries:
        clean = query.strip()
        if clean and clean.lower() not in seen:
            unique.append(clean)
            seen.add(clean.lower())
    return unique[:5]


def analyze_question(question: str) -> dict:
    """Classify a natural language COMSOL modeling question."""
    if not question or not question.strip():
        return {"success": False, "error": "question is empty"}
    physics_type, candidates, physics_hits, confidence = _score_physics(question)
    workflow_stage, stage_hits = _score_stage(question)
    template_name = physics_type if get_template(physics_type) else "general"
    modules = MODULES_BY_PHYSICS.get(template_name, MODULES_BY_PHYSICS["general"])
    matched = {"physics": physics_hits, "workflow_stage": stage_hits}
    return {
        "success": True,
        "question": question,
        "physics_type": physics_type,
        "workflow_stage": workflow_stage,
        "template_name": template_name,
        "pdf_modules": modules,
        "rag_queries": _build_queries(question, template_name, workflow_stage),
        "confidence": confidence,
        "matched_keywords": matched,
        "multiphysics_candidates": candidates,
    }


def _dedupe(items: list[str]) -> list[str]:
    seen = set()
    output = []
    for item in items:
        if item not in seen:
            output.append(item)
            seen.add(item)
    return output


def _extract_terms(texts: list[str]) -> dict:
    joined = "\n".join(texts)
    boundaries = [term for term in BOUNDARY_TERMS if re.search(rf"\b{re.escape(term)}\b", joined, re.IGNORECASE)]
    api_terms = [term for term in API_OR_PROPERTY_TERMS if re.search(rf"(?<![A-Za-z0-9_.]){re.escape(term)}(?![A-Za-z0-9_.])", joined, re.IGNORECASE)]
    expressions = [term for term in RESULT_EXPRESSION_TERMS if re.search(rf"(?<![A-Za-z0-9_.]){re.escape(term)}(?![A-Za-z0-9_.])", joined)]
    return {
        "extracted_boundary_conditions": _dedupe(boundaries),
        "extracted_api_or_properties": _dedupe(api_terms),
        "extracted_result_expressions": _dedupe(expressions),
    }


def _search_modules(query: str, modules: list[str], n_results: int) -> list[dict]:
    results = []
    per_module = max(1, n_results)
    for module in modules:
        response = retriever.rag_search(query=query, n_results=per_module, module=module)
        if response.get("success"):
            results.extend(response.get("results", []))
    if not results:
        response = retriever.rag_search(query=query, n_results=n_results, module=None)
        if response.get("success"):
            results.extend(response.get("results", []))
    keyed = {}
    for result in results:
        key = (result.get("source"), result.get("page"), result.get("text", "")[:80])
        if key not in keyed or result.get("score", 0) > keyed[key].get("score", 0):
            keyed[key] = result
    return sorted(keyed.values(), key=lambda item: item.get("score", 0), reverse=True)[:n_results]


def rag_context(question: str, n_results: int = 5) -> dict:
    """Run automatic module selection, RAG search, and structured extraction."""
    analysis = analyze_question(question)
    if not analysis.get("success"):
        return analysis
    status = retriever.rag_status()
    rag_ready = status.get("vector_store", {}).get("count", 0) > 0
    if not rag_ready:
        fallback = embedded.physics_get_guide(analysis["physics_type"])
        if not fallback.get("success"):
            fallback = embedded.docs_get("workflow")
        texts = [question, str(fallback)]
        extracted = _extract_terms(texts)
        return {
            "success": True,
            "analysis": analysis,
            "rag_ready": False,
            "rag_status": status,
            "search_results": [],
            **extracted,
            "source_pages": [],
            "fallback_guide": fallback,
            "build_hint": "Run scripts/build_knowledge_base.py --rebuild for the first DashScope build. If a build pauses, fix the issue and rerun without --rebuild to resume.",
        }
    results: list[dict] = []
    for query in analysis["rag_queries"][:3]:
        results.extend(_search_modules(query, analysis["pdf_modules"], n_results))
    keyed = {}
    for result in results:
        key = (result.get("source"), result.get("page"), result.get("text", "")[:80])
        if key not in keyed or result.get("score", 0) > keyed[key].get("score", 0):
            keyed[key] = result
    search_results = sorted(keyed.values(), key=lambda item: item.get("score", 0), reverse=True)[:n_results]
    template = get_template(analysis["template_name"]) or {}
    texts = [
        question,
        " ".join(template.get("boundary_conditions", [])),
        " ".join(template.get("result_expressions", [])),
    ] + [result.get("text", "") for result in search_results]
    extracted = _extract_terms(texts)
    source_pages = [
        {"source": result.get("source"), "module": result.get("module"), "page": result.get("page"), "score": result.get("score")}
        for result in search_results
    ]
    return {
        "success": True,
        "analysis": analysis,
        "rag_ready": True,
        "search_results": search_results,
        **extracted,
        "source_pages": source_pages,
    }


def recommend_tools(question: str) -> dict:
    """Recommend MCP tools and argument drafts for the next modeling action."""
    context = rag_context(question)
    if not context.get("success"):
        return context
    analysis = context["analysis"]
    stage = analysis["workflow_stage"]
    physics_type = analysis["physics_type"]
    tools = _tools_for_stage(stage)
    drafts = _argument_drafts(stage, physics_type, context)
    return {
        "success": True,
        "analysis": analysis,
        "recommended_tools": tools,
        "tool_argument_drafts": drafts,
        "rag_context": context,
        "needs_user_confirmation": True,
        "safety_note": "Recommendations do not modify a COMSOL model. Confirm tool arguments before executing mph or GUI actions.",
    }


def _tools_for_stage(stage: str) -> list[str]:
    by_stage = {
        "requirements": ["workflow_start", "modeling_assist"],
        "parameters": ["param_set", "param_list", "rag_search"],
        "geometry": ["model_create_component", "geometry_create", "geometry_add_block", "geometry_build", "rag_search", "gui_capture_graphics_panel"],
        "materials": ["material_create_common", "material_set_property", "material_assign_domains", "rag_search"],
        "physics": ["physics_get_guide", "physics_add", "physics_get_available_interfaces", "model_inspect", "rag_search"],
        "boundaries": ["boundary_get_presets", "boundary_add_condition", "boundary_add_preset", "boundary_validate_conditions", "gui_capture_graphics_panel", "physics_get_guide", "rag_search"],
        "mesh": ["mesh_create", "mesh_add_size", "mesh_build", "mesh_validate", "rag_search"],
        "study": ["study_create_stationary", "study_create_time_dependent", "study_validate", "rag_search"],
        "solve": ["study_solve", "model_validate_all", "workflow_validate_current_step"],
        "results": ["results_evaluate", "results_global_evaluate", "results_plots_list", "rag_search"],
        "save_version": ["model_save_version"],
    }
    return by_stage.get(stage, ["workflow_next_step", "rag_search"])


def _argument_drafts(stage: str, physics_type: str, context: dict) -> dict:
    analysis = context["analysis"]
    template = get_template(analysis["template_name"]) or {}
    drafts: dict[str, Any] = {}
    if stage == "requirements":
        drafts["workflow_start"] = {"template_name": analysis["template_name"], "goal": analysis["question"]}
    if stage == "parameters":
        drafts["param_set"] = {"name": template.get("recommended_parameters", ["param"])[0], "value": "1", "description": "Draft value; confirm units."}
    if stage == "geometry":
        drafts["model_create_component"] = {"component_name": "comp1"}
        drafts["geometry_create"] = {"geometry_name": "geom1", "space_dimension": 3, "component_name": "comp1"}
        drafts["geometry_add_block"] = {"position": ["0", "0", "0"], "size": ["1", "1", "1"], "geometry_name": "geom1", "component_name": "comp1"}
    if stage == "materials":
        drafts["material_create_common"] = {"material_key": "air", "component_name": "comp1", "domains": [1]}
    if stage in {"physics", "boundaries"}:
        drafts["physics_get_guide"] = {"physics_type": physics_type}
        drafts["rag_search"] = {"query": analysis["rag_queries"][0], "module": analysis["pdf_modules"][0], "n_results": 5}
        physics_drafts = {
            "electrostatics": {"physics_type": "Electrostatics", "tag": "es", "component_name": "comp1"},
            "heat_transfer": {"physics_type": "HeatTransfer", "tag": "ht", "component_name": "comp1"},
            "fluid_flow": {"physics_type": "LaminarFlow", "tag": "spf", "component_name": "comp1"},
            "solid_mechanics": {"physics_type": "SolidMechanics", "tag": "solid", "component_name": "comp1"},
        }
        if physics_type in physics_drafts:
            drafts["physics_add"] = physics_drafts[physics_type]
    if stage == "boundaries":
        preset_drafts = {
            "electrostatics": {"preset_name": "electrostatics_ground", "boundaries": [1]},
            "heat_transfer": {"preset_name": "heat_temperature", "boundaries": [1]},
            "fluid_flow": {"preset_name": "flow_inlet", "boundaries": [1]},
            "solid_mechanics": {"preset_name": "solid_fixed", "boundaries": [1]},
        }
        drafts["boundary_add_preset"] = preset_drafts.get(physics_type, {"preset_name": "electrostatics_ground", "boundaries": [1]})
    if stage == "mesh":
        drafts["mesh_create"] = {"mesh_name": "mesh1", "component_name": "comp1"}
        drafts["mesh_add_size"] = {"mesh_name": "mesh1", "component_name": "comp1", "size": "normal"}
        drafts["mesh_build"] = {"mesh_name": "mesh1", "component_name": "comp1"}
    if stage == "study":
        drafts["study_create_stationary"] = {"study_name": "std1", "physics_tags": []}
    if stage == "solve":
        drafts["study_solve"] = {"study_name": "std1"}
        drafts["model_validate_all"] = {"physics_type": physics_type, "include_results": False}
    if stage == "results":
        expressions = context.get("extracted_result_expressions") or template.get("result_expressions", [])
        drafts["results_evaluate"] = {"expression": expressions[0] if expressions else "T"}
    if stage == "save_version":
        drafts["model_save_version"] = {"description": analysis["question"]}
    drafts.setdefault("rag_search", {"query": analysis["rag_queries"][0], "module": analysis["pdf_modules"][0], "n_results": 5})
    return drafts


def assist(question: str, start_workflow: bool = False) -> dict:
    """Full question-to-guidance pipeline."""
    recommendation = recommend_tools(question)
    if not recommendation.get("success"):
        return recommendation
    analysis = recommendation["analysis"]
    workflow = {
        "template_name": analysis["template_name"],
        "goal": question,
        "start_requested": start_workflow,
        "started": False,
    }
    if start_workflow:
        from ..workflows import manager as workflow_manager

        workflow["start_result"] = workflow_manager.workflow_start(analysis["template_name"], question)
        workflow["started"] = bool(workflow["start_result"].get("success"))
    return {
        "success": True,
        "analysis": analysis,
        "workflow": workflow,
        "rag_context": recommendation["rag_context"],
        "recommended_next_step": analysis["workflow_stage"],
        "recommended_tools": recommendation["recommended_tools"],
        "tool_argument_drafts": recommendation["tool_argument_drafts"],
        "needs_user_confirmation": True,
        "safety_note": recommendation["safety_note"],
    }
