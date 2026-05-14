"""Built-in COMSOL modeling workflow templates."""

from __future__ import annotations

BASE_STEPS = [
    "requirements",
    "parameters",
    "component",
    "geometry",
    "geometry_build",
    "materials",
    "physics",
    "boundaries",
    "mesh",
    "study",
    "solve",
    "results",
    "save_version",
]

TEMPLATES = {
    "general": {
        "name": "general",
        "title": "General COMSOL Model",
        "physics": [],
        "recommended_parameters": ["length", "width", "height"],
        "boundary_conditions": [],
        "result_expressions": [],
        "rag_queries": ["COMSOL modeling workflow", "COMSOL geometry build mesh study solve"],
        "steps": BASE_STEPS,
    },
    "electrostatics": {
        "name": "electrostatics",
        "title": "Electrostatics / Capacitance",
        "physics": ["Electrostatics"],
        "recommended_parameters": ["V0", "epsr", "gap", "electrode_radius"],
        "boundary_conditions": ["Ground", "ElectricPotential", "Terminal", "ZeroCharge"],
        "result_expressions": ["es.V", "es.normE", "es.intWe", "2*es.intWe/V0^2"],
        "rag_queries": ["electrostatics terminal capacitance COMSOL", "electric potential ground boundary condition"],
        "steps": BASE_STEPS,
    },
    "heat_transfer": {
        "name": "heat_transfer",
        "title": "Heat Transfer",
        "physics": ["Heat Transfer in Solids"],
        "recommended_parameters": ["T_amb", "q0", "h_conv", "k_material"],
        "boundary_conditions": ["TemperatureBoundary", "HeatFluxBoundary", "ConvectiveHeatFlux", "ThermalInsulation"],
        "result_expressions": ["T", "maxop1(T)", "ht.qx", "ht.gradT"],
        "rag_queries": ["heat flux boundary temperature COMSOL", "convective heat flux heat transfer module"],
        "steps": BASE_STEPS,
    },
    "fluid_flow": {
        "name": "fluid_flow",
        "title": "Laminar Flow",
        "physics": ["Laminar Flow"],
        "recommended_parameters": ["U_in", "p_out", "rho", "mu", "channel_width"],
        "boundary_conditions": ["InletBoundary", "OutletBoundary", "Wall", "Symmetry"],
        "result_expressions": ["spf.U", "p", "u", "v", "w"],
        "rag_queries": ["laminar flow inlet outlet COMSOL", "no slip wall boundary laminar flow"],
        "steps": BASE_STEPS,
    },
    "solid_mechanics": {
        "name": "solid_mechanics",
        "title": "Solid Mechanics",
        "physics": ["Solid Mechanics"],
        "recommended_parameters": ["E", "nu", "load", "fixed_boundary"],
        "boundary_conditions": ["Fixed", "Roller", "BoundaryLoad", "Displacement"],
        "result_expressions": ["solid.mises", "solid.disp", "solid.u", "solid.v", "solid.w"],
        "rag_queries": ["solid mechanics fixed constraint boundary load COMSOL", "von Mises stress solid mechanics"],
        "steps": BASE_STEPS,
    },
}


def list_templates() -> list[dict]:
    return [
        {
            "name": template["name"],
            "title": template["title"],
            "physics": template["physics"],
            "recommended_parameters": template["recommended_parameters"],
            "boundary_conditions": template["boundary_conditions"],
            "result_expressions": template["result_expressions"],
        }
        for template in TEMPLATES.values()
    ]


def get_template(name: str) -> dict | None:
    return TEMPLATES.get((name or "").strip().lower())

