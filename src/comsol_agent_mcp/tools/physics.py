"""Physics interface tools for COMSOL models."""

from __future__ import annotations

from typing import Optional, Sequence

from .common import current_model, ensure_component, get_physics, list_tags, safe_call, set_selection, to_jsonable, unique_tag


PHYSICS_CATALOG = {
    "electrostatics": {
        "type": "Electrostatics",
        "tag": "es",
        "label": "Electrostatics",
        "module": "ACDC_Module",
        "domain_default": True,
        "common_boundaries": ["Ground", "ElectricPotential", "Terminal", "ZeroCharge"],
        "result_expressions": ["es.V", "es.normE", "es.intWe"],
    },
    "heat_transfer": {
        "type": "HeatTransfer",
        "tag": "ht",
        "label": "Heat Transfer in Solids",
        "module": "Heat_Transfer_Module",
        "domain_default": True,
        "common_boundaries": ["TemperatureBoundary", "HeatFluxBoundary", "ConvectiveHeatFlux", "ThermalInsulation"],
        "result_expressions": ["T", "ht.qx", "ht.gradT"],
    },
    "laminar_flow": {
        "type": "LaminarFlow",
        "tag": "spf",
        "label": "Laminar Flow",
        "module": "CFD_Module",
        "domain_default": True,
        "common_boundaries": ["InletBoundary", "OutletBoundary", "Wall", "Symmetry"],
        "result_expressions": ["spf.U", "p", "u", "v", "w"],
    },
    "solid_mechanics": {
        "type": "SolidMechanics",
        "tag": "solid",
        "label": "Solid Mechanics",
        "module": "Structural_Mechanics_Module",
        "domain_default": True,
        "common_boundaries": ["Fixed", "Roller", "BoundaryLoad", "Displacement"],
        "result_expressions": ["solid.mises", "solid.disp", "solid.u", "solid.v", "solid.w"],
    },
    "electric_currents": {
        "type": "ConductiveMedia",
        "tag": "ec",
        "label": "Electric Currents",
        "module": "ACDC_Module",
        "domain_default": True,
        "common_boundaries": ["Ground", "ElectricPotential", "Terminal", "NormalCurrentDensity"],
        "result_expressions": ["ec.V", "ec.normJ", "ec.Qrh"],
    },
    "magnetic_fields": {
        "type": "InductionCurrents",
        "tag": "mf",
        "label": "Magnetic Fields",
        "module": "ACDC_Module",
        "domain_default": True,
        "common_boundaries": ["Coil", "ExternalCurrentDensity", "MagneticInsulation"],
        "result_expressions": ["mf.normB", "mf.normH", "mf.intWm"],
    },
}


def physics_get_available() -> dict:
    """Return supported physics helpers and Java API type identifiers."""
    return {"success": True, "physics": PHYSICS_CATALOG, "count": len(PHYSICS_CATALOG)}


def physics_list(model_name: Optional[str] = None, component_name: Optional[str] = None) -> dict:
    """List physics interfaces."""
    model, error = current_model(model_name)
    if error:
        return error
    try:
        if component_name:
            comp, comp_error = ensure_component(model, component_name=component_name, create=False)
            if comp_error:
                return {"success": False, "error": comp_error}
            physics = list_tags(comp.physics())
        else:
            physics = to_jsonable(safe_call(model, "physics", [])) or []
        multiphysics = to_jsonable(safe_call(model, "multiphysics", [])) or []
        return {"success": True, "physics": physics, "multiphysics": multiphysics, "count": len(physics)}
    except Exception as exc:
        return {"success": False, "error": f"Failed to list physics: {exc}"}


