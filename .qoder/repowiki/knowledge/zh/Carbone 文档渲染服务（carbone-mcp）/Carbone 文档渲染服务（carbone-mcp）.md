---
kind: external_dependency
name: Carbone 文档渲染服务（carbone-mcp）
slug: carbone-文档渲染服务-carbone-mcp
category: external_dependency
scope:
    - '**'
---

### 角色
- Carbone 是本项目工单报表导出的文档渲染引擎：把 Word 模板 + JSON 数据渲染成 DOCX/PDF。项目通过官方 MCP 包 `carbone-mcp` 以本地 stdio 方式拉起，由 LangGraph 编排调用其 `render_document` 工具完成渲染。

### 集成方式
- 在 `internal/src/lang_graph/order_carbone.py` 中用 `npx -y carbone-mcp` 启动子进程，凭证通过环境变量透传；配置项为 `.env` 中的 `CARBONE_API_KEY` 与 `CARBONE_BASE_URL`。
- 使用 Carbone Cloud 时必须提供 `CARBONE_API_KEY`（在 https://account.carbone.io 获取）；指向私有化实例时设置 `CARBONE_BASE_URL` 即可免 Key。

### 稳定用法要点
- stdio 本地模式下 `template` 需传绝对路径，只写文件名会被当作 base64 内容；`outputPath` 仅在本地 stdio 模式有效，用于指定导出文件落盘位置。
- 模板是 docx 而需要导出 PDF 时，通过 `convertTo` 参数让 Carbone 渲染后转换格式。
- 具体方法名与参数请以 Carbone 官方 API 文档为准核对。