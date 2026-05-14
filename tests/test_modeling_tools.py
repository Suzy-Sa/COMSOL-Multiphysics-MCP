from comsol_agent_mcp.tools import boundary, geometry, materials, mesh, physics, plot, results, selection, study, templates


def test_geometry_tools_without_model_return_clear_error():
    result = geometry.geometry_create()
    assert result["success"] is False
    assert "Model not found" in result["error"]


def test_geometry_input_validation_runs_before_model_lookup():
    result = geometry.geometry_add_block(position=("0", "0"), size=("1", "1", "1"))
    assert result["success"] is False
    assert "3 values" in result["error"]


def test_material_common_unknown_lists_available():
    result = materials.material_create_common("unobtainium")
    assert result["success"] is False
    assert "available" in result
    assert "copper" in result["available"]


def test_physics_catalog_contains_core_helpers():
    result = physics.physics_get_available()
    assert result["success"] is True
    assert {"electrostatics", "heat_transfer", "laminar_flow", "solid_mechanics", "magnetic_fields"} <= set(result["physics"])


def test_boundary_presets_include_core_physics():
    result = boundary.boundary_get_presets()
    assert result["success"] is True
    assert {"electrostatics_ground", "heat_flux", "flow_inlet", "solid_fixed"} <= set(result["presets"])


def test_boundary_requires_selection_before_model_lookup():
    result = boundary.boundary_add_condition("es", "Ground", [])
    assert result["success"] is False
    assert "boundaries" in result["error"]


def test_boundary_accepts_named_selection_path_before_model_lookup():
    result = boundary.boundary_add_condition("es", "Ground", named_selection="sel_ground")
    assert result["success"] is False
    assert "Model not found" in result["error"]


def test_selection_tools_validate_inputs_before_model_lookup():
    explicit = selection.selection_create_explicit(entities=[])
    assert explicit["success"] is False
    assert "entities" in explicit["error"]
    cylinder = selection.selection_create_cylinder(axis="bad")
    assert cylinder["success"] is False
    assert "axis" in cylinder["error"]


def test_mesh_tools_without_model_return_clear_error():
    result = mesh.mesh_create()
    assert result["success"] is False
    assert "Model not found" in result["error"]


def test_study_tools_without_model_return_clear_error():
    result = study.study_create_stationary()
    assert result["success"] is False
    assert "Model not found" in result["error"]


def test_plot_tools_validate_dimensions_before_export():
    result = plot.plot_export_image(width=0)
    assert result["success"] is False
    assert "width" in result["error"]


def test_plot_list_without_model_return_clear_error():
    result = plot.plot_list()
    assert result["success"] is False
    assert "Model not found" in result["error"]


def test_results_registry_contains_electrostatic_energy_capacitance():
    result = results.results_list_valid_expressions("electrostatics")
    expressions = {item["expression"] for item in result["expressions"]}
    assert "es.intWe" in expressions
    assert "2*es.intWe/V0^2" in expressions


def test_results_operator_input_validation_before_model_lookup():
    result = results.results_create_max_operator(entity_dimension=9)
    assert result["success"] is False
    assert "entity_dimension" in result["error"]


def test_results_probe_empty_expression_fails_clearly():
    result = results.results_probe_expression("")
    assert result["success"] is False
    assert "expression" in result["error"]


def test_template_catalog_includes_core_canonical_models():
    result = templates.template_list_models()
    assert result["success"] is True
    assert {"electrostatic_disk_capacitor", "steady_heat_block", "laminar_channel", "fixed_beam", "square_spiral_inductor_air_dc"} <= set(result["templates"])


def test_template_build_requires_active_mph_session():
    result = templates.template_build_model("electrostatic_disk_capacitor")
    assert result["success"] is False
    assert "mph_start" in result["error"]


def test_square_spiral_template_requires_active_mph_session():
    result = templates.template_build_model("square_spiral_inductor_air_dc")
    assert result["success"] is False
    assert "mph_start" in result["error"]


def test_square_spiral_segments_are_registered():
    segments = templates._square_spiral_segments()
    assert len(segments) == 10
    assert segments[0]["tag"] == "seg1_top"
    assert all("pos" in segment and "size" in segment for segment in segments)


def test_template_build_unknown_lists_available():
    result = templates.template_build_model("unknown")
    assert result["success"] is False
    assert "available" in result
