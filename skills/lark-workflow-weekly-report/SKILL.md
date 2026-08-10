---
name: lark-workflow-weekly-report
description: Use when a user asks to generate, update, rewrite, or audit a Chinese technical weekly report in a Lark/Feishu document from work scattered across AgentRecall, Codex, Claude Code, Pi, Trae, coding-agent sessions, calendars, or tasks.
---

# 飞书技术周报

把多 Agent 会话还原成可验证的工作事实，合并为面向团队的周报，并安全写入飞书文档。周报写结果、影响和下一步，不按 Agent 罗列聊天流水。

## 前置技能

执行前必须读取并遵循：

- `lark-shared`：认证、身份和权限错误处理。
- `lark-doc`：创建、局部读取、精准更新、revision 和写后回读。

只有用户明确要求补充日程或任务时，再读取 `lark-calendar`、`lark-task` 或 `lark-workflow-standup-report`。日程只能证明“参加过”，不能证明会议结论或任务完成。

## 工作流

### 1. 固定统计边界

“本周”按用户时区的自然周计算，默认 `Asia/Shanghai`：周一 00:00 到当前时刻；“上周”是上一完整自然周。先在工作区记录起止 ISO 8601 时间，跨周会话只取窗口内记录。

### 2. 收集会话证据

优先检查当前可用工具中是否同时存在逻辑名为 `search_sessions` 和 `get_session` 的工具；实际名称可能带 MCP 命名空间前缀。完整契约和降级目录见 [references/session-sources.md](references/session-sources.md)。

**MCP 可用：**先调用 `search_sessions(query="", limit=50)`，按返回的 `timestamp` 过滤；再对候选调用 `get_session`。该工具没有时间参数和分页，不要虚构 `start/end/page_token`。结果达到 50 条时，用 `list_projects` 后按项目分别搜索，并在覆盖说明中声明仍可能截断。

**MCP 不可用、报错或明显漏源：**不要启动服务、安装插件或修改配置，直接运行：

先解析本 Skill 所在目录，再运行其中的脚本；不要假设调用时 cwd 就是 Skill 目录：

```bash
python3 "<本 Skill 目录>/scripts/collect_local_sessions.py" \
  --start "2026-08-03T00:00:00+08:00" \
  --end-exclusive "2026-08-10T00:00:00+08:00"
```

脚本只读 Codex、Claude Code、Pi 和 Trae 的明确目录，输出脱敏摘要与覆盖缺口；不扫描整个主目录。只要传入 `--root` 就进入“仅显式目录”模式，因此自定义目录必须逐个传入；用 `coverage.unconfigured_sources` 检查是否漏源。

### 3. 从聊天中判定事实

证据按强度归类：

- **A 已验证：**测试、构建、发布、代码变更、提交/PR、工具成功结果或用户确认。
- **B 有进展：**有实施过程，但缺少最终验证或产物。
- **C 仅线索：**需求、计划、讨论、失败尝试或推测。

只有 A 默认进入“本周完成”；B 进入“进行中”；C 只能进入“下周计划”或“待确认”。不要把 Agent 的“已完成”自述当作独立证据。本地脚本的 `first_user` / `last_assistant` 只是线索；`evidence_signals.status=completed` 也只表示结构化命令明确返回成功退出码，仍需确认该命令确实验证当前成果。`candidate` 不能提升为 A。提交、PR、发布结果可另行只读核验。

按“项目 + 目标 + 主要产物 + 时间邻近度”跨来源聚类。同一事项在 CC、Codex、Pi、Trae 间接力时合并成一条“结果—影响—验证”，保留最晚且最强的证据。冲突无法消解就标记待确认。

### 4. 生成周报

读取 [references/report-template.md](references/report-template.md)，先生成完整 XML 草稿并自检：范围正确、无重复、完成项有证据、计划未冒充结果、数字可追溯、未泄露敏感内容。没有可验证成果时如实写覆盖情况，不补写虚构内容。

### 5. 写入飞书文档

用户要求生成或更新周报即授权写入周报文档，但不授权发消息、改权限或分享文档。默认使用 `--as user`。

**确实要新建且未给目标文档：**用 `docs +create` 创建 `技术周报｜YYYY-Www`，返回 URL。用户说“更新已有文档”却没给 URL/token 时，不得新建；若已知准确标题可用 `lark-drive` 定位，否则索取目标链接。已有目标文档时先 `docs +fetch --scope outline --max-depth 2 --detail full`，查找唯一标题 `技术周报｜YYYY-Www｜MM.DD–MM.DD`。

- 标题不存在：把新周报插入“周报记录”标题之后；没有该锚点时追加到末尾。
- 标题存在：用 `scope section --detail full` 读取整节和 revision。先在旧节最后一个顶层 block 后插入完整新节，再用插入返回的新 revision 批量删除旧节的顶层 block。这样删除失败时最多暂时重复，不会丢失旧内容。
- 标题存在多份：先读取每一节。只有去除 block ID、revision 等传输元数据后内容完全相同，才保留一份并清理精确副本；只要内容有差异就停止自动修改并报告冲突，禁止凭相同 `周报记录 ID` 删除人工内容，也禁止再追加第三份。
- 每次写操作携带刚读取或刚返回的 revision。发生冲突就重新读取并重新定位，禁止用 `-1` 静默覆盖。
- 每步必须检查退出码、`ok == true`、`result == success` 和符合预期的 `updated_blocks_count`；`partial_success` 不算成功。插入后重新局部读取该周标题，确认只剩一节、记录 ID、标题和关键数字正确。

禁止对已有文档使用 `overwrite`，禁止未经读取直接 `append` 同一周内容。

## 安全边界

- 不把 token、cookie、JWT、密码、环境变量值、完整提示词、大段源码或原始聊天写入飞书。
- 本地绝对路径、用户名和会话文件位置只用于本地核验；文档默认仅保留安全的 PR、commit、任务或文档链接。
- 任一来源缺失时仍可生成周报，但必须在“数据覆盖”中显式说明，不能把“没搜到”写成“没有工作”。
- 只修改目标周章节；保留人工内容、评论、资源块和其他周记录。
