import unittest
from pathlib import Path

from unittest.mock import MagicMock, patch

from pipeline.harness import (
    check_ai_cliches,
    check_code_budget,
    check_emojis,
    check_git_branch_status,
    check_internal_jargon,
    check_mermaid,
    check_mermaid_complexity,
    check_parentheses_english,
    check_required_sections,
    clean_markdown_fences,
    scan_pending_targets,
)


class TestPipelineHarness(unittest.TestCase):
    def test_clean_markdown_fences(self):
        # 래퍼 제거 및 끝단 코드블록 보존 검증
        wrapped_text = "```markdown\n## 1. 개요\n```python\nprint('hello')\n```\n```"
        cleaned = clean_markdown_fences(wrapped_text)
        self.assertTrue(cleaned.startswith("## 1. 개요"))
        self.assertTrue(cleaned.endswith("```"))
        self.assertIn("```python\nprint('hello')\n```", cleaned)

    def test_emoji_detection(self):
        self.assertEqual(len(check_emojis("정상적인 기술 문서 본문")), 0)
        self.assertGreater(len(check_emojis("이모지 포함 🚀")), 0)

    def test_parentheses_english(self):
        # 1. 번역투 괄호 영단어 검출
        bad_doc = "경보(Alert)와 도구(Tool)를 활용한 자율 관제 데스크(Autonomous Security Desk) 구축"
        errors = check_parentheses_english(bad_doc)
        self.assertEqual(len(errors), 3)

        # 2. 공인 약어 및 코드 블록 허용 검증
        good_doc = "대규모 언어 모델(LLM)과 REST API, Redis, FastAPI 및 `alert['user']` 코드 블록"
        self.assertEqual(len(check_parentheses_english(good_doc)), 0)

    def test_required_sections(self):
        sample_doc = """
## 1. 학습 개념 요약
## 2. 기본 구현의 한계점
## 3. 엔지니어링 의사결정 및 리팩터링
## 4. 검증 및 회고
"""
        self.assertEqual(len(check_required_sections(sample_doc)), 0)

    def test_mermaid_check(self):
        self.assertEqual(len(check_mermaid("```mermaid\ngraph TD;\nA-->B;\n```")), 0)
        self.assertGreater(len(check_mermaid("다이어그램 없음")), 0)

    def test_ai_cliches(self):
        good_text = "담백한 기술 문서"
        errors, warnings = check_ai_cliches(good_text)
        self.assertEqual(len(errors), 0)
        self.assertEqual(len(warnings), 0)

        bad_text = "지금부터 자세히 살펴보겠습니다. 수강생 여러분을 위한 모범 답안입니다."
        errors, warnings = check_ai_cliches(bad_text)
        self.assertGreater(len(errors), 0)

    def test_scan_pending_targets(self):
        repo_root = Path(__file__).resolve().parent.parent
        pending = scan_pending_targets(repo_root)
        self.assertIsInstance(pending, list)
        self.assertFalse(any(item["target_slug"] == "c01-agent-core-day01" for item in pending))
        for item in pending:
            self.assertIn("type", item)
            self.assertIn("target_slug", item)
            self.assertIn("expected_file", item)

    def test_check_mermaid_complexity(self):
        # 1. 단순 다이어그램 (경고 0건)
        simple_block = "```mermaid\nflowchart TD\n  A --> B --> C\n```"
        self.assertEqual(len(check_mermaid_complexity(simple_block)), 0)

        # 2. 노드 12개 이상 과밀 다이어그램 (경고 발생)
        crowded_lines = ["flowchart TD"] + [f"  N{i}[Node {i}] --> N{i+1}" for i in range(13)]
        crowded_block = f"```mermaid\n{chr(10).join(crowded_lines)}\n```"
        warnings = check_mermaid_complexity(crowded_block)
        self.assertGreater(len(warnings), 0)
        self.assertIn("과밀합니다", warnings[0])

    @patch("subprocess.run")
    def test_check_git_branch_status(self, mock_run):
        # 1. 정상 작업 브랜치
        mock_run.return_value = MagicMock(stdout="* feat/test-branch 1234abc [origin/feat/test-branch] commit msg\n  main abc1234 [origin/main] commit")
        ok, msg = check_git_branch_status()
        self.assertTrue(ok)
        self.assertIn("feat/test-branch", msg)

        # 2. main 브랜치 직접 작업 차단
        mock_run.return_value = MagicMock(stdout="* main 1234abc [origin/main] latest commit\n  feat/other 5678def commit")
        ok, msg = check_git_branch_status()
        self.assertFalse(ok)
        self.assertIn("보호 브랜치('main')", msg)

        # 3. 원격 삭제([gone]) 브랜치 재사용 차단
        mock_run.return_value = MagicMock(stdout="* feat/old-merged 1234abc [origin/feat/old-merged: gone] past commit\n  main abc1234 commit")
        ok, msg = check_git_branch_status()
        self.assertFalse(ok)
        self.assertIn("[gone]", msg)

        # 4. Detached HEAD 상태 차단
        mock_run.return_value = MagicMock(stdout="* (HEAD detached at 1234abc) past commit\n  main abc1234 commit")
        ok, msg = check_git_branch_status()
        self.assertFalse(ok)
        self.assertIn("Detached HEAD", msg)

    def test_check_code_budget(self):
        def make_blocks(count: int, lines_per_block: int) -> str:
            body = "\n".join(f"x_{i} = {i}" for i in range(lines_per_block))
            return "\n\n".join(f"```python\n{body}\n```" for _ in range(count))

        proj_path = Path("docs/posts/proj-aleph-project-07-test.md")
        course_path = Path("docs/posts/c01-agent-core-day01.md")

        # 1. 프로젝트 포스트 권장 범위(3개/36줄) + mermaid 제외 검증
        mermaid = "```mermaid\nflowchart LR\n  A --> B\n  B --> C\n  C --> D\n  D --> E\n```"
        ok_doc = mermaid + "\n\n" + make_blocks(3, 12)
        errs, warns = check_code_budget(ok_doc, proj_path)
        self.assertEqual(errs, [])
        self.assertEqual(warns, [])

        # 2. 프로젝트 포스트 소프트 경고(5개/60줄)
        warn_doc = make_blocks(5, 12)
        errs, warns = check_code_budget(warn_doc, proj_path)
        self.assertEqual(errs, [])
        self.assertEqual(len(warns), 1)

        # 3. 프로젝트 포스트 하드 에러(7개 또는 95줄)
        err_blocks_doc = make_blocks(7, 5)
        errs, _ = check_code_budget(err_blocks_doc, proj_path)
        self.assertEqual(len(errs), 1)
        err_lines_doc = make_blocks(4, 24)
        errs, _ = check_code_budget(err_lines_doc, proj_path)
        self.assertEqual(len(errs), 1)

        # 4. 구현형 과목 포스트(5개/70줄 통과, 8개 하드 에러)
        errs, warns = check_code_budget(make_blocks(5, 14), course_path)
        self.assertEqual(errs, [])
        self.assertEqual(warns, [])
        errs, _ = check_code_budget(make_blocks(8, 5), course_path)
        self.assertEqual(len(errs), 1)

    def test_check_internal_jargon(self):
        bad_doc = (
            "---\ntitle: \"PR #99 테스트\"\n---\n\n"
            "PR #45에서 사고가 났고 Issue #128로 등록했다. "
            "ADR 0009와 ADR-0006 기준에 따라 짝꿍 리뷰어가 확인한다. "
            "[0/5] 단계가 먼저 돈다."
        )
        errs, warns = check_internal_jargon(bad_doc)
        self.assertEqual(len(errs), 5)
        self.assertEqual(len(warns), 1)

        safe_doc = (
            "인라인 코드 `PR #45`와 [참고 링크](https://github.com/org/repo/pull/45)는 허용한다.\n\n"
            "```text\n# ADR 0009 Issue #128 [0/5]\n```"
        )
        errs, warns = check_internal_jargon(safe_doc)
        self.assertEqual(errs, [])
        self.assertEqual(warns, [])

    def test_ai_cliches_student_passive(self):
        for phrase in ("배웠다", "체감했다", "느꼈다", "교훈을 얻었다"):
            errs, _ = check_ai_cliches(f"실습을 통해 원리를 {phrase}.")
            self.assertEqual(len(errs), 1)

        errs, _ = check_ai_cliches("파서가 정상적으로 토큰을 인식했다.")
        self.assertEqual(errs, [])


if __name__ == "__main__":
    unittest.main()
