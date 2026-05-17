"""Rule-based validators for COMSOL model completeness and physical setup."""

from __future__ import annotations

from typing import Any, Optional

from ..backends import mph_backend
from ..workflows.templates import get_template


PHYSICS_REQUIREMENTS = {
    "electrostatics": {
        "physics_tags": ["es", "Electrostatics"],
        "required_material_properties": ["relpermittivity"],
        "required_any_boundary": ["Ground", "ElectricPotential", "Terminal"],
        "warn_if_missing": ["Ground"],
        "result_expressions": ["es.V", "es.normE", "es.intWe", "2*es.intWe/V0^2"],
        "rag_query": "electrostatics ground terminal electric potential boundary condition",
    },
    "heat_transfer": {
        "physics_tags": ["ht", "HeatTransfer", "Heat Transfer in Solids"],
        "required_material_properties": ["thermalconductivity"],
        "required_any_boundary": ["TemperatureBoundary", "HeatFluxBoundary", "ConvectiveHeatFlux"],
        "warn_if_missing": [],
        "result_expressions": ["T", "ht.qx"],
        "rag_query": "heat transfer temperature heat flux boundary condition",
    },
    "fluid_flow": {
        "physics_tags": ["spf", "LaminarFlow", "Laminar Flow"],
        "required_material_properties": ["density", "dynamicviscosity"],
        "required_any_boundary": ["InletBoundary", "OutletBoundary"],
        "warn_if_missing": ["OutletBoundary"],
        "result_expressions": ["spf.U", "p"],
        "rag_query": "laminar flow inlet outlet wall boundary condition",
    },
    "solid_mechanics": {
        "physics_tags": ["solid", "SolidMechanics", "Solid Mechanics"],
        "required_material_properties": ["youngsmodulus", "poissonsratio"],
        "required_any_boundary": ["Fixed", "Roller", "PrescribedDisplacement"],
        "warn_if_missing": ["Fixed"],
        "result_expressions": ["solid.mises", "solid.disp"],
        "rag_query": "solid mechanics fixed constraint boundary load von Mises",
    },
    "magnetic_fields": {
        "physics_tags": ["mf", "InductionCurrents", "Magnetic Fields", "磁场"],
        "required_material_properties": ["mur"],
        "required_any_boundary": ["Coil", "ExternalCurrentDensity", "MagneticInsulation"],
        "warn_if_missing": ["Coil"],
        "result_expressions": ["mf.normB", "mf.normH", "mf.intWm", "2*mf.intWm/I0^2"],
        "rag_query": "magnetic fields coil current inductance magnetic energy",
    },
    "darcy_flow": {
        "physics_tags": ["dl", "DarcysLaw", "Darcy"],
        "required_material_properties": ["kappa", "permeability", "dynamicviscosity", "porosity"],
        "required_any_boundary": ["Pressure", "MassFlux"],
        "warn_if_missing": [],
        "result_expressions": ["dl.p", "dl.U"],
        "rag_query": "Darcy Law permeability porous medium pressure boundary condition",
    },
    "electric_thermal": {
        "physics_tags": ["ec", "ConductiveMedia", "ht", "HeatTransfer"],
        "required_material_properties": ["electricconductivity", "thermalconductivity"],
        "required_any_boundary": ["Ground", "ElectricPotential", "HeatSource"],
        "warn_if_missing": ["HeatSource"],
        "result_expressions": ["ec.V", "ec.Qrh", "T"],
        "rag_query": "Joule heating Electric Currents Heat Transfer multiphysics coupling",
    },
}


def model_validate_all(physics_type: Optional[str] = None, include_results: bool = False) -> dict:
    """Run workflow, physics, boundary, material, mesh, study, and optional result checks."""
    inspection = mph_backend.model_inspect()
    if not inspection.get("success"):
        return {"success": False, "error": inspection.get("error"), "mph_status": mph_backend.mph_status()}
    model = inspection.get("model", {})
    inferred = physics_type or _infer_physics_type(model)
    sections = {
        "workflow": _validate_workflow(model),
        "physics": _validate_physics(model, inferred),
        "boundaries": _validate_boundaries(model, inferred),
        "materials": _validate_materials(model, inferred),
        "mesh": _validate_mesh(model),
        "study": _validate_study(model),
    }
    if include_results:
        sections["results"] = _validate_results(model, inferred, evaluate=False)
    issues = _flatten(sections, "issues")
    warnings = _flatten(sections, "warnings")
    recommendations = _flatten(sections, "recommendations")
    return {
        "success": True,
        "valid": not issues,
        "physics_type": inferred,
        "sections": sections,
        "issues": issues,
        "warnings": warnings,
        "recommendations": recommendations,
        "model_summary": _summary(model),
    }


