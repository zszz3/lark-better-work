import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "skills" / "lark-workflow-weekly-report" / "scripts" / "collect_local_sessions.py"


class CollectLocalSessionsTest(unittest.TestCase):
    def run_collector(
        self,
        roots: dict[str, Path],
        *extra: str,
        end_flag: str = "--end",
        end_value: str = "2026-08-09T23:59:59+08:00",
    ) -> dict:
        command = [
            sys.executable,
            str(SCRIPT),
            "--start",
            "2026-08-03T00:00:00+08:00",
            end_flag,
            end_value,
        ]
        for source, root in roots.items():
            command.extend(["--root", f"{source}={root}"])
        command.extend(extra)
        result = subprocess.run(command, text=True, capture_output=True, check=True)
        return json.loads(result.stdout)

    @staticmethod
    def write_jsonl(path: Path, rows: list[dict]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n", encoding="utf-8")

    def test_collects_codex_claude_pi_and_trae_into_one_contract(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            base = Path(temp_dir)
            codex = base / "codex"
            claude = base / "claude"
            pi = base / "pi"
            trae = base / "trae"

            self.write_jsonl(codex / "rollout.jsonl", [
                {"timestamp": "2026-08-04T01:00:00Z", "type": "session_meta", "payload": {"id": "cx-1", "cwd": "/work/payments"}},
                {"timestamp": "2026-08-04T01:01:00Z", "type": "event_msg", "payload": {"type": "user_message", "message": "修复支付回调重复入账"}},
                {"timestamp": "2026-08-04T01:10:00Z", "type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "增加幂等键并完成回归测试"}]}},
            ])
            self.write_jsonl(claude / "session.jsonl", [
                {"timestamp": "2026-08-05T02:00:00Z", "sessionId": "cc-1", "cwd": "/work/search", "type": "user", "message": {"role": "user", "content": "优化搜索延迟"}},
                {"timestamp": "2026-08-05T02:15:00Z", "type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "完成索引查询优化"}]}},
            ])
            self.write_jsonl(pi / "session.jsonl", [
                {"type": "session", "version": 1, "id": "pi-1", "cwd": "/work/release", "timestamp": "2026-08-06T03:00:00Z"},
                {"type": "message", "timestamp": "2026-08-06T03:01:00Z", "message": {"role": "user", "content": "整理发布流程"}},
                {"type": "message", "timestamp": "2026-08-06T03:10:00Z", "message": {"role": "assistant", "content": [{"type": "text", "text": "补充了回滚检查清单"}]}},
            ])
            self.write_jsonl(trae / "session_memory_demo.jsonl", [
                {"timestamp": "2026-08-07T04:00:00Z", "projectPath": "/work/agent", "intent": "完善 Agent 评测", "outcome": "新增五个回归用例", "actions": ["运行测试"]},
            ])

            payload = self.run_collector({
                "codex": codex,
                "claude-code": claude,
                "pi": pi,
                "trae": trae,
            })

            self.assertEqual(payload["coverage"]["found_by_source"], {
                "claude-code": 1,
                "codex": 1,
                "pi": 1,
                "trae": 1,
            })
            self.assertEqual({item["source"] for item in payload["sessions"]}, {"codex", "claude-code", "pi", "trae"})
            self.assertTrue(all(item["project"] for item in payload["sessions"]))
            self.assertTrue(all(item["first_user"] for item in payload["sessions"]))
            self.assertTrue(all(item["last_assistant"] for item in payload["sessions"]))
            self.assertTrue(all("path" not in item for item in payload["sessions"]))

    def test_filters_out_sessions_without_activity_in_the_requested_week(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            self.write_jsonl(root / "old.jsonl", [
                {"timestamp": "2026-07-20T01:00:00Z", "type": "session_meta", "payload": {"id": "old", "cwd": "/work/old"}},
                {"timestamp": "2026-07-20T01:01:00Z", "type": "event_msg", "payload": {"type": "user_message", "message": "旧工作"}},
            ])
            self.write_jsonl(root / "current.jsonl", [
                {"timestamp": "2026-08-08T01:00:00Z", "type": "session_meta", "payload": {"id": "new", "cwd": "/work/new"}},
                {"timestamp": "2026-08-08T01:01:00Z", "type": "event_msg", "payload": {"type": "user_message", "message": "本周工作"}},
            ])

            payload = self.run_collector({"codex": root})

            self.assertEqual([item["session_id"] for item in payload["sessions"]], ["new"])

    def test_redacts_secrets_and_url_queries_before_emitting_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            self.write_jsonl(root / "secret.jsonl", [
                {"timestamp": "2026-08-08T01:00:00Z", "type": "session_meta", "payload": {"id": "safe", "cwd": "/work/security"}},
                {"timestamp": "2026-08-08T01:01:00Z", "type": "event_msg", "payload": {"type": "user_message", "message": "验证 Authorization: Bearer abcdefghijklmnop 和 https://example.com/run?token=secret-value"}},
                {"timestamp": "2026-08-08T01:02:00Z", "type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "api_key=sk-test-secret 已从日志移除"}]}},
            ])

            serialized = json.dumps(self.run_collector({"codex": root}), ensure_ascii=False)

            self.assertNotIn("abcdefghijklmnop", serialized)
            self.assertNotIn("secret-value", serialized)
            self.assertNotIn("sk-test-secret", serialized)
            self.assertIn("[REDACTED]", serialized)

    def test_redacts_common_agent_credentials_and_user_home_paths(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            self.write_jsonl(root / "secret.jsonl", [
                {"timestamp": "2026-08-08T01:00:00Z", "type": "session_meta", "payload": {"id": "safe", "cwd": "/work/security"}},
                {"timestamp": "2026-08-08T01:01:00Z", "type": "event_msg", "payload": {"type": "user_message", "message": "Cookie: sessionid=top-secret TOKEN=generic-secret aws_secret_access_key=aws-secret DATABASE_URL=postgres://alice:password@db/internal ghp_abcdefghijklmnopqrstuvwxyz123456 AKIAIOSFODNN7EXAMPLE /Users/alice/private/file.txt"}},
            ])

            serialized = json.dumps(self.run_collector({"codex": root}), ensure_ascii=False)

            for secret in ("top-secret", "generic-secret", "aws-secret", "alice:password", "ghp_abcdefghijklmnopqrstuvwxyz123456", "AKIAIOSFODNN7EXAMPLE", "/Users/alice"):
                self.assertNotIn(secret, serialized)
            self.assertIn("[HOME]", serialized)

    def test_end_exclusive_keeps_fractional_last_second_activity(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            self.write_jsonl(root / "edge.jsonl", [
                {"timestamp": "2026-08-09T15:59:59.500Z", "type": "session_meta", "payload": {"id": "edge", "cwd": "/work/edge"}},
                {"timestamp": "2026-08-09T15:59:59.500Z", "type": "event_msg", "payload": {"type": "user_message", "message": "周日最后一秒的工作"}},
            ])

            payload = self.run_collector(
                {"codex": root},
                end_flag="--end-exclusive",
                end_value="2026-08-10T00:00:00+08:00",
            )

            self.assertEqual([item["session_id"] for item in payload["sessions"]], ["edge"])
            self.assertEqual(payload["range"]["semantics"], "[start,end)")

    def test_emits_structured_success_signals_separately_from_agent_text(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            self.write_jsonl(root / "evidence.jsonl", [
                {"timestamp": "2026-08-08T01:00:00Z", "type": "session_meta", "payload": {"id": "proof", "cwd": "/work/proof"}},
                {"timestamp": "2026-08-08T01:01:00Z", "type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "测试已经通过"}]}},
                {"timestamp": "2026-08-08T01:02:00Z", "type": "item.completed", "payload": {"item": {"type": "command_execution", "id": "cmd-1", "command": ["go", "test", "./..."], "status": "completed", "exit_code": 0}}},
            ])

            payload = self.run_collector({"codex": root})
            session = payload["sessions"][0]

            self.assertEqual(session["evidence_signals"], [{
                "kind": "command",
                "label": "go test ./...",
                "status": "completed",
            }])
            self.assertNotIn("测试已经通过", json.dumps(session["evidence_signals"], ensure_ascii=False))

    def test_marks_ambiguous_tool_results_as_candidates_not_completed_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            self.write_jsonl(root / "ambiguous.jsonl", [
                {"timestamp": "2026-08-08T01:00:00Z", "type": "session_meta", "payload": {"id": "ambiguous", "cwd": "/work/proof"}},
                {"timestamp": "2026-08-08T01:02:00Z", "type": "item.completed", "payload": {"item": {"type": "command_execution", "id": "cmd-2", "command": ["go", "test", "./..."], "status": "completed"}}},
            ])

            payload = self.run_collector({"codex": root})

            self.assertEqual(payload["sessions"][0]["evidence_signals"], [{
                "kind": "command",
                "label": "go test ./...",
                "status": "candidate",
            }])


if __name__ == "__main__":
    unittest.main()