def physics_add(
    physics_type: str,
    tag: Optional[str] = None,
    component_name: str = "comp1",
    domains: Optional[Sequence[int]] = None,
    label: Optional[str] = None,
    model_name: Optional[str] = None,
) -> dict:
    """Add a physics interface through COMSOL's Java API."""
    model, error = current_model(model_name)
    if error:
        return error
    comp, comp_error = ensure_component(model, component_name=component_name, create=True)
    if comp_error:
        return {"success": False, "error": comp_error}
    try:
        existing = list_tags(comp.physics())
        physics_tag = tag or _default_tag_for_type(physics_type, existing)
        physics = comp.physics().create(physics_tag, physics_type, "geom1")
        if label:
            physics.label(label)
        selection = set_selection(physics, domains) if domains else {"type": "all", "selection": []}
        return {
            "success": True,
            "physics": {
                "tag": physics_tag,
                "type": physics_type,
                "label": safe_call(physics, "label", label or physics_type),
                "component": component_name,
                "selection": selection,
            },
        }
    except Exception as exc:
        return {"success": False, "error": f"Failed to add physics '{physics_type}': {exc}"}


def _default_tag_for_type(physics_type: str, existing: list[str]) -> str:
    for item in PHYSICS_CATALOG.values():
        if physics_type in {item["type"], item["label"], item["tag"]}:
            tag = item["tag"]
            return tag if tag not in existing else unique_tag(existing, tag)
    return unique_tag(existing, "phys")


def _add_named_physics(name: str, domains: Optional[Sequence[int]], component_name: str, model_name: Optional[str]) -> dict:
    item = PHYSICS_CATALOG[name]
    return physics_add(
        physics_type=item["type"],
        tag=item["tag"],
        component_name=component_name,
        domains=domains,
        label=item["label"],
        model_name=model_name,
    )


def physics_add_electrostatics(
    domains: Optional[Sequence[int]] = None,
    component_name: str = "comp1",
    model_name: Optional[str] = None,
) -> dict:
    """Add Electrostatics physics."""
    return _add_named_physics("electrostatics", domains, component_name, model_name)


def physics_add_heat_transfer(
    domains: Optional[Sequence[int]] = None,
    component_name: str = "comp1",
    model_name: Optional[str] = None,
) -> dict:
    """Add Heat Transfer in Solids physics."""
    return _add_named_physics("heat_transfer", domains, component_name, model_name)


def physics_add_laminar_flow(
    domains: Optional[Sequence[int]] = None,
    component_name: str = "comp1",
    model_name: Optional[str] = None,
) -> dict:
    """Add Laminar Flow physics."""
    return _add_named_physics("laminar_flow", domains, component_name, model_name)


def physics_add_solid_mechanics(
    domains: Optional[Sequence[int]] = None,
    component_name: str = "comp1",
    model_name: Optional[str] = None,
) -> dict:
    """Add Solid Mechanics physics."""
    return _add_named_physics("solid_mechanics", domains, component_name, model_name)


def physics_add_magnetic_fields(
    domains: Optional[Sequence[int]] = None,
    component_name: str = "comp1",
    model_name: Optional[str] = None,
) -> dict:
    """Add Magnetic Fields physics through the ACDC InductionCurrents interface."""
    return _add_named_physics("magnetic_fields", domains, component_name, model_name)


def physics_list_features(
    physics_tag: str,
    component_name: Optional[str] = None,
    model_name: Optional[str] = None,
) -> dict:
    """List features under a physics interface."""
    model, error = current_model(model_name)
    if error:
        return error
    physics, physics_error = get_physics(model, physics_tag, component_name)
    if physics_error:
        return {"success": False, "error": physics_error}
    try:
        features = []
        for tag in list_tags(physics.feature()):
            feature = physics.feature(tag)
            features.append({"tag": tag, "label": safe_call(feature, "label", tag), "type": safe_call(feature, "getType", None)})
        return {"success": True, "physics": physics_tag, "features": features, "count": len(features)}
    except Exception as exc:
        return {"success": False, "error": f"Failed to list physics features: {exc}"}


def physics_remove(
    physics_tag: str,
    component_name: str = "comp1",
    model_name: Optional[str] = None,
) -> dict:
    """Remove a physics interface."""
    model, error = current_model(model_name)
    if error:
        return error
    comp, comp_error = ensure_component(model, component_name=component_name, create=False)
    if comp_error:
        return {"success": False, "error": comp_error}
    try:
        comp.physics().remove(physics_tag)
        return {"success": True, "removed": physics_tag, "component": component_name}
    except Exception as exc:
        return {"success": False, "error": f"Failed to remove physics '{physics_tag}': {exc}"}
