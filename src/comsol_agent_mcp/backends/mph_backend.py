"""Structured COMSOL automation backend using the mph package."""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any, Optional, Sequence, Union

from ..config import MODELS_DIR

try:
    import mph  # type: ignore
except ModuleNotFoundError:  # pragma: no cover - tested via monkeypatchable state
    mph = None  # type: ignore


def _missing_message() -> str:
    return "Python package 'mph' is not installed in this environment."


def is_available() -> bool:
    return mph is not None


def _safe_call(obj: Any, method: str, default: Any = None, *args: Any, **kwargs: Any) -> Any:
    try:
        func = getattr(obj, method)
        return func(*args, **kwargs)
    except Exception:
        return default


def _to_jsonable(value: Any) -> Any:
    if hasattr(value, "tolist"):
        value = value.tolist()
    if isinstance(value, dict):
        return {str(k): _to_jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_to_jsonable(v) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    try:
        return float(value)
    except Exception:
        return str(value)


def _model_name(model: Any) -> str:
    name = _safe_call(model, "name")
    return str(name or "model")


def _model_file(model: Any) -> Optional[str]:
    value = _safe_call(model, "file")
    return str(value) if value else None


def _sanitize_name(value: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9_.-]+", "_", value.strip())
    return clean[:80] or "model"


def _version_path(model_name: str) -> Path:
    base = _sanitize_name(Path(model_name).stem or model_name)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    directory = MODELS_DIR / base
    directory.mkdir(parents=True, exist_ok=True)
    return directory / f"{base}_{stamp}.mph"


def _latest_path(model_name: str) -> Path:
    base = _sanitize_name(Path(model_name).stem or model_name)
    directory = MODELS_DIR / base
    directory.mkdir(parents=True, exist_ok=True)
    return directory / f"{base}_latest.mph"


class MphSession:
    """Singleton session manager for mph."""

    _instance: Optional["MphSession"] = None

    def __new__(cls) -> "MphSession":
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance.client = None
            cls._instance.models = {}
            cls._instance.current_model = None
        return cls._instance

    def start(self, cores: Optional[int] = None, version: Optional[str] = None) -> dict:
        if mph is None:
            return {"success": False, "error": _missing_message()}
        if self.client is not None:
            return self.clear_models("Existing mph client kept alive and models cleared.")
        try:
            self.client = mph.Client(cores=cores, version=version)
            return {
                "success": True,
                "version": getattr(self.client, "version", None),
                "cores": getattr(self.client, "cores", None),
                "standalone": getattr(self.client, "standalone", None),
            }
        except Exception as exc:
            return {"success": False, "error": f"Failed to start mph client: {exc}"}

    def connect(self, port: int, host: str = "localhost") -> dict:
        if mph is None:
            return {"success": False, "error": _missing_message()}
        if self.client is not None:
            return {"success": False, "error": "mph client already exists. Disconnect or clear first."}
        try:
            self.client = mph.Client(port=port, host=host)
            return {"success": True, "host": host, "port": port, "version": getattr(self.client, "version", None)}
        except Exception as exc:
            return {"success": False, "error": f"Failed to connect mph client: {exc}"}

    def clear_models(self, message: str = "Session cleared.") -> dict:
        if self.client is None:
            self.models.clear()
            self.current_model = None
            return {"success": True, "message": "No active mph client."}
        try:
            self.client.clear()
        except Exception as exc:
            message = f"{message} Client clear reported: {exc}"
        self.models.clear()
        self.current_model = None
        return {"success": True, "message": message}

    def disconnect(self) -> dict:
        return self.clear_models("Session cleared; mph client kept alive for reuse.")

    def status(self) -> dict:
        if self.client is None:
            return {"connected": False, "available": is_available(), "message": "No active mph session."}
        models = []
        for name, model in self.models.items():
            models.append({"name": name, "is_current": name == self.current_model, "file": _model_file(model)})
        return {
            "connected": True,
            "available": is_available(),
            "version": getattr(self.client, "version", None),
            "cores": getattr(self.client, "cores", None),
            "standalone": getattr(self.client, "standalone", None),
            "models": models,
            "current_model": self.current_model,
        }

    def add_model(self, model: Any, set_current: bool = True) -> str:
        name = _model_name(model)
        self.models[name] = model
        if set_current or self.current_model is None:
            self.current_model = name
        return name

    def get_model(self, model_name: Optional[str] = None) -> Any:
        name = model_name or self.current_model
        if name is None:
            return None
        return self.models.get(name)


session = MphSession()


def mph_start(cores: Optional[int] = None, version: Optional[str] = None) -> dict:
    return session.start(cores=cores, version=version)


def mph_connect(port: int, host: str = "localhost") -> dict:
    return session.connect(port=port, host=host)


def mph_status() -> dict:
    return session.status()


def mph_disconnect() -> dict:
    return session.disconnect()


def model_create(name: Optional[str] = None) -> dict:
    if session.client is None:
        return {"success": False, "error": "No active mph session. Start with mph_start first."}
    try:
        model = session.client.create(name)
        model_name = session.add_model(model)
        return {"success": True, "model": {"name": model_name, "is_current": True}}
    except Exception as exc:
        return {"success": False, "error": f"Failed to create model: {exc}"}


def model_load(file_path: str) -> dict:
    if session.client is None:
        return {"success": False, "error": "No active mph session. Start with mph_start first."}
    path = Path(file_path)
    if not path.exists():
        return {"success": False, "error": f"File not found: {file_path}"}
    if path.suffix.lower() != ".mph":
        return {"success": False, "error": f"File must be a .mph model: {file_path}"}
    try:
        model = session.client.load(str(path.resolve()))
        name = session.add_model(model)
        return {"success": True, "model": {"name": name, "file": str(path.resolve()), "is_current": True}}
    except Exception as exc:
        return {"success": False, "error": f"Failed to load model: {exc}"}


def model_save(file_path: Optional[str] = None, model_name: Optional[str] = None) -> dict:
    model = session.get_model(model_name)
    if model is None:
        return {"success": False, "error": f"Model not found: {model_name or 'current model'}"}
    try:
        model.save(path=file_path)
        return {"success": True, "model": _model_name(model), "saved_to": file_path or _model_file(model)}
    except TypeError:
        try:
            if file_path:
                model.save(file_path)
            else:
                model.save()
            return {"success": True, "model": _model_name(model), "saved_to": file_path or _model_file(model)}
        except Exception as exc:
            return {"success": False, "error": f"Failed to save model: {exc}"}
    except Exception as exc:
        return {"success": False, "error": f"Failed to save model: {exc}"}


def model_save_version(description: Optional[str] = None, model_name: Optional[str] = None) -> dict:
    model = session.get_model(model_name)
    if model is None:
        return {"success": False, "error": f"Model not found: {model_name or 'current model'}"}
    name = _model_name(model)
    version_path = _version_path(name)
    latest_path = _latest_path(name)
    first = model_save(str(version_path), model_name=model_name)
    if not first.get("success"):
        return first
    latest = model_save(str(latest_path), model_name=model_name)
    return {
        "success": bool(latest.get("success")),
        "model": name,
        "version_path": str(version_path),
        "latest_path": str(latest_path),
        "description": description,
        "latest_save": latest,
    }


def model_list() -> dict:
    return {
        "success": True,
        "connected": session.client is not None,
        "models": [
            {"name": name, "is_current": name == session.current_model, "file": _model_file(model)}
            for name, model in session.models.items()
        ],
        "count": len(session.models),
        "current_model": session.current_model,
    }


def model_inspect(model_name: Optional[str] = None) -> dict:
    model = session.get_model(model_name)
    if model is None:
        return {"success": False, "error": f"Model not found: {model_name or 'current model'}"}
    sections = [
        "parameters",
        "functions",
        "components",
        "geometries",
        "selections",
        "physics",
        "multiphysics",
        "materials",
        "meshes",
        "studies",
        "solutions",
        "datasets",
        "plots",
        "exports",
        "modules",
        "problems",
    ]
    info = {"name": _model_name(model), "file": _model_file(model), "comsol_version": _safe_call(model, "version")}
    for section in sections:
        info[section] = _to_jsonable(_safe_call(model, section, default=[]))
    return {"success": True, "model": info}


def param_set(name: str, value: str, description: Optional[str] = None, model_name: Optional[str] = None) -> dict:
    if not re.match(r"^[A-Za-z_]\w*$", name or ""):
        return {"success": False, "error": "Parameter name must be a valid identifier."}
    model = session.get_model(model_name)
    if model is None:
        return {"success": False, "error": f"Model not found: {model_name or 'current model'}"}
    try:
        model.parameter(name, value)
        if description:
            model.description(name, description)
        return {"success": True, "parameter": name, "value": value, "description": description}
    except Exception as exc:
        return {"success": False, "error": f"Failed to set parameter: {exc}"}


def param_get(name: str, evaluate: bool = False, model_name: Optional[str] = None) -> dict:
    model = session.get_model(model_name)
    if model is None:
        return {"success": False, "error": f"Model not found: {model_name or 'current model'}"}
    try:
        return {
            "success": True,
            "parameter": name,
            "value": _to_jsonable(model.parameter(name, evaluate=evaluate)),
            "description": _safe_call(model, "description", "", name),
            "evaluated": evaluate,
        }
    except Exception as exc:
        return {"success": False, "error": f"Failed to get parameter: {exc}"}


def param_list(evaluate: bool = False, model_name: Optional[str] = None) -> dict:
    model = session.get_model(model_name)
    if model is None:
        return {"success": False, "error": f"Model not found: {model_name or 'current model'}"}
    try:
        params = model.parameters(evaluate=evaluate) or {}
        descriptions = _safe_call(model, "descriptions", default={}) or {}
        values = [
            {"name": name, "value": _to_jsonable(value), "description": descriptions.get(name, "")}
            for name, value in params.items()
        ]
        return {"success": True, "parameters": values, "count": len(values), "evaluated": evaluate}
    except Exception as exc:
        return {"success": False, "error": f"Failed to list parameters: {exc}"}


def param_remove(name: str, model_name: Optional[str] = None) -> dict:
    model = session.get_model(model_name)
    if model is None:
        return {"success": False, "error": f"Model not found: {model_name or 'current model'}"}
    try:
        model.java.param().remove(name)
        return {"success": True, "removed": name}
    except Exception as exc:
        return {"success": False, "error": f"Failed to remove parameter through Java API: {exc}"}


def results_evaluate(
    expression: Union[str, Sequence[str]],
    unit: Optional[str] = None,
    dataset: Optional[str] = None,
    model_name: Optional[str] = None,
) -> dict:
    model = session.get_model(model_name)
    if model is None:
        return {"success": False, "error": f"Model not found: {model_name or 'current model'}"}
    try:
        result = model.evaluate(expression, unit=unit, dataset=dataset)
        return {
            "success": True,
            "expression": expression,
            "unit": unit,
            "dataset": dataset,
            "value": _to_jsonable(result),
            "shape": _to_jsonable(getattr(result, "shape", None)),
        }
    except Exception as exc:
        return {"success": False, "error": f"Failed to evaluate expression: {exc}"}


def results_global_evaluate(
    expression: str,
    unit: Optional[str] = None,
    dataset: Optional[str] = None,
    model_name: Optional[str] = None,
) -> dict:
    result = results_evaluate(expression, unit=unit, dataset=dataset, model_name=model_name)
    if not result.get("success"):
        return result
    value = result.get("value")
    while isinstance(value, list) and value:
        value = value[0]
    result["value"] = value
    return result


def results_plots_list(model_name: Optional[str] = None) -> dict:
    model = session.get_model(model_name)
    if model is None:
        return {"success": False, "error": f"Model not found: {model_name or 'current model'}"}
    try:
        plots = model.plots()
        return {"success": True, "plots": plots, "count": len(plots)}
    except Exception as exc:
        return {"success": False, "error": f"Failed to list plots: {exc}"}


def results_export_image(node_name: Optional[str] = None, file_path: Optional[str] = None, model_name: Optional[str] = None) -> dict:
    model = session.get_model(model_name)
    if model is None:
        return {"success": False, "error": f"Model not found: {model_name or 'current model'}"}
    try:
        model.export(node_name, file_path)
        return {"success": True, "node": node_name, "file": file_path}
    except Exception as exc:
        return {"success": False, "error": f"Failed to export image: {exc}"}

