@echo off
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
set PYTHON_EXE=%CD%\conda-envs\comsol-mcp\python.exe
if not exist "%PYTHON_EXE%" set PYTHON_EXE=python
"%PYTHON_EXE%" -m comsol_agent_mcp.server
