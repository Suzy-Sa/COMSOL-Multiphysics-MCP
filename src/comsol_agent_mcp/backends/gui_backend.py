"""Windows GUI backend for COMSOL Desktop inspection and Java Shell fallback."""

from __future__ import annotations

import json
import re
import subprocess
import time
from pathlib import Path
from typing import Any, Optional

from .. import config

try:
    import pyperclip
except ModuleNotFoundError:  # pragma: no cover
    pyperclip = None

try:
    import psutil
except ModuleNotFoundError:  # pragma: no cover
    psutil = None

try:
    import pythoncom
    import win32gui
    import win32process
except ModuleNotFoundError:  # pragma: no cover
    pythoncom = None
    win32gui = None
    win32process = None

try:
    from pywinauto import Application, Desktop, keyboard, timings
except ModuleNotFoundError:  # pragma: no cover
    Application = None
    Desktop = None
    keyboard = None
    timings = None


def missing_dependencies() -> list[str]:
    missing = []
    if pyperclip is None:
        missing.append("pyperclip")
    if psutil is None:
        missing.append("psutil")
    if pythoncom is None or win32gui is None or win32process is None:
        missing.append("pywin32")
    if Application is None or Desktop is None or keyboard is None or timings is None:
        missing.append("pywinauto")
    return missing


def is_available() -> bool:
    return not missing_dependencies()


def _ensure_ready() -> None:
    missing = missing_dependencies()
    if missing:
        raise RuntimeError("Missing GUI dependencies: " + ", ".join(missing))


def _matches(pattern: str, text: str) -> bool:
    if not pattern:
        return True
    try:
        return re.search(pattern, text or "", re.IGNORECASE) is not None
    except re.error:
        return pattern.lower() in (text or "").lower()


def _enum_visible_windows() -> list[dict[str, Any]]:
    _ensure_ready()
    windows: list[dict[str, Any]] = []

    def callback(hwnd: int, _extra: Any) -> bool:
        if not win32gui.IsWindowVisible(hwnd):
            return True
        title = win32gui.GetWindowText(hwnd) or ""
        try:
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
        except Exception:
            pid = None
        windows.append({"hwnd": hwnd, "pid": pid, "title": title})
        return True

    try:
        win32gui.EnumWindows(callback, None)
    except Exception as exc:
        windows.extend(_enum_windows_with_pywinauto(exc))
    return windows


def _enum_windows_with_pywinauto(reason: Exception) -> list[dict[str, Any]]:
    windows: list[dict[str, Any]] = []
    try:
        desktop = Desktop(backend="uia")
        for window in desktop.windows():
            try:
                hwnd = int(window.handle)
            except Exception:
                hwnd = None
            try:
                pid = window.process_id()
            except Exception:
                pid = None
            windows.append({"hwnd": hwnd, "pid": pid, "title": _control_text(window), "enum_fallback": str(reason)})
    except Exception:
        pass
    return windows


def _process_name(pid: Optional[int]) -> Optional[str]:
    if pid is None or psutil is None:
        return None
    try:
        return psutil.Process(pid).name()
    except Exception:
        return None


def _find_comsol_processes() -> list[dict[str, Any]]:
    _ensure_ready()
    found: list[dict[str, Any]] = []
    for proc in psutil.process_iter(["pid", "name", "exe"]):
        try:
            name = proc.info.get("name") or ""
            if name.lower() in config.COMSOL_PROCESS_NAMES:
                found.append({"pid": proc.info.get("pid"), "name": name, "path": proc.info.get("exe")})
        except Exception:
            continue
    return found


def _is_main_window(window: dict[str, Any]) -> bool:
    return "COMSOL Multiphysics" in (window.get("title") or "")


def _sort_key(window: dict[str, Any]) -> tuple[int, str]:
    title = window.get("title") or ""
    if "COMSOL Multiphysics" in title:
        return (0, title)
    if title and title not in {"ActiproWindowChromeShadow", "错误", "Error"}:
        return (1, title)
    return (2, title)


def _find_comsol_windows() -> list[dict[str, Any]]:
    processes = _find_comsol_processes()
    pids = {p["pid"] for p in processes if p.get("pid") is not None}
    windows = []
    for window in _enum_visible_windows():
        title = window.get("title") or ""
        if window.get("pid") in pids or _matches(config.WINDOW_TITLE_PATTERN, title):
            item = dict(window)
            item["process_name"] = _process_name(item.get("pid"))
            windows.append(item)
    windows.sort(key=_sort_key)
    return windows[: config.GUI_WINDOW_LIST_LIMIT]


