# 会话来源契约

## AgentRecall MCP

首选工具：

| 工具 | 有效参数 | 用途 |
|---|---|---|
| `search_sessions` | `query`、`source`、`project`、`limit`（1–50） | 搜标题、首问、转录和 AI 摘要 |
| `get_session` | `sessionKey`、`maxMessages`（1–200）、`offset` | 读取候选会话元数据和消息 |
| `list_projects` | 无 | 达到 50 条上限后按项目补查 |
| `list_tags` | 无 | 用户明确按标签筛选时使用 |

`search_sessions` 不支持时间范围和分页。必须在客户端按返回的 `timestamp` 过滤；达到上限时只能拆分项目/来源查询并披露覆盖限制，不能编造未定义参数。

MCP 是统一索引入口。只要结果包含其他来源，也应一并纳入；Codex、Claude Code、Pi、Trae 之间没有固定可信度高低，比较的是证据强度。

## 本地降级目录

| 来源 | 默认只读目录 | 关键格式 |
|---|---|---|
| Codex | `~/.codex/sessions/**/*.jsonl` | `session_meta`、`event_msg`、`response_item` |
| Claude Code | `~/.claude/projects/**/*.jsonl` | `sessionId`、`cwd`、`message.role/content` |
| Pi | `~/.pi/agent/sessions/**/*.jsonl` | `session` 头、`message` 记录 |
| Trae | `~/.trae/memory/projects/**/session_memory_*.jsonl`、`~/.trae-cn/...` | `intent`、`outcome`、`actions`、`learned` |

目录缺失时跳过并记录，不报致命错误。不递归扫描整个用户主目录，不读取无关配置、认证文件或缓存。传任意 `--root` 后只扫描显式目录；自定义四类路径时应重复传四次，并检查 `unconfigured_sources`。

## 本地脚本输出

`scripts/collect_local_sessions.py` 输出：

```json
{
  "range": {"start": "...", "end": "...", "semantics": "[start,end)"},
  "coverage": {
    "mode": "local-fallback",
    "found_by_source": {"codex": 3},
    "configured_sources": ["codex"],
    "unconfigured_sources": ["claude-code", "pi", "trae"],
    "missing_roots": ["pi"],
    "malformed_records": 0
  },
  "sessions": [{
    "source": "codex",
    "session_id": "...",
    "project": "project-name",
    "activity_start": "...",
    "activity_end": "...",
    "first_user": "脱敏后的首个请求",
    "last_assistant": "脱敏后的最后回复",
    "message_count": 8,
    "evidence_signals": [{"kind": "command", "label": "go test ./...", "status": "completed"}]
  }]
}
```

`first_user` 和 `last_assistant` 是候选线索，不是完成证明。`evidence_signals.status=completed` 只用于明确拿到成功退出码的结构化命令，`candidate` 表示缺少成功码或只是普通 tool result；两者都要结合命令用途判断，不能因字段存在就自动把事项升为 A。重要完成项仍优先核验测试、提交、PR、发布结果或用户确认。