def physics_validate_setup(physics_type: Optional[str] = None) -> dict:
    """Validate physics interface presence and high-level compatibility."""
    return _section_response("physics", _validate_physics, physics_type)


def boundary_validate_conditions(physics_type: Optional[str] = None) -> dict:
    """Validate boundary condition presence and common physical omissions."""
    return _section_response("boundaries", _validate_boundaries, physics_type)


def material_validate_properties(physics_type: Optional[str] = None) -> dict:
    """Validate material presence and property coverage for a physics family."""
    return _section_response("materials", _validate_materials, physics_type)


def mesh_validate(physics_type: Optional[str] = None) -> dict:
    """Validate mesh presence and provide mesh quality recommendations."""
    return _section_response("mesh", _validate_mesh, physics_type)


def study_validate(physics_type: Optional[str] = None) -> dict:
    """Validate study and solution presence."""
    return _section_response("study", _validate_study, physics_type)


def results_validate_physics(physics_type: Optional[str] = None, evaluate: bool = False) -> dict:
    """Validate result expressions for the selected physics family."""
    return _section_response("results", lambda model, inferred: _validate_results(model, inferred, evaluate=evaluate), physics_type)


def _section_response(name: str, validator, physics_type: Optional[str]) -> dict:
    inspection = mph_backend.model_inspect()
    if not inspection.get("success"):
        return {"success": False, "error": inspection.get("error"), "mph_status": mph_backend.mph_status()}
    model = inspection.get("model", {})
    inferred = physics_type or _infer_physics_type(model)
    section = validator(model, inferred)
    return {"success": True, "valid": not section["issues"], "physics_type": inferred, name: section, "model_summary": _summary(model)}


def _validate_workflow(model: dict) -> dict:
    issues = []
    warnings = []
    recommendations = []
    required = [
        ("components", "Create at least one component before geometry/physics."),
        ("geometries", "Create and build geometry before material and physics assignment."),
        ("materials", "Add material properties before solving."),
        ("physics", "Add a physics interface matching the modeling goal."),
        ("meshes", "Create and build a mesh before solving."),
        ("studies", "Create a study before solving."),
    ]
    for key, message in required:
        if not _has_items(model, key):
            issues.append({"code": f"missing_{key}", "message": message, "step": key})
    if not _has_items(model, "parameters"):
        warnings.append({"code": "no_parameters", "message": "No global parameters found; parametric edits and unit checking will be harder."})
    problems = model.get("problems") or []
    if problems:
        issues.append({"code": "model_problems", "message": "COMSOL reports model problems.", "details": problems})
    if not _has_items(model, "solutions"):
        recommendations.append({"code": "not_solved", "message": "After setup validation, run study_solve and re-check problems/results."})
    return {"issues": issues, "warnings": warnings, "recommendations": recommendations}


def _validate_physics(model: dict, physics_type: str) -> dict:
    issues = []
    warnings = []
    recommendations = []
    physics = _as_strings(model.get("physics"))
    if not physics:
        issues.append({"code": "missing_physics", "message": "No physics interface found."})
    req = PHYSICS_REQUIREMENTS.get(physics_type)
    if req and physics and not _contains_any(physics, req["physics_tags"]):
        issues.append(
            {
                "code": "physics_mismatch",
                "message": f"Model physics do not appear to include {physics_type}.",
                "expected": req["physics_tags"],
                "actual": physics,
            }
        )
    if len(physics) > 1:
        recommendations.append({"code": "multiphysics_review", "message": "Multiple physics interfaces detected; verify couplings and study activation."})
    if physics_type == "electric_thermal":
        text = _model_text(model)
        has_ec = any(term in text for term in ["ec", "conductivemedia", "electric currents"])
        has_ht = any(term in text for term in ["ht", "heattransfer", "heat transfer"])
        has_coupling = any(term in text for term in ["multiphysics", "electromagneticheating", "jouleheating", "heatsource"])
        if has_ec and has_ht and not has_coupling:
            issues.append(
                {
                    "code": "missing_electric_thermal_coupling",
                    "message": "Electric Currents and Heat Transfer are present without a detected heat source or multiphysics coupling.",
                    "recommended_tools": ["multiphysics_add_electromagnetic_heating", "heat_transfer_add_heat_source"],
                }
            )
    if req:
        recommendations.append({"code": "rag_check", "message": "Use RAG to verify physics-specific setup.", "query": req["rag_query"]})
    return {"issues": issues, "warnings": warnings, "recommendations": recommendations}


