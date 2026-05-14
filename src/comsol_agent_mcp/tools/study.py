"""Study and solve tools for COMSOL models."""

from __future__ import annotations

from typing import Optional, Sequence

from .common import current_model, ensure_study, list_tags, safe_call, set_properties, to_jsonable, unique_tag


def study_list(model_name: Optional[str] = None) -> dict:
    """List studies and study steps."""
    model, error = current_model(model_name)
    if error:
        return error
    try:
        study_tags = to_jsonable(safe_call(model, "studies", [])) or []
        studies = []
        for tag in study_tags:
            item = {"tag": tag}
            try:
                study = model.java.study(tag)
                item["label"] = safe_call(study, "label", tag)
                item["steps"] = [
                    {"tag": step_tag, "label": safe_call(study.feature(step_tag), "label", step_tag), "type": safe_call(study.feature(step_tag), "getType", None)}
                    for step_tag in list_tags(study.feature())
                ]
            except Exception:
                pass
            studies.append(item)
        return {"success": True, "studies": studies, "count": len(studies)}
    except Exception as exc:
        return {"success": False, "error": f"Failed to list studies: {exc}"}


def study_create(
    study_name: str = "std1",
    label: Optional[str] = None,
    model_name: Optional[str] = None,
) -> dict:
    """Create or return a study node."""
    model, error = current_model(model_name)
    if error:
        return error
    study, study_error = ensure_study(model, study_name=study_name, create=True)
    if study_error:
        return {"success": False, "error": study_error}
    try:
        if label:
            study.label(label)
    except Exception:
        pass
    return {"success": True, "study": study_name, "label": safe_call(study, "label", label or study_name)}


def study_create_stationary(
    study_name: str = "std1",
    step_tag: Optional[str] = None,
    physics_tags: Optional[Sequence[str]] = None,
    model_name: Optional[str] = None,
) -> dict:
    """Create a stationary study step."""
    return _study_add_step("Stationary", study_name, step_tag, physics_tags, None, model_name)


def study_create_time_dependent(
    time_range: str,
    study_name: str = "std1",
    step_tag: Optional[str] = None,
    physics_tags: Optional[Sequence[str]] = None,
    model_name: Optional[str] = None,
) -> dict:
    """Create a time dependent study step."""
    return _study_add_step("Transient", study_name, step_tag, physics_tags, {"tlist": time_range}, model_name)


def study_create_frequency_domain(
    frequencies: str,
    study_name: str = "std1",
    step_tag: Optional[str] = None,
    physics_tags: Optional[Sequence[str]] = None,
    model_name: Optional[str] = None,
) -> dict:
    """Create a frequency domain study step."""
    return _study_add_step("Frequency", study_name, step_tag, physics_tags, {"plist": frequencies}, model_name)


def _study_add_step(
    step_type: str,
    study_name: str,
    step_tag: Optional[str],
    physics_tags: Optional[Sequence[str]],
    properties: Optional[dict],
    model_name: Optional[str],
) -> dict:
    model, error = current_model(model_name)
    if error:
        return error
    study, study_error = ensure_study(model, study_name=study_name, create=True)
    if study_error:
        return {"success": False, "error": study_error}
    try:
        prefix = {"Stationary": "stat", "Transient": "time", "Frequency": "freq"}.get(step_type, "step")
        tag = step_tag or unique_tag(list_tags(study.feature()), prefix)
        step = study.feature().create(tag, step_type)
        prop_result = set_properties(step, properties or {})
        activated: dict[str, bool] = {}
        if physics_tags:
            for physics_tag in physics_tags:
                try:
                    step.set(f"activate/{physics_tag}", True)
                    activated[physics_tag] = True
                except Exception:
                    activated[physics_tag] = False
        return {
            "success": not prop_result["failed"],
            "study": study_name,
            "step": {"tag": tag, "type": step_type, "properties": properties or {}, "property_result": prop_result, "activated": activated},
        }
    except Exception as exc:
        return {"success": False, "error": f"Failed to create study step: {exc}"}


def study_solve(
    study_name: Optional[str] = None,
    model_name: Optional[str] = None,
) -> dict:
    """Solve a study synchronously."""
    model, error = current_model(model_name)
    if error:
        return error
    try:
        model.solve(study_name)
        return {
            "success": True,
            "study": study_name,
            "message": "Solving completed.",
            "solutions": to_jsonable(safe_call(model, "solutions", [])),
            "problems": to_jsonable(safe_call(model, "problems", [])),
        }
    except Exception as exc:
        return {
            "success": False,
            "error": f"Failed to solve study: {exc}",
            "study": study_name,
            "problems": to_jsonable(safe_call(model, "problems", [])),
        }


def solutions_list(model_name: Optional[str] = None) -> dict:
    """List solutions."""
    model, error = current_model(model_name)
    if error:
        return error
    try:
        solutions = to_jsonable(safe_call(model, "solutions", [])) or []
        return {"success": True, "solutions": solutions, "count": len(solutions)}
    except Exception as exc:
        return {"success": False, "error": f"Failed to list solutions: {exc}"}


def datasets_list(model_name: Optional[str] = None) -> dict:
    """List result datasets."""
    model, error = current_model(model_name)
    if error:
        return error
    try:
        datasets = to_jsonable(safe_call(model, "datasets", [])) or []
        return {"success": True, "datasets": datasets, "count": len(datasets)}
    except Exception as exc:
        return {"success": False, "error": f"Failed to list datasets: {exc}"}
