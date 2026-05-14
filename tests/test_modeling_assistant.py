from comsol_agent_mcp.assistants import modeling_assistant
from comsol_agent_mcp.knowledge import retriever
from comsol_agent_mcp.workflows import manager


def _disable_rag(monkeypatch):
    monkeypatch.setattr(retriever, "rag_status", lambda: {"success": True, "vector_store": {"count": 0}})


def test_electrostatics_question_analysis():
    result = modeling_assistant.analyze_question(
        "How do I set a terminal and ground boundary for capacitance results in electrostatics?"
    )
    assert result["success"] is True
    assert result["physics_type"] == "electrostatics"
    assert result["workflow_stage"] in {"boundaries", "results"}
    assert "ACDC_Module" in result["pdf_modules"]


def test_heat_terms_extract_from_fallback_context(monkeypatch):
    _disable_rag(monkeypatch)
    result = modeling_assistant.rag_context(
        "Set HeatFluxBoundary and TemperatureBoundary with q0 and T0 for a heat transfer model",
        n_results=3,
    )
    assert result["success"] is True
    assert result["analysis"]["physics_type"] == "heat_transfer"
    assert "HeatFluxBoundary" in result["extracted_boundary_conditions"]
    assert "TemperatureBoundary" in result["extracted_boundary_conditions"]
    assert "q0" in result["extracted_api_or_properties"]
    assert "T0" in result["extracted_api_or_properties"]


def test_fluid_terms_extract_from_fallback_context(monkeypatch):
    _disable_rag(monkeypatch)
    result = modeling_assistant.rag_context(
        "Configure laminar flow InletBoundary and OutletBoundary using U0 velocity and p0 pressure"
    )
    assert result["analysis"]["physics_type"] == "fluid_flow"
    assert "InletBoundary" in result["extracted_boundary_conditions"]
    assert "OutletBoundary" in result["extracted_boundary_conditions"]
    assert "U0" in result["extracted_api_or_properties"]
    assert "p0" in result["extracted_api_or_properties"]


def test_solid_terms_extract_from_fallback_context(monkeypatch):
    _disable_rag(monkeypatch)
    result = modeling_assistant.rag_context(
        "Solid mechanics fixed constraint, BoundaryLoad, and solid.mises stress result"
    )
    assert result["analysis"]["physics_type"] == "solid_mechanics"
    assert "Fixed" in result["extracted_boundary_conditions"]
    assert "BoundaryLoad" in result["extracted_boundary_conditions"]
    assert "solid.mises" in result["extracted_result_expressions"]


def test_modeling_assist_without_rag_index_does_not_fail(monkeypatch):
    _disable_rag(monkeypatch)
    result = modeling_assistant.assist("What boundary condition should I use for voltage capacitance?")
    assert result["success"] is True
    assert "recommended_tools" in result
    assert result["needs_user_confirmation"] is True
    assert "rag_context" in result


def test_modeling_recommend_boundary_tool_draft(monkeypatch):
    _disable_rag(monkeypatch)
    result = modeling_assistant.recommend_tools("electrostatic ground boundary for capacitor")
    assert result["success"] is True
    assert "boundary_add_preset" in result["recommended_tools"]
    assert result["tool_argument_drafts"]["boundary_add_preset"]["preset_name"] == "electrostatics_ground"


def test_workflow_next_step_accepts_optional_question(monkeypatch):
    _disable_rag(monkeypatch)
    manager.workflow_start("electrostatics", "capacitance model")
    result = manager.workflow_next_step(question="Need terminal boundary and es.normE result")
    assert result["success"] is True
    assert "question_guidance" in result
    assert "rag_queries" in result