def _desktop():
    _ensure_ready()
    pythoncom.CoInitialize()
    timings.Timings.after_clickinput_wait = 0.2
    timings.Timings.window_find_timeout = config.GUI_TIMEOUT_SEC
    return Desktop(backend="uia")


def _control_text(control: Any) -> str:
    for getter in (lambda: control.window_text(), lambda: control.element_info.name):
        try:
            text = getter()
            if text:
                return str(text)
        except Exception:
            pass
    return ""


def _walk_children_limited(root: Any, limit: Optional[int] = None, timeout_sec: Optional[float] = None):
    limit = config.GUI_DESCENDANT_LIMIT if limit is None else limit
    timeout_sec = config.GUI_SHELL_SCAN_TIMEOUT_SEC if timeout_sec is None else timeout_sec
    deadline = time.monotonic() + timeout_sec
    stack = [root]
    seen = 0
    while stack and seen < limit and time.monotonic() < deadline:
        control = stack.pop()
        seen += 1
        yield control
        try:
            children = control.children()
        except Exception:
            children = []
        stack.extend(reversed(children))


def _connect_top_window(hwnd: Optional[int] = None):
    _ensure_ready()
    pythoncom.CoInitialize()
    if hwnd:
        app = Application(backend="uia").connect(handle=hwnd, timeout=config.GUI_TIMEOUT_SEC)
        return app.window(handle=hwnd)
    windows = _find_comsol_windows()
    if not windows:
        raise RuntimeError("No visible COMSOL Desktop window was found.")
    selected = next((window for window in windows if _is_main_window(window)), windows[0])
    try:
        app = Application(backend="uia").connect(process=selected["pid"], timeout=config.GUI_TIMEOUT_SEC)
        return app.top_window()
    except Exception:
        app = Application(backend="uia").connect(handle=selected["hwnd"], timeout=config.GUI_TIMEOUT_SEC)
        return app.window(handle=selected["hwnd"])


def _focus_control(control: Any) -> None:
    try:
        control.set_focus()
    except Exception:
        try:
            control.click_input()
        except Exception:
            pass
    time.sleep(0.2)


def _has_edit_like_descendant(root: Any) -> bool:
    for control in _walk_children_limited(root, limit=250, timeout_sec=2):
        try:
            ctype = control.element_info.control_type
        except Exception:
            ctype = ""
        if ctype in {"Edit", "Document"}:
            return True
    return False


def _nearest_shell_container(control: Any):
    current = control
    fallback = control
    for _ in range(8):
        if current is None:
            break
        fallback = current
        if _has_edit_like_descendant(current):
            return current
        try:
            current = current.parent()
        except Exception:
            break
    return fallback


def _find_java_shell_window():
    desktop = _desktop()
    for window in desktop.windows():
        title = _control_text(window)
        if title and _matches(config.JAVA_SHELL_TITLE_PATTERN, title):
            return window
    for window in _find_comsol_windows():
        if not _is_main_window(window):
            continue
        try:
            top = _connect_top_window(window.get("hwnd"))
        except Exception:
            continue
        for child in _walk_children_limited(top):
            title = _control_text(child)
            if title and _matches(config.JAVA_SHELL_TITLE_PATTERN, title):
                return _nearest_shell_container(child)
    return None


def _find_edit_like_descendants(root: Any) -> list[Any]:
    controls = []
    for control in _walk_children_limited(root, limit=500, timeout_sec=3):
        try:
            ctype = control.element_info.control_type
            name = control.element_info.name or ""
        except Exception:
            ctype = ""
            name = ""
        if ctype in {"Edit", "Document"} or "input" in name.lower() or "command" in name.lower():
            controls.append(control)
    return controls


def _find_shell_input(shell: Any):
    edit_controls = _find_edit_like_descendants(shell)
    if not edit_controls:
        raise RuntimeError("Java Shell was found, but no editable input control was detected.")
    return edit_controls[-1]


def _validate_java_shell_code(code: str, allow_non_model_code: bool) -> list[str]:
    if not code or not code.strip():
        raise ValueError("Java Shell code is empty.")
    executable_lines = [line.strip() for line in code.splitlines() if line.strip() and not line.strip().startswith("//")]
    if not executable_lines:
        raise ValueError("Java Shell code contains no executable lines.")
    if allow_non_model_code:
        return executable_lines
    bad_lines = [line for line in executable_lines if line not in {";", "{", "}"} and not line.startswith("model.")]
    if bad_lines:
        raise ValueError(
            "Rejected Java Shell code because allow_non_model_code=false and these lines do not start with model.: "
            + "; ".join(bad_lines[:5])
        )
    return executable_lines


