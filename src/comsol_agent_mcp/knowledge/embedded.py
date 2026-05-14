"""Embedded COMSOL modeling knowledge for quick offline guidance."""

from __future__ import annotations

from typing import Optional

DOCS = {
    "workflow": {
        "title": "COMSOL Modeling Workflow",
        "description": "A compact workflow for building and validating COMSOL models.",
        "content": (
            "Recommended sequence: requirements, parameters, component, geometry, geometry build, "
            "materials, physics, boundaries, mesh, study, solve, results, and version save. Validate "
            "after each structural step before moving to the next."
        ),
    },
    "mph_api": {
        "title": "mph API Notes",
        "description": "Practical notes for Python mph automation.",
        "content": (
            "Use mph.Client to start or connect to COMSOL. Load models with client.load, create with "
            "client.create, access Java API through model.java, evaluate expressions with model.evaluate, "
            "and save with model.save."
        ),
    },
    "physics_guide": {
        "title": "Physics Guide",
        "description": "Common physics interfaces, boundaries, and result expressions.",
        "content": (
            "Electrostatics uses Ground, ElectricPotential, Terminal, and expressions like es.V and es.normE. "
            "Heat transfer uses TemperatureBoundary, HeatFluxBoundary, ConvectiveHeatFlux, and T. "
            "Laminar flow uses InletBoundary, OutletBoundary, Wall, p, and spf.U."
        ),
    },
}

PHYSICS_GUIDES = {
    "electrostatics": {
        "tool_to_add": "future geometry/physics tool or Java API via mph model.java",
        "common_boundary_conditions": ["Ground", "ElectricPotential", "Terminal", "SurfaceChargeDensity"],
        "common_expressions": ["es.normE", "es.V", "es.intWe"],
        "rag_queries": ["electrostatics boundary conditions", "capacitance terminal electrostatics"],
    },
    "heat_transfer": {
        "tool_to_add": "future heat transfer workflow",
        "common_boundary_conditions": ["TemperatureBoundary", "HeatFluxBoundary", "ConvectiveHeatFlux", "ThermalInsulation"],
        "common_expressions": ["T", "ht.qx", "ht.gradT"],
        "rag_queries": ["heat transfer boundary heat flux temperature", "convective heat flux COMSOL"],
    },
    "fluid_flow": {
        "tool_to_add": "future laminar flow workflow",
        "common_boundary_conditions": ["InletBoundary", "OutletBoundary", "Wall", "Symmetry"],
        "common_expressions": ["spf.U", "p", "u", "v", "w"],
        "rag_queries": ["laminar flow inlet outlet boundary condition", "COMSOL no slip wall"],
    },
    "solid_mechanics": {
        "tool_to_add": "future solid mechanics workflow",
        "common_boundary_conditions": ["Fixed", "Roller", "BoundaryLoad", "Displacement"],
        "common_expressions": ["solid.mises", "solid.disp", "solid.u", "solid.v", "solid.w"],
        "rag_queries": ["solid mechanics fixed constraint boundary load", "von Mises stress COMSOL"],
    },
}

BEST_PRACTICES = {
    "geometry": {
        "tips": ["Parameterize dimensions.", "Build and inspect geometry before adding physics.", "Start simple."],
        "common_mistakes": ["Unbuilt geometry.", "Undefined parameters.", "Overly detailed imported CAD."],
    },
    "mesh": {
        "tips": ["Start coarse.", "Refine high-gradient regions.", "Check mesh quality before solving."],
        "common_mistakes": ["Globally over-refining.", "Ignoring small sliver features."],
    },
    "physics": {
        "tips": ["Verify materials and boundary selections.", "Use consistent units.", "Start with one physics interface."],
        "common_mistakes": ["Missing constraints.", "Wrong boundary numbers.", "Incorrect material properties."],
    },
    "solver": {
        "tips": ["Use defaults first.", "Use continuation for nonlinear problems.", "Save before long solves."],
        "common_mistakes": ["Changing solver settings too early.", "Solving before mesh/physics validation."],
    },
    "results": {
        "tips": ["Check expected units.", "Compare with simple estimates.", "Export key plots and scalar values."],
        "common_mistakes": ["Trusting non-converged results.", "Using wrong dataset."],
    },
}

TROUBLESHOOTING = {
    "geometry_build_failed": {
        "causes": ["Overlapping objects", "Undefined geometry parameters", "Invalid boolean operation"],
        "solutions": ["Build step by step", "Check parameters", "Use RAG query: geometry build failed boolean union"],
    },
    "mesh_failed": {
        "causes": ["Tiny features", "Bad imported CAD", "Mesh size too small"],
        "solutions": ["Coarsen mesh", "Defeature geometry", "Inspect failed entities in GUI"],
    },
    "solver_no_convergence": {
        "causes": ["Poor mesh", "Bad boundary conditions", "Strong nonlinearity", "Scaling issues"],
        "solutions": ["Check physics setup", "Use continuation", "Try smaller time steps for transient studies"],
    },
    "license_error": {
        "causes": ["Unavailable COMSOL license", "Missing module license", "License server issue"],
        "solutions": ["Check COMSOL License Manager", "Confirm required module is licensed"],
    },
}


def docs_get(topic: str) -> dict:
    if topic not in DOCS:
        return {"success": False, "error": f"Unknown topic: {topic}", "available_topics": sorted(DOCS)}
    return {"success": True, "topic": topic, **DOCS[topic]}


def physics_get_guide(physics_type: str) -> dict:
    if physics_type not in PHYSICS_GUIDES:
        return {"success": False, "error": f"Unknown physics type: {physics_type}", "available_types": sorted(PHYSICS_GUIDES)}
    return {"success": True, "physics_type": physics_type, "guide": PHYSICS_GUIDES[physics_type]}


def modeling_best_practices(category: str) -> dict:
    if category not in BEST_PRACTICES:
        return {"success": False, "error": f"Unknown category: {category}", "available_categories": sorted(BEST_PRACTICES)}
    return {"success": True, "category": category, "best_practices": BEST_PRACTICES[category]}


def troubleshoot(error_type: str, context: Optional[str] = None) -> dict:
    if error_type not in TROUBLESHOOTING:
        return {"success": False, "error": f"Unknown error type: {error_type}", "available_types": sorted(TROUBLESHOOTING)}
    return {"success": True, "error_type": error_type, "context": context, **TROUBLESHOOTING[error_type]}

