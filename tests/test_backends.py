from comsol_agent_mcp.backends import gui_backend, mph_backend
from comsol_agent_mcp.state import get_default_backend, set_default_backend


def test_backend_default_validation():
    current = get_default_backend()
    bad = set_default_backend("bad")
    assert bad["success"] is False
    assert get_default_backend() == current
    good = set_default_backend("mph")
    assert good["success"] is True


def test_mph_status_disconnected_shape():
    status = mph_backend.mph_status()
    assert "connected" in status
    assert "available" in status


def test_model_list_without_session():
    result = mph_backend.model_list()
    assert result["success"] is True
    assert result["connected"] is False


def test_param_set_validates_name_without_model():
    result = mph_backend.param_set("bad-name", "1")
    assert result["success"] is False
    assert "identifier" in result["error"]


def test_gui_status_without_raising():
    status = gui_backend.status()
    assert "success" in status