def _execute_in_shell(code: str, timeout_sec: float) -> dict:
    shell = _find_java_shell_window()
    if shell is None:
        raise RuntimeError("Could not find COMSOL Java Shell. Open Home > Windows > Java Shell, then retry.")
    _focus_control(shell)
    input_control = _find_shell_input(shell)
    _focus_control(input_control)
    previous_clipboard = None
    try:
        previous_clipboard = pyperclip.paste()
    except Exception:
        pass
    try:
        pyperclip.copy(code)
        keyboard.send_keys("^a", pause=0.05)
        keyboard.send_keys("^v", pause=0.05)
        time.sleep(0.2)
        keyboard.send_keys("^{ENTER}", pause=0.05)
        time.sleep(min(max(float(timeout_sec), 0.5), 5.0))
    finally:
        if previous_clipboard is not None:
            try:
                pyperclip.copy(previous_clipboard)
            except Exception:
                pass
    return {
        "submitted": True,
        "java_shell_found": True,
        "note": "Command submitted to COMSOL Java Shell. Check GUI/Java Shell output for runtime errors.",
    }


def _safe_filename_part(value: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9_.-]+", "_", value.strip())
    return clean[:80] or "comsol"


def _screenshot_path(prefix: str) -> Path:
    config.SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    return config.SCREENSHOT_DIR / f"{_safe_filename_part(prefix)}_{stamp}.png"


def _capture_control(control: Any, prefix: str) -> dict:
    _focus_control(control)
    image = control.capture_as_image()
    output_path = _screenshot_path(prefix)
    image.save(output_path)
    rect = control.rectangle()
    return {
        "success": True,
        "path": str(output_path),
        "rect": {"left": rect.left, "top": rect.top, "right": rect.right, "bottom": rect.bottom},
        "width": rect.width(),
        "height": rect.height(),
    }


def _find_graphics_control():
    top = _connect_top_window()
    best = None
    best_area = 0
    for control in _walk_children_limited(top, limit=1800, timeout_sec=12):
        name = _control_text(control)
        try:
            ctype = control.element_info.control_type
            rect = control.rectangle()
        except Exception:
            continue
        if name and _matches(r"^(图形|Graphics)$", name):
            return control
        if ctype in {"Pane", "Custom"}:
            area = max(rect.width(), 0) * max(rect.height(), 0)
            if area > best_area and rect.width() > 300 and rect.height() > 250:
                best = control
                best_area = area
    return best


def status() -> dict:
    missing = missing_dependencies()
    if missing:
        return {
            "success": False,
            "available": False,
            "missing_dependencies": missing,
            "process_found": False,
            "window_found": False,
            "java_shell_detected": False,
        }
    processes = []
    windows = []
    shell_detected = False
    errors = {}
    try:
        processes = _find_comsol_processes()
        windows = _find_comsol_windows()
    except Exception as exc:
        errors["window_error"] = str(exc)
    try:
        shell_detected = _find_java_shell_window() is not None
    except Exception as exc:
        errors["java_shell_error"] = str(exc)
    return {
        "success": True,
        "available": True,
        "comsol_processes": processes,
        "comsol_windows": windows,
        "process_found": bool(processes),
        "window_found": bool(windows),
        "main_window_found": any(_is_main_window(window) for window in windows),
        "java_shell_detected": shell_detected,
        "errors": errors,
    }


def ensure_java_shell() -> dict:
    try:
        shell = _find_java_shell_window()
        if shell is not None:
            _focus_control(shell)
            return {"success": True, "java_shell_detected": True, "title": _control_text(shell)}
        return {
            "success": False,
            "java_shell_detected": False,
            "manual_action": "Open COMSOL Desktop > Home > Windows > Java Shell, then retry.",
        }
    except Exception as exc:
        return {"success": False, "error": str(exc)}


def execute_java_shell(code: str, allow_non_model_code: bool = False, timeout_sec: float = 30) -> dict:
    try:
        executable_lines = _validate_java_shell_code(code, allow_non_model_code)
        result = _execute_in_shell(code, timeout_sec)
        result.update(
            {
                "success": True,
                "line_count": len(code.splitlines()),
                "executable_line_count": len(executable_lines),
                "allow_non_model_code": allow_non_model_code,
            }
        )
        return result
    except Exception as exc:
        return {"success": False, "error": str(exc)}


