from comsol_agent_mcp.workflows import manager


def test_workflow_templates_include_core_physics():
    result = manager.workflow_list_templates()
    names = {item["name"] for item in result["templates"]}
    assert {"general", "electrostatics", "heat_transfer", "fluid_flow", "solid_mechanics"} <= names


def test_workflow_start_and_next_step():
    started = manager.workflow_start("electrostatics", "capacitance model")
    assert started["success"] is True
    next_step = manager.workflow_next_step()
    assert next_step["success"] is True
    assert next_step["step"] == "requirements"
    assert "rag_search" in next_step["recommended_tools"]


def test_workflow_question_guidance_uses_new_tools():
    manager.workflow_start("electrostatics", "capacitance model")
    next_step = manager.workflow_next_step("add electrostatic ground boundary")
    assert next_step["success"] is True
    assert "boundary_add_preset" in next_step["recommended_tools"]
    assert "tool_argument_drafts" in next_step