def _validate_boundaries(model: dict, physics_type: str) -> dict:
    issues = []
    warnings = []
    recommendations = []
    physics = _as_strings(model.get("physics"))
    if not physics:
        return {"issues": [{"code": "no_physics_for_boundaries", "message": "Add physics before boundary conditions."}], "warnings": warnings, "recommendations": recommendations}
    req = PHYSICS_REQUIREMENTS.get(physics_type)
    boundary_text = _model_text(model)
    if req:
        if not any(term.lower() in boundary_text for term in req["required_any_boundary"]):
            item = {
                "code": "missing_characteristic_boundary",
                "message": f"No characteristic {physics_type} boundary condition was detected from model metadata.",
                "expected_any": req["required_any_boundary"],
                "note": "If COMSOL metadata does not expose feature names through mph, confirm with boundary_list_conditions.",
            }
            if physics_type == "magnetic_fields" and _metadata_limited(model):
                item["code"] = "magnetic_boundary_metadata_not_detected"
                item["message"] = "Magnetic boundary/coil features were not visible in mph metadata; model is solved without COMSOL problems, so confirm with physics_list_features."
                warnings.append(item)
            else:
                issues.append(item)
        for term in req["warn_if_missing"]:
            if term.lower() not in boundary_text:
                warnings.append({"code": f"missing_{term.lower()}", "message": f"Could not detect {term}; check reference/constraint boundary conditions."})
    if physics_type == "electrostatics":
        has_ground = "ground" in boundary_text
        has_excitation = any(term in boundary_text for term in ["electricpotential", "terminal", "floatingpotential"])
        metadata_limited = _metadata_limited(model)
        if not has_ground:
            warnings.append({"code": "missing_electric_reference", "message": "No Ground/reference was detected; electrostatic potential may be underdetermined."})
        if not has_excitation:
            item = {"code": "missing_electric_excitation", "message": "No Terminal/ElectricPotential excitation was detected."}
            if metadata_limited:
                item["code"] = "electric_excitation_not_detected"
                item["message"] = "Terminal/ElectricPotential was not visible in mph metadata; model is solved without COMSOL problems, so confirm with boundary_list_conditions or GUI."
                warnings.append(item)
            else:
                issues.append(item)
        if has_ground and has_excitation:
            recommendations.append(
                {
                    "code": "capacitance_energy_check",
                    "message": "For capacitor models, compare analytic or terminal capacitance with 2*es.intWe/V0^2.",
                    "expressions": ["es.intWe", "2*es.intWe/V0^2", "es.normE"],
                }
            )
    if physics_type == "heat_transfer":
        has_temperature = "temperatureboundary" in boundary_text or "temperature" in boundary_text
        has_flux = "heatfluxboundary" in boundary_text or "heatflux" in boundary_text or "convectiveheatflux" in boundary_text
        has_heat_source = any(term in boundary_text for term in ["heatsource", "q0", "heat rate", "heatrate"])
        if not (has_temperature or has_flux or has_heat_source):
            issues.append({"code": "heat_no_thermal_driving_condition", "message": "No temperature, heat flux, convection, or heat source was detected."})
        if has_flux and not has_temperature and "convectiveheatflux" not in boundary_text:
            warnings.append({"code": "possible_all_neumann_heat_problem", "message": "Heat flux without a temperature/convection reference can leave absolute temperature underdetermined."})
    if physics_type == "fluid_flow":
        has_inlet = "inletboundary" in boundary_text or "inlet" in boundary_text
        has_outlet = "outletboundary" in boundary_text or "outlet" in boundary_text or "pressure" in boundary_text
        if not has_inlet:
            issues.append({"code": "flow_missing_inlet", "message": "No inlet velocity/flow boundary was detected."})
        if not has_outlet:
            issues.append({"code": "flow_missing_outlet_or_pressure_reference", "message": "No outlet or pressure reference was detected."})
        if "inletboundary" in boundary_text and "outletboundary" not in boundary_text:
            issues.append({"code": "flow_without_outlet", "message": "Inlet detected without an outlet; pressure reference may be missing."})
        recommendations.append({"code": "reynolds_estimate", "message": "Estimate Reynolds number from density, viscosity, characteristic length, and inlet speed before trusting laminar-flow assumptions."})
    if physics_type == "solid_mechanics":
        has_load = any(term in boundary_text for term in ["boundaryload", "force", "pressure", "load"])
        has_constraint = any(term in boundary_text for term in ["fixed", "roller", "prescribeddisplacement"])
        if not has_constraint:
            issues.append({"code": "solid_missing_displacement_constraint", "message": "No fixed/roller/prescribed displacement constraint was detected; rigid body motion is likely."})
        if not has_load:
            warnings.append({"code": "solid_no_load_detected", "message": "No mechanical load was detected; solved stresses may be trivial unless loads are defined elsewhere."})
        if has_load and not has_constraint:
            issues.append({"code": "unconstrained_solid", "message": "Load detected without a clear displacement constraint; rigid body motion is likely."})
    if physics_type == "magnetic_fields":
        has_coil = "coil" in boundary_text or "externalcurrentdensity" in boundary_text
        if not has_coil:
            if _metadata_limited(model):
                warnings.append({"code": "magnetic_excitation_not_detected", "message": "Coil/current excitation was not visible in mph metadata; confirm with physics_list_features."})
            else:
                issues.append({"code": "missing_magnetic_current_excitation", "message": "No Coil or current-density excitation was detected."})
        recommendations.append(
            {
                "code": "inductance_energy_check",
                "message": "For inductor models, check magnetic energy and L = 2*mf.intWm/I0^2 when mf.intWm is available.",
                "expressions": ["mf.normB", "mf.intWm", "2*mf.intWm/I0^2"],
            }
        )
    if physics_type == "electric_thermal":
        has_proxy_flux = "heatfluxboundary" in boundary_text and "ec.qrh" in boundary_text
        has_domain_source = "heatsource" in boundary_text
        if has_proxy_flux and not has_domain_source:
            issues.append(
                {
                    "code": "joule_heating_boundary_flux_proxy",
                    "message": "Joule heating appears to be approximated as boundary heat flux; use a domain heat source or multiphysics coupling instead.",
                    "recommended_tools": ["heat_transfer_add_heat_source", "multiphysics_add_electromagnetic_heating"],
                }
            )
    recommendations.append({"code": "confirm_entity_numbers", "message": "Boundary physics correctness depends on entity numbers; verify selections with geometry_get_entity_counts or GUI screenshot."})
    return {"issues": issues, "warnings": warnings, "recommendations": recommendations}