def capture_window() -> dict:
    try:
        top = _connect_top_window()
        result = _capture_control(top, "comsol_window")
        result["target"] = "main_window"
        result["title"] = _control_text(top)
        return result
    except Exception as exc:
        return {"success": False, "error": str(exc)}


def capture_graphics_panel() -> dict:
    try:
        graphics = _find_graphics_control()
        if graphics is None:
            return {"success": False, "error": "Could not locate the COMSOL graphics panel."}
        result = _capture_control(graphics, "comsol_graphics")
        result["target"] = "graphics_panel"
        result["title"] = _control_text(graphics)
        return result
    except Exception as exc:
        return {"success": False, "error": str(exc)}


def java_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _candidate_desktop_executables() -> list[Path]:
    candidates: list[Path] = []
    if config.COMSOL_DESKTOP_EXECUTABLE:
        candidates.append(Path(config.COMSOL_DESKTOP_EXECUTABLE))
    for root in [
        Path(r"C:\Program Files\COMSOL"),
        Path(r"C:\Program Files (x86)\COMSOL"),
    ]:
        if root.exists():
            candidates.extend(root.rglob("Multiphysics/bin/win64/comsol.exe"))
            candidates.extend(root.rglob("bin/win64/comsol.exe"))
    seen = set()
    unique = []
    for path in candidates:
        resolved = str(path)
        if resolved not in seen and path.exists():
            unique.append(path)
            seen.add(resolved)
    return unique


def _split_args(value: str) -> list[str]:
    return [part for part in re.split(r"\s+", value.strip()) if part]


def open_model(file_path: str, wait_for_window: bool = True, timeout_sec: Optional[float] = None) -> dict:
    """Start COMSOL Desktop with a model file and wait for a visible window when possible."""
    path = Path(file_path)
    if not path.exists():
        return {"success": False, "error": f"Model file not found: {file_path}"}
    executable = _candidate_desktop_executables()
    if not executable:
        return {
            "success": False,
            "error": "Could not locate COMSOL Desktop executable.",
            "config_hint": "Set COMSOL_DESKTOP_EXECUTABLE in env.local.",
        }
    exe = executable[0]
    workdir = Path(config.COMSOL_DESKTOP_WORKDIR) if config.COMSOL_DESKTOP_WORKDIR else exe.parents[2]
    args = _split_args(config.COMSOL_DESKTOP_ARGS) + [str(path.resolve())]
    try:
        proc = subprocess.Popen([str(exe), *args], cwd=str(workdir))
    except Exception as exc:
        return {"success": False, "error": f"Failed to start COMSOL Desktop: {exc}", "executable": str(exe), "arguments": args}
    result = {
        "success": True,
        "started": True,
        "pid": proc.pid,
        "executable": str(exe),
        "working_directory": str(workdir),
        "arguments": args,
        "file_path": str(path.resolve()),
    }
    if not wait_for_window:
        return result
    deadline = time.monotonic() + float(timeout_sec or config.COMSOL_GUI_OPEN_WAIT_SEC)
    last_status = {}
    while time.monotonic() < deadline:
        time.sleep(3)
        last_status = status()
        if last_status.get("main_window_found"):
            result["window_found"] = True
            result["main_window_found"] = True
            result["status"] = last_status
            return result
        if last_status.get("window_found"):
            result["window_found"] = True
            result["main_window_found"] = False
            result["status"] = last_status
    result["window_found"] = False
    result["main_window_found"] = False
    result["status"] = last_status
    result["warning"] = "COMSOL process started, but no visible Desktop window was detected before timeout."
    return result


def diagnose() -> dict:
    """Return GUI dependency, process, window, launcher, and recent log diagnostics."""
    diagnostics = status()
    diagnostics["desktop_executable_candidates"] = [str(path) for path in _candidate_desktop_executables()]
    diagnostics["configured_desktop_executable"] = config.COMSOL_DESKTOP_EXECUTABLE or None
    diagnostics["configured_desktop_args"] = config.COMSOL_DESKTOP_ARGS
    diagnostics["recent_logs"] = _recent_comsol_logs()
    return diagnostics


def _recent_comsol_logs() -> list[dict[str, Any]]:
    base = Path.home() / ".comsol" / "v63" / "logs"
    if not base.exists():
        return []
    logs = sorted(base.glob("*.log"), key=lambda path: path.stat().st_mtime, reverse=True)[:8]
    output = []
    for path in logs:
        try:
            output.append({"path": str(path), "size": path.stat().st_size, "modified": path.stat().st_mtime})
        except Exception:
            pass
    return output
