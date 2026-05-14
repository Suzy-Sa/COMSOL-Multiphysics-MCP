from comsol_agent_mcp.validators import model_validator


def test_model_validate_all_reports_no_model_without_raising():
    result = model_validator.model_validate_all()
    assert result["success"] is False
    assert "mph_status" in result


def test_electrostatics_boundary_validation_flags_missing_ground():
    model = {
        "components": ["comp1"],
        "geometries": ["geom1"],
        "materials": ["mat1"],
        "physics": ["es"],
        "meshes": ["mesh1"],
        "studies": ["std1"],
        "solutions": [],
    }
    section = model_validator._validate_boundaries(model, "electrostatics")
    codes = {item["code"] for item in section["issues"] + section["warnings"]}
    assert "missing_characteristic_boundary" in codes or "missing_ground" in codes


def test_solid_mechanics_load_without_constraint_is_issue():
    model = {
        "physics": ["solid"],
        "feature": "BoundaryLoad",
    }
    section = model_validator._validate_boundaries(model, "solid_mechanics")
    assert any(item["code"] == "unconstrained_solid" for item in section["issues"])


def test_heat_transfer_all_flux_without_reference_warns():
    model = {
        "physics": ["ht"],
        "features": ["HeatFluxBoundary q0"],
    }
    section = model_validator._validate_boundaries(model, "heat_transfer")
    codes = {item["code"] for item in section["warnings"]}
    assert "possible_all_neumann_heat_problem" in codes


def test_fluid_flow_requires_inlet_and_outlet_or_pressure():
    model = {
        "physics": ["spf"],
        "features": ["InletBoundary U0"],
    }
    section = model_validator._validate_boundaries(model, "fluid_flow")
    codes = {item["code"] for item in section["issues"]}
    assert "flow_without_outlet" in codes or "flow_missing_outlet_or_pressure_reference" in codes


def test_electrostatics_requires_excitation_and_reference():
    model = {
        "physics": ["es"],
        "features": ["Ground"],
    }
    section = model_validator._validate_boundaries(model, "electrostatics")
    codes = {item["code"] for item in section["issues"]}
    assert "missing_electric_excitation" in codes


def test_electrostatics_clean_solved_metadata_gap_is_warning_not_hard_issue():
    model = {
        "physics": ["Electrostatics"],
        "solutions": ["sol1"],
        "problems": [],
    }
    section = model_validator._validate_boundaries(model, "electrostatics")
    issue_codes = {item["code"] for item in section["issues"]}
    warning_codes = {item["code"] for item in section["warnings"]}
    assert "missing_electric_excitation" not in issue_codes
    assert "electric_excitation_not_detected" in warning_codes


def test_solid_mechanics_missing_constraint_is_issue_even_without_load():
    model = {
        "physics": ["solid"],
        "features": ["Free"],
    }
    section = model_validator._validate_boundaries(model, "solid_mechanics")
    codes = {item["code"] for item in section["issues"]}
    assert "solid_missing_displacement_constraint" in codes


def test_magnetic_fields_requires_current_excitation():
    model = {
        "physics": ["mf"],
        "features": ["FreeSpace MagneticInsulation"],
    }
    section = model_validator._validate_boundaries(model, "magnetic_fields")
    codes = {item["code"] for item in section["issues"]}
    assert "missing_magnetic_current_excitation" in codes


def test_workflow_validator_missing_steps():
    model = {"components": ["comp1"], "geometries": []}
    section = model_validator._validate_workflow(model)
    codes = {item["code"] for item in section["issues"]}
    assert "missing_geometries" in codes
    assert "missing_materials" in codes