def _validate_materials(model: dict, physics_type: str) -> dict:
    issues = []
    warnings = []
    recommendations = []
    materials = _as_strings(model.get("materials"))
    if not materials:
        issues.append({"code": "missing_materials", "message": "No materials found."})
        return {"issues": issues, "warnings": warnings, "recommendations": recommendations}
    req = PHYSICS_REQUIREMENTS.get(physics_type)
    if req:
        model_text = _model_text(model)
        missing = [prop for prop in req["required_material_properties"] if prop.lower() not in model_text]
        if missing:
            warnings.append(
                {
                    "code": "material_properties_not_detected",
                    "message": "Required material properties were not detected in model metadata; COMSOL may still store them internally.",
                    "missing": missing,
                    "recommended_tool": "material_info",
                }
            )
        if physics_type == "electrostatics" and "relpermittivity" not in model_text:
            warnings.append({"code": "dielectric_property_not_detected", "message": "Electrostatics needs dielectric permittivity on insulating domains; inspect material property groups."})
        if physics_type == "heat_transfer" and "thermalconductivity" not in model_text:
            warnings.append({"code": "thermal_conductivity_not_detected", "message": "Heat transfer needs thermal conductivity for solid/fluid domains."})
        if physics_type == "fluid_flow":
            for prop in ["density", "dynamicviscosity"]:
                if prop not in model_text:
                    warnings.append({"code": f"{prop}_not_detected", "message": f"Fluid flow needs {prop} for Reynolds number and momentum equations."})
        if physics_type == "darcy_flow":
            missing_darcy = [prop for prop in ["kappa", "permeability", "porosity", "dynamicviscosity"] if prop not in model_text]
            if missing_darcy:
                issues.append(
                    {
                        "code": "darcy_porous_medium_properties_not_detected",
                        "message": "Darcy porous medium properties were not detected; generic material properties may not be enough.",
                        "missing": missing_darcy,
                        "recommended_tool": "darcy_set_porous_medium_properties",
                    }
                )
        if physics_type == "solid_mechanics":
            for prop in ["youngsmodulus", "poissonsratio"]:
                if prop not in model_text:
                    warnings.append({"code": f"{prop}_not_detected", "message": f"Solid mechanics needs {prop} for elastic material response."})
    recommendations.append({"code": "unit_check", "message": "Check all material values include units or are dimensionless where COMSOL expects dimensionless input."})
    return {"issues": issues, "warnings": warnings, "recommendations": recommendations}


