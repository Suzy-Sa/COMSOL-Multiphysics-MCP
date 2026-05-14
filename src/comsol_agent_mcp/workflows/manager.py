"""Workflow state and validation helpers."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from ..backends import mph_backend
from .templates import BASE_STEPS, get_template, list_templates


STEP_TOOLS = {
    "requirements": ["workflow_next_step", "rag_search"],
    "parameters": ["param_set", "param_list"],
    "component": ["model_create_component", "component_list", "model_inspect"],
    "geometry": ["geometry_create", "geometry_add_block", "geometry_add_cylinder", "geometry_import", "geometry_list_features", "rag_search"],
    "geometry_build": ["geometry_build", "geometry_get_entity_counts", "gui_capture_graphics_panel"],
    "materials": ["material_create_common", "material_create_blank", "material_set_property", "material_assign_domains", "rag_search"],
    "physics": ["physics_get_available_interfaces", "physics_add", "physics_get_guide", "rag_search"],
    "boundaries": ["boundary_get_presets", "boundary_add_condition", "boundary_add_preset", "boundary_validate_conditions", "gui_capture_graphics_panel", "rag_search"],
    "mesh": ["mesh_create", "mesh_add_size", "mesh_add_free_tetrahedral", "mesh_build", "mesh_validate", "rag_search"],
    "study": ["study_create_stationary", "study_create_time_dependent", "study_validate", "rag_search"],
    "solve": ["study_solve", "model_validate_all", "model_inspect"],
    "results": ["results_evaluate", "results_global_evaluate", "results_plots_list"],
    "save_version": ["model_save_version"],
}

STEP_CHECKS = {
    "requirements": "Goal is recorded.",
    "parameters": "Model has at least one global parameter.",
    "component": "Model has at least one component.",
    "geometry": "Model has at least one geometry sequence.",
    "geometry_build": "Geometry exists; inspect COMSOL problems for build failures.",
    "materials": "Model has at least one material.",
    "physics": "Model has at least one physics interface.",
    "boundaries": "Boundary selections should be confirmed by GUI screenshot or known entity numbers.",
    "mesh": "Model has at least one mesh sequence.",
    "study": "Model has at least one study.",
    "solve": "Model has at least one solution and no reported solve problems.",
    "results": "Evaluate key expressions and export plots.",
    "save_version": "Save a timestamped version.",
}


@dataclass
class WorkflowState:
    template_name: str
    goal: str
    step_index: int = 0
    notes: list[str] = field(default_factory=list)

    @property
    def template(self) -> dict:
        return get_template(self.template_name) or get_template("general")

    @property
    def steps(self) -> list[str]:
        return list(self.template.get("steps", BASE_STEPS))

    @property
    def current_step(self) -> str:
        return self.steps[min(self.step_index, len(self.steps) - 1)]


_current_workflow: Optional[WorkflowState] = None


def workflow_list_templates() -> dict:
    return {"success": True, "templates": list_templates(), "count": len(list_templates())}


def workflow_start(template_name: str, goal: str) -> dict:
    global _current_workflow
    template = get_template(template_name)
    if template is None:
        return {"success": False, "error": f"Unknown template: {template_name}", "available": [t["name"] for t in list_templates()]}
    _current_workflow = WorkflowState(template_name=template["name"], goal=goal)
    return {"success": True, "workflow": _workflow_summary(_current_workflow)}


def _workflow_summary(workflow: WorkflowState) -> dict:
    template = workflow.template
    return {
        "template": workflow.template_name,
        "title": template["title"],
        "goal": workflow.goal,
        "current_step": workflow.current_step,
        "step_index": workflow.step_index,
        "steps": workflow.steps,
        "recommended_parameters": template["recommended_parameters"],
        "physics": template["physics"],
        "boundary_conditions": template["boundary_conditions"],
        "result_expressions": template["result_expressions"],
        "rag_queries": template["rag_queries"],
    }


def workflow_next_step(question: Optional[str] = None) -> dict:
    if _current_workflow is None:
        return {"success": False, "error": "No active workflow. Start with workflow_start."}
    step = _current_workflow.current_step
    template = _current_workflow.template
    result = {
        "success": True,
        "workflow": _workflow_summary(_current_workflow),
        "step": step,
        "recommended_tools": STEP_TOOLS.get(step, []),
        "validation_hint": STEP_CHECKS.get(step, "Inspect current model state."),
        "rag_queries": template.get("rag_queries", []),
    }
    if question:
        from ..assistants import modeling_assistant

        guidance = modeling_assistant.recommend_tools(question)
        result["question_guidance"] = guidance
        if guidance.get("success"):
            result["recommended_tools"] = _merge_unique(result["recommended_tools"], guidance.get("recommended_tools", []))
            analysis = guidance.get("analysis", {})
            result["rag_queries"] = _merge_unique(result["rag_queries"], analysis.get("rag_queries", []))
            result["tool_argument_drafts"] = guidance.get("tool_argument_drafts", {})
    return result


def _merge_unique(first: list[str], second: list[str]) -> list[str]:
    seen = set()
    merged = []
    for item in [*first, *second]:
        if item not in seen:
            merged.append(item)
            seen.add(item)
    return merged


def _has_items(model: dict, key: str) -> bool:
    value = model.get(key)
    if isinstance(value, dict):
        return bool(value)
    if isinstance(value, list):
        return bool(value)
    return bool(value)


def workflow_validate_current_step() -> dict:
    if _current_workflow is None:
        return {"success": False, "error": "No active workflow. Start with workflow_start."}
    step = _current_workflow.current_step
    inspection = mph_backend.model_inspect()
    if not inspection.get("success"):
        return {"success": True, "step": step, "valid": False, "reason": inspection.get("error"), "inspection": inspection}
    model = inspection.get("model", {})
    checks = {
        "requirements": bool(_current_workflow.goal),
        "parameters": _has_items(model, "parameters"),
        "component": _has_items(model, "components"),
        "geometry": _has_items(model, "geometries"),
        "geometry_build": _has_items(model, "geometries") and not _has_items(model, "problems"),
        "materials": _has_items(model, "materials"),
        "physics": _has_items(model, "physics"),
        "boundaries": _has_items(model, "physics"),
        "mesh": _has_items(model, "meshes"),
        "study": _has_items(model, "studies"),
        "solve": _has_items(model, "solutions"),
        "results": _has_items(model, "datasets") or _has_items(model, "solutions"),
        "save_version": bool(model.get("file")),
    }
    valid = bool(checks.get(step, False))
    if valid and _current_workflow.step_index < len(_current_workflow.steps) - 1:
        _current_workflow.step_index += 1
    return {
        "success": True,
        "step": step,
        "valid": valid,
        "advanced_to": _current_workflow.current_step if valid else step,
        "validation_hint": STEP_CHECKS.get(step),
        "model_summary": {
            key: model.get(key)
            for key in ["name", "parameters", "components", "geometries", "materials", "physics", "meshes", "studies", "solutions", "datasets", "problems"]
        },
    }


def workflow_diagnose_model() -> dict:
    inspection = mph_backend.model_inspect()
    if not inspection.get("success"):
        return {"success": False, "error": inspection.get("error"), "mph_status": mph_backend.mph_status()}
    model = inspection["model"]
    missing = []
    for step, key in [
        ("parameters", "parameters"),
        ("component", "components"),
        ("geometry", "geometries"),
        ("materials", "materials"),
        ("physics", "physics"),
        ("mesh", "meshes"),
        ("study", "studies"),
        ("solve", "solutions"),
    ]:
        if not _has_items(model, key):
            missing.append(step)
    problems = model.get("problems") or []
    return {
        "success": True,
        "model": model.get("name"),
        "missing_workflow_steps": missing,
        "problems": problems,
        "recommended_next": missing[0] if missing else "results/save_version",
        "rag_queries": ["COMSOL model setup " + (missing[0] if missing else "results evaluation")],
        "modeling_assist_query": f"How should I handle the COMSOL {missing[0] if missing else 'results'} step for this model?",
    }
