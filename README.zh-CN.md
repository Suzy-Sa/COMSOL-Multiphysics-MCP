# COMSOL Multiphysics MCP

COMSOL Multiphysics MCP 是一个面向 COMSOL Multiphysics 的本地 MCP Server。它把 COMSOL `mph` 自动化、COMSOL Desktop 辅助检查、建模 workflow、模型校验、结果提取和本地 RAG 知识库整合到统一的 MCP 工具接口中，方便 Claude Desktop 或其他 MCP 客户端辅助完成仿真建模工作。

English README: [README.md](./README.md)

本项目是非官方的本地自动化项目，不隶属于 COMSOL AB，也不代表 COMSOL 官方支持。

## 功能特性

- **COMSOL 自动化**：通过 `mph` 后端创建、加载、保存、检查和求解 COMSOL 模型。
- **COMSOL Desktop 辅助**：检查 Desktop 进程和窗口状态，支持截图、Java Shell、模型在 GUI 与 `mph` 会话之间同步。
- **建模工具链**：覆盖参数、组件、几何、选择、材料、物理场、边界条件、网格、研究、求解和结果导出。
- **Workflows 与校验**：提供内置建模流程模板、下一步建议、步骤校验和模型完整性诊断。
- **RAG 知识库**：基于本地授权 COMSOL 模块教程/手册构建 ChromaDB 向量索引，为建模问题检索上下文。
- **MCP 标准接入**：通过 stdio MCP Server 接入 Claude Desktop 或其他兼容 MCP 客户端。

## 项目结构

```text
.
├── src/comsol_agent_mcp/      # MCP 服务和核心业务代码
│   ├── server.py              # FastMCP 工具入口
│   ├── config.py              # 环境变量和本地路径配置
│   ├── backends/              # mph 与 COMSOL Desktop 后端
│   ├── tools/                 # 建模、求解、结果和 Desktop 工具
│   ├── workflows/             # workflow 模板与步骤管理
│   ├── validators/            # 模型设置和结果校验
│   ├── knowledge/             # 内置知识与 RAG 检索
│   └── assistants/            # 自然语言建模助手
├── scripts/                   # 知识库构建和维护脚本
├── tests/                     # 自动化测试
├── knowledge_base/            # 本地 RAG 索引说明和示例 manifest
├── env.local.example          # 本地配置模板
├── start-comsol-mcp.cmd       # Windows MCP 启动脚本
└── pyproject.toml             # Python 包与入口配置
```

README 中的 `./xxx/` 都表示相对于仓库根目录的路径。例如仓库位于 `D:\path\to\COMSOL_MCP` 时，`./src/` 就是 `D:\path\to\COMSOL_MCP\src`。

## 快速开始

在仓库根目录安装项目：

```powershell
python -m pip install -e .[dev]
```

创建本地配置文件：

```powershell
Copy-Item ./env.local.example ./env.local
```

编辑 `env.local`，填写本机 COMSOL、embedding 服务、文档目录、模型目录和缓存目录配置。真实 API key 只应写在 `env.local` 中。

启动 MCP Server：

```powershell
python -m comsol_agent_mcp.server
```

Windows 下也可以使用启动脚本：

```powershell
./start-comsol-mcp.cmd
```

## MCP 客户端配置

```json
{
  "mcpServers": {
    "comsol-multiphysics-mcp": {
      "command": "<python>",
      "args": ["-m", "comsol_agent_mcp.server"],
      "cwd": "<repo-root>"
    }
  }
}
```

Windows 示例：

```json
{
  "mcpServers": {
    "comsol-multiphysics-mcp": {
      "command": "D:\\path\\to\\COMSOL_MCP\\conda-envs\\comsol-mcp\\python.exe",
      "args": ["-m", "comsol_agent_mcp.server"],
      "cwd": "D:\\path\\to\\COMSOL_MCP"
    }
  }
}
```

## Workflows

Workflows 是一层建模流程向导，只保存当前 MCP Server 进程内的目标、模板、当前步骤、推荐工具和校验提示。重启 Server 后需要重新调用 `workflow_start`。

内置模板：

- `general`
- `electrostatics`
- `heat_transfer`
- `fluid_flow`
- `solid_mechanics`

统一步骤链：

```text
requirements -> parameters -> component -> geometry -> geometry_build -> materials -> physics -> boundaries -> mesh -> study -> solve -> results -> save_version
```

推荐调用顺序：

```text
workflow_list_templates
workflow_start
workflow_next_step
执行推荐的建模工具
workflow_validate_current_step
重复 workflow_next_step 与 workflow_validate_current_step
workflow_diagnose_model
```

以电静力电容模型为例，workflow 会引导设置 `V0`、`epsr`、`gap` 等参数，创建几何和材料，添加 `Electrostatics`，施加 `Terminal`/`Ground`/`ElectricPotential` 边界，生成网格，创建稳态研究，求解并评估 `es.V`、`es.normE`、`es.intWe` 等结果表达式。

## RAG 知识库

本项目支持从公开的 COMSOL 各模块教程/手册构建 ChromaDB RAG 索引。作者当前的本地数据库由预处理后的文档包生成，覆盖约 108 个 PDF、7.2 万个 chunk。