def _validate_mesh(model: dict, physics_type: str = "general") -> dict:
    issues = []
    warnings = []
    recommendations = []
    if not _has_items(model, "meshes"):
        issues.append({"code": "missing_mesh", "message": "No mesh sequence found."})
    else:
        recommendations.append({"code": "mesh_convergence", "message": "Run at least one mesh refinement check for quantitative results."})
        if physics_type in {"electrostatics", "heat_transfer"}:
            recommendations.append({"code": "boundary_layer_resolution", "message": "Refine near high-gradient boundaries, thin gaps, tips, and heat sources."})
        if physics_type == "fluid_flow":
            recommendations.append({"code": "flow_mesh_quality", "message": "Check wall resolution, narrow channels, and element skewness before trusting pressure drop."})
    return {"issues": issues, "warnings": warnings, "recommendations": recommendations}


def _validate_study(model: dict, physics_type: str = "general") -> dict:
    issues = []
    warnings = []
    recommendations = []
    if not _has_items(model, "studies"):
        issues.append({"code": "missing_study", "message": "No study found."})
    if _has_items(model, "studies") and not _has_items(model, "solutions"):
        warnings.append({"code": "study_not_solved", "message": "Study exists but no solution is listed."})
    if physics_type in {"electrostatics", "heat_transfer", "solid_mechanics"}:
        recommendations.append({"code": "stationary_first", "message": "Start with a stationary study unless the physical question is explicitly time-dependent."})
    if physics_type == "fluid_flow":
        recommendations.append({"code": "flow_initialization", "message": "For difficult flow cases, ramp inlet velocity or solve a simpler stationary case first."})
    return {"issues": issues, "warnings": warnings, "recommendations": recommendations}


def _validate_results(model: dict, physics_type: str, evaluate: bool = False) -> dict:
    issues = []
    warnings = []
    recommendations = []
    if not _has_items(model, "solutions"):
        issues.append({"code": "no_solution_for_results", "message": "No solution found; solve the model before validating result expressions."})
    req = PHYSICS_REQUIREMENTS.get(physics_type)
    expressions = req["result_expressions"] if req else (get_template(physics_type) or {}).get("result_expressions", [])
    evaluations = []
    if evaluate and expressions:
        for expression in expressions:
            evaluations.append(mph_backend.results_evaluate(expression))
    recommendations.append({"code": "result_expressions", "message": "Evaluate standard expressions for this physics.", "expressions": expressions})
    return {"issues": issues, "warnings": warnings, "recommendations": recommendations, "evaluations": evaluations}


def _infer_physics_type(model: dict) -> str:
    text = _model_text(model)
    if any(term in text for term in ["darcyslaw", "darcy", "'dl'", '"dl"']):
        return "darcy_flow"
    if any(term in text for term in ["conductivemedia", "'ec'", '"ec"']) and any(term in text for term in ["heattransfer", "'ht'", '"ht"']):
        return "electric_thermal"
    for physics_type, req in PHYSICS_REQUIREMENTS.items():
        if any(tag.lower() in text for tag in req["physics_tags"]):
            return physics_type
    return "general"


def _has_items(model: dict, key: str) -> bool:
    value = model.get(key)
    if isinstance(value, dict):
        return bool(value)
    if isinstance(value, list):
        return bool(value)
    return bool(value)


def _as_strings(value: Any) -> list[str]:
    if isinstance(value, dict):
        return [str(key) for key in value.keys()] + [str(item) for item in value.values()]
    if isinstance(value, list):
        return [str(item) for item in value]
    if value is None:
        return []
    return [str(value)]


def _contains_any(values: list[str], expected: list[str]) -> bool:
    joined = " ".join(values).lower()
    return any(item.lower() in joined for item in expected)


def _model_text(model: dict) -> str:
    return str(model).lower()


def _metadata_limited(model: dict) -> bool:
    """Return True when mph summary lacks feature metadata but model has a clean solution."""
    has_solution = _has_items(model, "solutions")
    no_problems = not bool(model.get("problems"))
    return has_solution and no_problems


def _flatten(sections: dict, key: str) -> list[dict]:
    output = []
    for section_name, section in sections.items():
        for item in section.get(key, []):
            tagged = dict(item)
            tagged.setdefault("section", section_name)
            output.append(tagged)
    return output


def _summary(model: dict) -> dict:
    keys = ["name", "parameters", "components", "geometries", "materials", "physics", "meshes", "studies", "solutions", "datasets", "problems"]
    return {key: model.get(key) for key in keys}