真正困难的是 PDF 到 RAG 数据库的预处理步骤：该流程可以使用 GitHub 上开源的 MinerU 项目进行结构化 PDF 抽取，部署和执行成本明显高于 MCP Server 本身。因此对大多数使用者，推荐先下载 Release 中已经准备好的数据包；只有需要更新语料或重新构建时，再自行部署 MinerU/预处理流程。

PDF 和生成后的向量数据库不直接放入 Git 历史，原因是它们属于大体积二进制/数据资产：

- 当前 `pdf/` 约 0.52 GB；
- 当前 `knowledge_base/` 约 1.34 GB，其中 `chroma.sqlite3` 超过 GitHub 普通 Git 文件 100 MiB 限制；
- 把这些文件放进普通 Git 历史会导致 clone 很慢，也容易触发 GitHub push 限制。

推荐分享方式：

- GitHub 仓库只管理源码、脚本、测试和元数据；
- 将 `pdf/` 和 `knowledge_base/` 打包为 GitHub Release 附件，例如 `comsol-docs-pdf.zip` 和 `comsol-rag-knowledge-base.zip`；
- 仓库保留 [knowledge_base/README.md](./knowledge_base/README.md) 和 [knowledge_base/manifest.example.json](./knowledge_base/manifest.example.json)，说明本地数据库结构和示例规模。

本地准备 Release 附件：

```powershell
./scripts/package_release_assets.ps1
```

该脚本会在 `./release_assets/` 下生成 zip 文件和 SHA256 校验和。你可以把这些文件上传到 GitHub Release，例如 `data-v1`。

下载后还原：

```powershell
Expand-Archive ./comsol-docs-pdf.zip ./pdf -Force
Expand-Archive ./comsol-rag-knowledge-base.zip ./knowledge_base -Force
python ./scripts/build_knowledge_base.py --status
```

从 `./pdf/` 下的 PDF 文档构建：

```powershell
python ./scripts/build_knowledge_base.py --rebuild
```

从外部预处理包构建：

```powershell
python ./scripts/build_knowledge_base.py --rebuild --from-package <rag_embedding_package>
```

查看状态：

```powershell
python ./scripts/build_knowledge_base.py --status
```

推荐 embedding 配置：

```env
DASHSCOPE_API_KEY=replace-with-your-dashscope-api-key
COMSOL_AGENT_EMBEDDING_MODEL=text-embedding-v4
COMSOL_AGENT_EMBEDDING_DIMENSION=1024
COMSOL_AGENT_EMBEDDING_ENDPOINT=https://dashscope.aliyuncs.com/compatible-mode/v1/embeddings
```

## 主要工具

- 后端和会话：`backend_status`、`backend_set_default`、`mph_start`、`mph_connect`、`mph_status`、`mph_disconnect`
- 模型和参数：`model_create`、`model_load`、`model_save`、`model_save_version`、`model_inspect`、`param_set`、`param_list`
- 几何、材料、物理场：`geometry_create`、`geometry_add_block`、`geometry_add_cylinder`、`geometry_build`、`material_create_common`、`physics_add`、`physics_add_electrostatics`
- 边界、网格、研究：`boundary_get_presets`、`boundary_add_condition`、`boundary_add_preset`、`mesh_create`、`mesh_build`、`study_create_stationary`、`study_solve`
- 结果和绘图：`results_evaluate`、`results_global_evaluate`、`results_plots_list`、`plot_export_image`、`plot_export_geometry_view`
- Desktop：`gui_status`、`gui_diagnose`、`gui_open_model`、`gui_ensure_java_shell`、`gui_execute_java_shell`、`gui_capture_window`
- Workflows：`workflow_list_templates`、`workflow_start`、`workflow_next_step`、`workflow_validate_current_step`、`workflow_diagnose_model`
- 校验和 RAG：`model_validate_all`、`physics_validate_setup`、`boundary_validate_conditions`、`mesh_validate`、`rag_status`、`rag_build`、`rag_search`、`modeling_assist`

## 测试

```powershell
python -m pytest
```

快速测试：

```powershell
python -m pytest tests/test_workflows.py tests/test_rag_status.py
```

## 致谢

本项目在设计和实现时参考了以下开源项目的思路和部分实现模式：

- [777gegewu/comsol-mcp](https://github.com/777gegewu/comsol-mcp)
- [wjc9011/COMSOL_Multiphysics_MCP](https://github.com/wjc9011/COMSOL_Multiphysics_MCP)

作者本地的 `reference/` 目录只用于开发对照，不作为发布仓库的一部分。

## 注意事项

- COMSOL 和 COMSOL Multiphysics 是 COMSOL AB 的商标或注册商标。
- 本仓库不包含 COMSOL 软件、COMSOL 官方文档、`.mph` 模型、仿真结果、真实 API key 或作者本地 RAG 数据库。
- COMSOL Desktop 相关工具需要 Windows 交互式桌面和已安装的 COMSOL Desktop。
- Java Shell 默认只允许执行以 `model.` 开头的 COMSOL Java API 语句；如需执行其他代码，需要显式设置 `allow_non_model_code=true`。
