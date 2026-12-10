"""
pipeline.harness

블로그 초안 및 기술 문서의 무결성을 검증하는 하네스(Linter) 모듈.
이모지 배제, 필수 ADR 섹션 존재 여부, 파일 링크 실존 여부, AI 상투어 등을 결정론적으로 검증합니다.
"""

import json
import re
import subprocess
import sys
from pathlib import Path

import yaml

# 순수 이모지 및 특수 픽토그램 유니코드 패턴 (한글 음절 및 CJK 완전 배제)
EMOJI_PATTERN = re.compile(
    "["
    "\U0001F600-\U0001F64F"  # Emoticons
    "\U0001F300-\U0001F5FF"  # Misc Symbols and Pictographs
    "\U0001F680-\U0001F6FF"  # Transport and Map
    "\U0001F700-\U0001F77F"  # Alchemical
    "\U0001F780-\U0001F7FF"  # Geometric Shapes Ext
    "\U0001F800-\U0001F8FF"  # Supplemental Arrows-C
    "\U0001F900-\U0001F9FF"  # Supplemental Symbols and Pictographs
    "\U0001FA00-\U0001FA6F"  # Chess Symbols
    "\U0001FA70-\U0001FAFF"  # Symbols and Pictographs Extended-A
    "\U00002600-\U000026FF"  # Misc symbols (e.g. ⚡, ☕, ⚠️)
    "\U00002700-\U000027BF"  # Dingbats (e.g. 🚀, ✨, ❌)
    "]+",
    flags=re.UNICODE,
)

# AI 특유의 상투어 / 비전문적 메타 어휘 / 번역투 금지 단어 목록
AI_CLICHE_WORDS = [
    "수강생",
    "페어 프로그래밍",
    "학습자 여러분",
    "독자 여러분",
    "모범 답안",
    "살펴보겠습니다",
    "알아보겠습니다",
    "중요한 역할을 합니다",
    "매우 유용합니다",
    "살펴보았습니다",
    "도움이 되셨기를 바랍니다",
    "환영합니다",
    "지금까지",
    "손쉽게",
    "배웠다",
    "교훈을 얻었다",
    "체감했다",
    "느꼈다",
]

# 기술 문서 필수 5대 영역 키워드 (과목 실습 & 프로젝트 회고 공통 대응)
REQUIRED_SECTIONS = [
    ("Context/Overview", ["개요", "배경", "학습 개념", "개념 요약", "Context", "Objective", "Background", "Overview"]),
    ("Challenges/Limitation", ["한계", "기본 구현", "도전 과제", "기술적 제약", "문제", "Naive", "Limitation", "Challenge", "Constraint"]),
    ("Engineering Decisions", ["엔지니어링 의사결정", "리팩터링", "해결 방안", "트레이드오프", "Decision", "Refactoring", "Solution", "Trade-off"]),
    ("Verification/Results", ["검증", "회고", "성과", "배움", "결과", "Verification", "Takeaway", "Result", "Lesson"]),
]

# 공식 1~5과목 카테고리 매핑 테이블
COURSE_CATEGORY_MAP = {
    "c01": "AI·보안 자동화",
    "c02": "네트워크·Zero Trust",
    "c03": "접근통제 자동화",
    "c04": "이상탐지 자동화",
    "c05": "자동 대응 SOAR",
}

# 공식 자율 프로젝트 카테고리 매핑 테이블
PROJECT_CATEGORY_MAP = {
    "proj-rpg-sync-project": "프로젝트/실시간 RPG 동기화 엔진",
    "proj-devlog-agent-pipeline": "프로젝트/DevLog 자율 에이전트",
    "proj-ru-beacon": "프로젝트/마인크래프트 분산 연동 플랫폼",
    "proj-aleph-project": "프로젝트/CloudShield 서버리스 보안 오케스트레이션",
    "proj-prfvault": "프로젝트/PrfVault 제로 서버 패스워드리스 금고",
    "proj-careledger-saas": "프로젝트/CareLedger 다기관 행정·감사 백엔드",
}



def clean_markdown_fences(raw_text: str) -> str:
    """최외곽 마크다운 코드 블록 감싸기 제거 (본문 말단 코드블록 보존)"""
    text = raw_text.strip()
    text = re.sub(r"^```(?:markdown)?\s*\n", "", text)
    text = re.sub(r"\n```\s*$", "", text)
    return text.strip()



import json

# 기본 내장 공인 약어 및 CS 용어 화이트리스트 (설정 파일 누락 시 fallback)
DEFAULT_WHITELIST = {
    "API", "LLM", "JSON", "JSONL", "JSON Schema", "DB", "R2", "CDN", "SSOT", "HITL", "OIDC", "STS",
    "SPOF", "TTL", "GCP", "AWS", "REST", "mTLS", "eBPF", "Wasm", "gVisor", "OS", "UI",
    "CLI", "IP", "TCP", "UDP", "HTTP", "HTTPS", "TLS", "SSL", "SQL", "NoSQL", "AST",
    "CI", "CD", "PR", "SOC", "SIEM", "SOAR", "XDR", "EDR", "IDS", "IPS", "WAF", "CVE",
    "CWE", "OWASP", "PoC", "LRU", "LFU", "OOM", "CPU", "RAM", "SSD", "HDD", "IO", "I/O",
    "FIFO", "DNS", "SSH", "FTP", "SMTP", "VPN", "VPC", "NAT", "IAM", "RBAC", "ABAC",
    "RTT", "Zero Trust", "Keep-Alive", "Fail-Open", "Fail-Safe", "Circuit Breaker",
    "ARP", "ICMP", "MAC", "OUI", "UAA", "LAA", "DHCP", "CIDR", "SYN", "ACK", "FIN", "RST",
    "PSH", "URG", "MTU", "MSS", "VLAN", "SYN-ACK", "TIME_WAIT", "CLOSE_WAIT", "ESTABLISHED",
    "SYN_SENT", "SYN_RECV", "FIN_WAIT_1", "FIN_WAIT_2", "LAST_ACK", "LISTEN",
    "3-way Handshake", "4-way Handshake", "Wireshark", "tcpdump", "netstat", "ipconfig",
    "ifconfig", "traceroute", "tracert", "ping", "nmap", "Scapy", "Ethernet", "Gateway", "Subnet",
    "K8s", "Kubernetes", "Docker", "Redis", "Kafka", "RabbitMQ", "PostgreSQL", "MySQL",
    "MongoDB", "Elasticsearch", "SQLite", "FastAPI", "Flask", "Django", "Express",
    "NestJS", "Next.js", "React", "Vue", "Astro", "Pydantic", "SQLAlchemy", "Aiohttp",
    "Requests", "Pytest", "Part 1", "Part 2", "Part 3", "v1", "v2", "v3",
}

# 대문자 2~6자리 순수 기술 약어 패턴 (예: JWT, AES, RSA, RFC 등 자동 허용)
ACRONYM_PATTERN = re.compile(r"^[A-Z0-9]{2,8}$")

# 숫자 및 단위 표기 패턴 (예: 0ms, 200ms, 15s, 1GB, 50MB, 100% 등 번역투가 아닌 수치 괄호 표기 허용)
NUMERIC_UNIT_PATTERN = re.compile(r"^\d+(?:\.\d+)?\s*(?:ms|s|m|h|ns|us|b|kb|mb|gb|tb|bps|kbps|mbps|gbps|hz|khz|mhz|ghz|px|pt|em|rem|%|건|회|개|명|곳|초|분|시간)?$", re.IGNORECASE)


def load_whitelist() -> set[str]:
    """pipeline/config/whitelist.json에서 확장 화이트리스트 로드"""
    config_file = Path(__file__).resolve().parent / "config" / "whitelist.json"
    whitelist = set(DEFAULT_WHITELIST)
    if config_file.exists():
        try:
            data = json.loads(config_file.read_text(encoding="utf-8"))
            for key in ("abbreviations", "frameworks_and_tools"):
                if key in data and isinstance(data[key], list):
                    whitelist.update(data[key])
        except (json.JSONDecodeError, OSError):
            pass
    return whitelist


# 주의가 필요한 AI 양산형 복합 대구 패턴 (Soft Warning 대상)
AI_COMPLEX_CLICHE_PATTERNS = [
    re.compile(r"뿐만 아니라.+도.+을 통해"),
    re.compile(r"뿐만 아니라.+도.+를 통해"),
    re.compile(r"바탕으로.+통해.+수 있습니다"),
    re.compile(r"통해.+바탕으로.+수 있습니다"),
]


def strip_code_blocks(content: str) -> str:
    """코드 블록(```...```) 및 인라인 코드(`...`)를 제거한 순수 마크다운 텍스트 반환"""
    text_without_blocks = re.sub(r"```.*?```", "", content, flags=re.DOTALL)
    text_without_inline = re.sub(r"`[^`\n]+`", "", text_without_blocks)
    return text_without_inline


def check_emojis(content: str) -> list[str]:
    """텍스트 내 이모지 포함 여부 검사"""
    errors = []
    matches = list(EMOJI_PATTERN.finditer(content))
    if matches:
        for m in matches:
            errors.append(f"이모지 감지: '{m.group()}' (위치: {m.start()}~{m.end()})")
    return errors


def is_allowed_english(text: str, whitelist: set[str]) -> bool:
    """영단어가 공인 약어, 화이트리스트, 수치 단위, 또는 정규식 약어 패턴에 부합하는지 검증"""
    stripped = text.strip()
    if stripped in whitelist or ACRONYM_PATTERN.match(stripped) or NUMERIC_UNIT_PATTERN.match(stripped):
        return True

    # 공백이나 특수문자(-, /, &, _)로 구분된 복합 토큰 분할 검사
    tokens = [t.strip() for t in re.split(r"[\s\-\/\&\_]+", stripped) if t.strip()]
    return bool(tokens and all(t in whitelist or ACRONYM_PATTERN.match(t) or NUMERIC_UNIT_PATTERN.match(t) for t in tokens))


def check_parentheses_english(content: str) -> list[str]:
    """한글 뒤 불필요한 영단어 괄호 병기(예: 경보(Alert), 도구(Tool)) 검출 (하드 에러)"""
    errors = []
    pure_text = strip_code_blocks(content)
    whitelist = load_whitelist()

    pattern = re.compile(r"([가-힣]+)\s*\(([A-Za-z0-9\s_\-\/\.\&]+)\)")
    for match in pattern.finditer(pure_text):
        hangul_word = match.group(1)
        english_inside = match.group(2).strip()

        if is_allowed_english(english_inside, whitelist):
            continue

        errors.append(
            f"불필요한 괄호 내 영어 병기 감지: '{match.group()}' (한글: '{hangul_word}', 괄호: '{english_inside}'). "
            f"공인 약어가 아닌 영단어 번역투 병기를 제거하고 순수 한국어로 기술하십시오."
        )
    return errors


def check_required_sections(content: str) -> list[str]:
    """필수 ADR 마크다운 헤더(#, ##, ###) 포함 여부 검사"""
    errors = []
    header_lines = [line.strip() for line in content.splitlines() if line.strip().startswith("#")]
    header_text = "\n".join(header_lines)

    for section_name, keywords in REQUIRED_SECTIONS:
        found = any(kw in header_text for kw in keywords)
        if not found:
            errors.append(f"필수 섹션 헤더 누락: [{section_name}] (허용 헤더 키워드: {', '.join(keywords)})")
    return errors


def check_mermaid(content: str) -> list[str]:
    """Mermaid 다이어그램 블록 또는 구조화된 데이터 라이프사이클/파이프라인 표(Markdown Table) 존재 및 구문 유효성 검사"""
    mermaid_blocks = re.findall(r"```mermaid\s*\n(.*?)\n```", content, re.DOTALL)
    markdown_tables = re.findall(r"(\|[^\n]+\|\r?\n\|[-:\s|]+\|\r?\n(?:\|[^\n]+\|\r?\n?)+)", content)

    # Mermaid 다이어그램도 없고 구조화된 표도 없는 경우 하드 에러 (Wall of Text 방어)
    if not mermaid_blocks and not markdown_tables:
        return ["아키텍처 시각화 요소가 누락되었습니다. 시스템 동작 흐름을 시각화한 Mermaid 다이어그램(```mermaid ... ```) 또는 데이터 라이프사이클/파이프라인 구조화 표(| ... |) 중 최소 1개 이상을 포함하십시오."]

    errors = []
    if mermaid_blocks:
        valid_diagram_types = (
            "flowchart", "graph", "sequenceDiagram", "classDiagram",
            "stateDiagram", "erDiagram", "gantt", "pie", "mindmap"
        )

        for idx, block in enumerate(mermaid_blocks, 1):
            lines = [line.strip() for line in block.strip().splitlines() if line.strip() and not line.strip().startswith("%%")]
            if not lines:
                errors.append(f"Mermaid 블록 #{idx}의 내용이 비어 있습니다.")
                continue

            first_line = lines[0]
            if not any(first_line.startswith(dtype) for dtype in valid_diagram_types):
                errors.append(f"Mermaid 블록 #{idx}: 유효하지 않은 다이어그램 선언입니다 ('{first_line}'). flowchart, sequenceDiagram 등으로 시작해야 합니다.")

            for line_no, line in enumerate(lines, 1):
                unquoted_labels = re.findall(r"\|([^\"\|\n]*[\(\)\{\}\[\]\/][^\"\|\n]*)\|", line)
                if unquoted_labels:
                    for bad_label in unquoted_labels:
                        errors.append(f"Mermaid 블록 #{idx} L{line_no}: 엣지 라벨 '{bad_label.strip()}'에 특수문자/괄호가 포함되어 있으나 큰따옴표로 감싸지 않았습니다 (예: |\"{bad_label.strip()}\"| 형태로 수정 필요).")

                if re.search(r"(\w+)\s*&\s*(\w+)\s*(-->|-->\||-.->)", line):
                    errors.append(f"Mermaid 블록 #{idx} L{line_no}: '&' 다중 노드 연결자('{line}')는 브라우저 렌더러에서 깨질 수 있습니다. 개별 간선(A --> C, B --> C)으로 분리하십시오.")

                # 플로우차트 노드 정의(id[라벨], id{라벨})의 단일 라인 괄호 불일치 검사 (erDiagram, classDiagram 등의 멀티라인 블록 및 카디널리티 구문 제외)
                if any(first_line.startswith(dtype) for dtype in ("flowchart", "graph")):
                    if line.count("[") != line.count("]") or line.count("{") != line.count("}"):
                        errors.append(f"Mermaid 블록 #{idx} L{line_no}: 괄호([]) 또는 중괄호({{}})의 열림/닫힘 쌍이 일치하지 않습니다 ('{line}').")

    return errors


def check_mermaid_complexity(content: str) -> list[str]:
    """Mermaid 다이어그램 선 꼬임 및 과밀 위험 사전 감지 (권장 스타일 경고)"""
    warnings = []
    mermaid_blocks = re.findall(r"```mermaid\s*\n(.*?)\n```", content, re.DOTALL)
    for idx, block in enumerate(mermaid_blocks, 1):
        if not ("flowchart" in block or "graph" in block):
            continue
        # 노드 선언 추출: word[...] or word(...) or word{...}
        node_ids = set(re.findall(r"\b([a-zA-Z0-9_-]+)\s*(?:\[|\(|\{)", block))
        # 엣지 연결선 추출: -->, -.->, ==>, etc.
        edges = re.findall(r"(-->|-.->|==>|--\s*\"[^\"]*\"\s*-->)", block)

        if len(node_ids) >= 12:
            warnings.append(
                f"Mermaid 블록 #{idx}: 단일 순서도 내 노드가 {len(node_ids)}개로 과밀합니다. "
                "브라우저 렌더러에서 선 꼬임이 발생할 수 있으므로, 10개 이하로 서브그래프를 분리하거나 마크다운 구조화 표(Table)로 대체를 권장합니다."
            )
        if len(node_ids) > 0 and (len(edges) / len(node_ids)) >= 1.7:
            warnings.append(
                f"Mermaid 블록 #{idx}: 노드 대비 엣지 비율({len(edges)}/{len(node_ids)}={len(edges)/len(node_ids):.1f})이 높아 스파게티 연결 위험이 있습니다. "
                "단방향 계층화(flowchart LR) 또는 시퀀스 다이어그램(sequenceDiagram) 전환을 권장합니다."
            )
    return warnings


def check_section2_visualization(content: str) -> list[str]:
    """섹션 2 시각화 요소 단일성 및 다이어그램 적합성 검사 (권장 스타일 경고)"""
    warnings = []
    sec2_match = re.search(r"## 2\.[^\n]*\n(.*?)(?=\n## 3\.|\Z)", content, re.DOTALL)
    if not sec2_match:
        return warnings

    sec2_text = sec2_match.group(1)
    mermaid_blocks = re.findall(r"```mermaid\s*\n(.*?)\n```", sec2_text, re.DOTALL)
    markdown_tables = re.findall(r"(\|[^\n]+\|\r?\n\|[-:\s|]+\|\r?\n(?:\|[^\n]+\|\r?\n?)+)", sec2_text)

    # 1. 다이어그램 + 표 기계적 2종 병치 감지
    if mermaid_blocks and markdown_tables:
        warnings.append(
            f"섹션 2 시각화 중복 병치 감지: Mermaid 다이어그램({len(mermaid_blocks)}개)과 구조화 표({len(markdown_tables)}개)가 동시에 작성되었습니다. "
            "AGENTS.md 단 1개 시각화 원칙에 따라 실습 성격에 가장 부합하는 단일 수단(ERD, 시퀀스, 상태머신, 표 중 택일)으로 압축을 권장합니다."
        )

    # 2. 뻔한 컴포넌트 박스 나열형 flowchart TD 감지
    for idx, block in enumerate(mermaid_blocks, 1):
        lines = [line.strip() for line in block.strip().splitlines() if line.strip() and not line.strip().startswith("%%")]
        first_line = lines[0] if lines else ""
        if first_line.startswith("flowchart TD") or first_line.startswith("graph TD"):
            warnings.append(
                f"섹션 2 순서도(flowchart TD) 스타일 점검: 관성적인 컴포넌트 박스 나열형 flowchart는 정보 전달력이 낮습니다. "
                "DB 스키마는 erDiagram, 통신 흐름은 sequenceDiagram, 상태 전이는 stateDiagram-v2, "
                "명령어/필드는 Markdown 표로의 전환을 권장합니다 (순수 데이터 파이프라인만 flowchart LR 허용)."
            )

    return warnings


def check_code_block_length(content: str) -> list[str]:
    """단일 코드 블록 길이 과밀 감지 (25줄 초과 시 경고)"""
    warnings = []
    code_blocks = re.findall(r"```([a-zA-Z0-9_-]*)\s*\n(.*?)\n```", content, re.DOTALL)
    for idx, (lang, block) in enumerate(code_blocks, 1):
        if lang.lower() == "mermaid":
            continue
        lines = [line for line in block.strip().splitlines() if line.strip()]
        line_count = len(lines)
        if line_count > 25:
            warnings.append(
                f"코드 블록 #{idx} ({lang or 'text'}, {line_count}줄): 단일 코드 블록 길이가 25줄을 초과하여 글의 가독성을 저해합니다. "
                "import, DB 연결/해제, 단순 루프/출력 등 자명한 보일러플레이트는 생략(...)하고 당일 엔지니어링 의사결정이 담긴 핵심 로직(10~15줄 이내)만 정밀 발췌하십시오."
            )
    return warnings


def check_code_budget(content: str, current_file: Path) -> tuple[list[str], list[str]]:
    """포스트 전체 코드 블록 수 및 총 줄 수 예산 검증 (도메인별 차등 상한)"""
    errors: list[str] = []
    warnings: list[str] = []
    code_blocks = re.findall(r"```([a-zA-Z0-9_-]*)[ \t]*\r?\n(.*?)```", content, re.DOTALL)

    non_mermaid_blocks = [
        block for lang, block in code_blocks if lang.strip().lower() != "mermaid"
    ]
    block_count = len(non_mermaid_blocks)
    total_lines = sum(
        len([line for line in block.splitlines() if line.strip()])
        for block in non_mermaid_blocks
    )

    stem = current_file.stem.lower()
    is_arch_or_infra = stem.startswith(("proj-", "c02-", "retro-"))

    if is_arch_or_infra:
        hard_blocks, hard_lines = 6, 90
        soft_blocks, soft_lines = 4, 55
        domain_label = "프로젝트·네트워크·회고형"
    else:
        hard_blocks, hard_lines = 7, 110
        soft_blocks, soft_lines = 5, 75
        domain_label = "구현형"

    if block_count > hard_blocks or total_lines > hard_lines:
        errors.append(
            f"코드 예산 초과 ({domain_label}): 현재 코드 블록 {block_count}개, 총 {total_lines}줄입니다 "
            f"(하드 상한: {hard_blocks}개 이하, {hard_lines}줄 이하). 핵심 분기만 남기고 나머지는 산문으로 요약하십시오."
        )
    elif block_count > soft_blocks or total_lines > soft_lines:
        warnings.append(
            f"코드 예산 권장 상한 초과 ({domain_label}): 현재 코드 블록 {block_count}개, 총 {total_lines}줄입니다 "
            f"(권장 상한: {soft_blocks}개 이하, {soft_lines}줄 이하). 산문 요약 가능 여부를 점검하십시오."
        )

    return errors, warnings


def check_internal_jargon(content: str) -> tuple[list[str], list[str]]:
    """외부 독자에게 맥락이 닫힌 내부 번호(PR/Issue/ADR)·은어·단계 로그 표기 검출"""
    errors: list[str] = []
    warnings: list[str] = []

    body = re.sub(r"^\ufeff?---\s*\n.*?\n---\s*(?:\n|$)", "", content, count=1, flags=re.DOTALL)
    pure_text = strip_code_blocks(body)
    # 마크다운 링크 URL 내부의 이슈/PR 번호 경로 오탐 방지
    pure_text = re.sub(r"\]\([^)]+\)", "]()", pure_text)

    pr_issue_matches = re.findall(r"(?<![A-Za-z0-9_])(?:PR|Issue)\s*#\d+(?!\d)", pure_text)
    for token in dict.fromkeys(pr_issue_matches):
        errors.append(
            f"내부 번호 노출 감지: '{token}'. 외부 독자가 알 수 없는 내부 PR/Issue 번호 대신 변경 맥락이나 기능명으로 풀어쓰십시오."
        )

    adr_matches = re.findall(r"(?<![A-Za-z0-9_])ADR[- ]?\d{3,4}(?!\d)", pure_text)
    for token in dict.fromkeys(adr_matches):
        errors.append(
            f"내부 문서 번호 노출 감지: '{token}'. 내부 ADR 번호 대신 설계 기준의 기술 목적을 직접 기술하십시오."
        )

    buddy_matches = re.findall(r"짝꿍\s*리뷰어", pure_text)
    if buddy_matches:
        errors.append(
            "팀 내부 은어 감지: '짝꿍 리뷰어'. '직무별 1:1 상호 리뷰어' 또는 '1차 동료 리뷰어'로 순화하십시오."
        )

    step_matches = re.findall(r"\[[0-9]+/[0-9]+\]", pure_text)
    for token in dict.fromkeys(step_matches):
        warnings.append(
            f"내부 스크립트 단계 표기 감지: '{token}'. 로그 인덱스 번호 대신 단계의 역할명으로 설명할지 검토하십시오."
        )

    return errors, warnings


def check_local_links(content: str) -> list[str]:
    """정적 웹 사이트 배포 환경에서 동작하지 않는 로컬 파일 링크(file://, C:/, 비웹 상대경로) 검출 (하드 에러)"""
    errors = []
    pure_text = strip_code_blocks(content)

    # 1. file:// 프로토콜 검출 (코드 블록 제외 본문 전수 검사)
    file_schema_matches = re.findall(r"file://[^\s\)\"'>]+", pure_text, re.IGNORECASE)
    for match in file_schema_matches:
        errors.append(
            f"로컬 파일 프로토콜 링크 감지: '{match}'. "
            f"정적 웹 배포 환경에서는 로컬 'file://' 프로토콜을 사용할 수 없습니다. "
            f"인라인 코드 표기(`filename.ext`) 또는 웹 라우팅 링크(/security-agent-toolkit/blog/...)를 사용하십시오."
        )

    # 2. 마크다운 링크 [text](url) 및 이미지 ![alt](url) 검사
    link_pattern = re.compile(r"!?\[([^\]]*)\]\(([^)]+)\)")
    for match in link_pattern.finditer(pure_text):
        label = match.group(1).strip()
        url = match.group(2).strip()

        # file:// 스키마는 1번에서 잡히므로 패스
        if url.lower().startswith("file:"):
            continue

        # 윈도우 드라이브 절대 경로 (C:/..., c:\..., /c:/...)
        if re.match(r"^(?:/[a-zA-Z]:|[a-zA-Z]:)[/\\]", url):
            errors.append(
                f"로컬 드라이브 절대 경로 링크 감지: '[{label}]({url})'. "
                f"정적 웹 사이트에서는 호스트 로컬 절대 경로를 링크할 수 없습니다. "
                f"인라인 코드 표기(`...`)로 대체하십시오."
            )
            continue

        # 웹 표준 스키마, 루트 상대 웹 경로, 페이지 내 앵커는 정상
        if url.startswith(("http://", "https://", "mailto:", "tel:", "#", "/")):
            continue

        # 로컬 소스/문서 파일 직접 상대 링크 (예: [doc](rule.md), [code](main.py), ../logs/...)
        local_ext_match = re.search(r"\.(?:md|py|pkt|pcap|pcapng|json|yaml|yml|sh|ps1|txt|csv)(?:[#?].*)?$", url, re.IGNORECASE)
        if local_ext_match or url.startswith("../"):
            errors.append(
                f"비웹 로컬 파일 상대 링크 감지: '[{label}]({url})'. "
                f"정적 웹 배포 환경에서는 소스 레포지토리 로컬 파일을 직접 링크할 수 없습니다. "
                f"인라인 코드 표기(`{url}`)로 대체하거나 내부 블로그 라우팅(/security-agent-toolkit/blog/<slug>/)을 적용하십시오."
            )

    return errors


def check_code_paths(content: str, current_file: Path) -> list[str]:
    """코드 블록 주석이나 설명에 명시된 파일 경로가 실제 레포지토리 또는 캐시 레포에 존재하는지 검증"""
    errors = []
    repo_root = current_file.resolve().parent.parent.parent

    # 코드 블록 내부의 파일 경로 주석 패턴 탐색 (예: # ... (src/bot/cogs/sync.py), // path/to/file 등)
    code_blocks = re.findall(r"```(?:\w+)?\s*\n(.*?)\n```", content, re.DOTALL)
    for block in code_blocks:
        first_few_lines = "\n".join(block.strip().splitlines()[:3])
        # 주석 형태의 파일 경로 매칭 (src/..., agent_core/..., projects/...)
        matched_paths = re.findall(r"(?:#|//|\*)\s*.*?([a-zA-Z0-9_\-\./\\]+\.(?:py|tsx|jsx|ts|js|go|rs|java|json|yaml|yml)\b)", first_few_lines)
        for raw_path in matched_paths:
            clean_path = raw_path.strip().replace("\\", "/")
            if "/" not in clean_path or clean_path.startswith("http") or clean_path.startswith("."):
                continue

            # 로컬 레포지토리 내 확인
            local_exists = (repo_root / clean_path).exists()
            # 캐시된 원격 프로젝트 레포지토리 내 확인 (.cache/repos/*/<clean_path>)
            cache_exists = False
            cache_repos_dir = repo_root / ".cache" / "repos"
            if cache_repos_dir.exists():
                for repo_dir in cache_repos_dir.iterdir():
                    if repo_dir.is_dir() and (repo_dir / clean_path).exists():
                        cache_exists = True
                        break

            if not local_exists and not cache_exists:
                errors.append(
                    f"존재하지 않는 가상 소스코드 경로 감지: '{clean_path}'. "
                    f"실제 레포지토리에 존재하는 원본 파일 경로를 사용하거나 가상 코드 창작을 배제하십시오."
                )
    return errors


def check_ai_cliches(content: str) -> tuple[list[str], list[str]]:
    """AI 상투어(하드 에러) 및 복합 대구 패턴(소프트 경고) 검사"""
    hard_errors = []
    soft_warnings = []

    pure_text = strip_code_blocks(content)

    for word in AI_CLICHE_WORDS:
        if word in pure_text:
            hard_errors.append(f"금지된 AI 상투어구 감지: '{word}'")

    for pattern in AI_COMPLEX_CLICHE_PATTERNS:
        matches = list(pattern.finditer(pure_text))
        if matches:
            for m in matches:
                soft_warnings.append(f"기계적 복합 대구 의심 패턴: '{m.group()}' (자연스러운 문맥인지 자가 검토 권장)")

    return hard_errors, soft_warnings


def scan_all_topics(repo_root: Path) -> list[dict]:
    """기존 발행된 모든 블로그 포스트의 핵심 H2/H3 엔지니어링 의사결정 및 트러블슈팅 주제 색인 목록 추출"""
    posts_dir = repo_root / "docs" / "posts"
    topics_ledger = []
    if not posts_dir.exists():
        return topics_ledger

    standard_exclude = [
        "개념 요약", "한계점", "엔지니어링 의사결정", "검증 및 회고",
        "동작 검증", "확장 로드맵", "구조", "Context", "Limitation", "Decision", "Takeaway"
    ]

    for md_file in sorted(posts_dir.glob("*.md")):
        content = md_file.read_text(encoding="utf-8")
        title_m = re.search(r"^title:\s*[\"']?(.*?)[\"']?$", content, re.MULTILINE)
        title = title_m.group(1) if title_m else md_file.stem

        # 실제 기술적 의사결정 및 문제 해결 H3/H2 헤딩만 추출
        headings = []
        for line in content.splitlines():
            line_s = line.strip()
            if line_s.startswith("### ") or (line_s.startswith("## ") and not line_s.startswith("# ")):
                h_text = re.sub(r"^#{2,3}\s*", "", line_s).strip()
                if h_text and len(h_text) > 3:
                    if not any(ex in h_text for ex in standard_exclude):
                        headings.append(h_text)

        topics_ledger.append({
            "slug": md_file.stem,
            "file": md_file.name,
            "title": title,
            "topics": headings
        })
    return topics_ledger


def check_duplicate_topics(content: str, current_file: Path) -> list[str]:
    """신규 포스트의 H3 주제가 기존 포스트와 중복되는지 검사하고 인용 권장 알림 생성"""
    warnings = []
    repo_root = current_file.resolve().parent.parent.parent
    existing_ledger = scan_all_topics(repo_root)

    current_headings = []
    for line in content.splitlines():
        line_s = line.strip()
        if line_s.startswith("### "):
            h_text = re.sub(r"^###\s*", "", line_s).strip()
            if h_text and len(h_text) > 4:
                current_headings.append(h_text)

    for current_h in current_headings:
        # 단어 토큰 분리 (2글자 이상 키워드)
        current_keywords = set(re.findall(r"[가-힣a-zA-Z0-9]{3,}", current_h))
        if not current_keywords:
            continue

        for prev in existing_ledger:
            if prev["slug"] == current_file.stem:
                continue

            for prev_h in prev["topics"]:
                prev_keywords = set(re.findall(r"[가-힣a-zA-Z0-9]{3,}", prev_h))
                overlap = current_keywords.intersection(prev_keywords)
                # 3개 이상의 핵심 기술 키워드가 겹치고, 본문에 해당 이전 포스트 링크가 없는 경우
                if len(overlap) >= 3 or (len(overlap) >= 2 and current_h == prev_h):
                    if prev["slug"] not in content and prev["file"] not in content:
                        warnings.append(
                            f"중복 주제 검토 권장: '{current_h}' 주제는 이미 [{prev['slug']}]({prev['title']})에서 다루었습니다. "
                            f"내용 중복 서술 대신 이전 포스트 링크([링크](/security-agent-toolkit/blog/{prev['slug']}/)) 인용 및 당일 신규 아키텍처(Delta) 중심으로 작성을 권장합니다."
                        )
    return warnings


def check_frontmatter_slug(content: str, current_file: Path) -> list[str]:
    """Frontmatter 내 slug 필드 존재 여부 및 파일명(stem) 일치 여부 검증 (하드 가드)"""
    stem = current_file.stem.lower()
    content = content.lstrip("\ufeff")

    match = re.search(r"^---\s*\n(.*?)\n---", content, re.DOTALL)
    if not match:
        return ["Frontmatter가 누락되었거나 형식이 올바르지 않습니다."]

    frontmatter_text = match.group(1)
    slug_match = re.search(r"^slug:\s*[\"']?([^\"'\n\r]+)[\"']?", frontmatter_text, re.MULTILINE)
    if not slug_match:
        return [
            f"Frontmatter에 'slug' 필드가 누락되었습니다.\n"
            f"  -> [해결 방법]: Frontmatter에 `slug: \"{current_file.stem}\"`을 반드시 명시하십시오."
        ]

    actual_slug = slug_match.group(1).strip().lower()
    if actual_slug != stem:
        return [
            f"Frontmatter 'slug' 불일치: 파일명 '{current_file.stem}'과 slug '{slug_match.group(1).strip()}'가 일치하지 않습니다.\n"
            f"  -> [해결 방법]: Frontmatter의 slug를 `slug: \"{current_file.stem}\"`으로 일치시키십시오."
        ]

    return []


def check_category_mapping(content: str, current_file: Path) -> list[str]:
    """포스트의 과목 슬러그 접두사(c01~c05, proj-)와 Frontmatter 카테고리 일치 여부 검증"""
    stem = current_file.stem.lower()
    errors = []
    content = content.lstrip("\ufeff")

    match = re.search(r"^---\s*\n(.*?)\n---", content, re.DOTALL)
    if not match:
        return ["Frontmatter가 누락되었거나 형식이 올바르지 않습니다."]

    frontmatter_text = match.group(1)
    category_match = re.search(r"^category:\s*[\"']?([^\"'\n\r]+)[\"']?", frontmatter_text, re.MULTILINE)
    if not category_match:
        return ["Frontmatter에 'category' 필드가 누락되었습니다."]

    actual_category = category_match.group(1).strip()

    # 1. 과목 실습 검증 (c01~c05)
    for prefix, expected_cat in COURSE_CATEGORY_MAP.items():
        if stem.startswith(prefix):
            if actual_category != expected_cat:
                errors.append(
                    f"과목 카테고리 불일치: [{current_file.name}]은 '{prefix}' 과목이므로 "
                    f"category: \"{expected_cat}\"을 지정해야 하나, 현재 \"{actual_category}\"(으)로 기재되었습니다."
                )
            return errors

    # 2. 프로젝트 포스트 검증 (proj-)
    if stem.startswith("proj-"):
        matched_project = False
        for prefix, expected_cat in PROJECT_CATEGORY_MAP.items():
            if stem.startswith(prefix):
                matched_project = True
                if actual_category != expected_cat:
                    errors.append(
                        f"프로젝트 카테고리 불일치: [{current_file.name}]은 '{prefix}' 프로젝트이므로 "
                        f"category: \"{expected_cat}\"을 지정해야 하나, 현재 \"{actual_category}\"(으)로 기재되었습니다."
                    )
                break

        if not matched_project:
            if not actual_category.startswith("프로젝트/"):
                errors.append(
                    f"프로젝트 카테고리 규격 위반: [{current_file.name}]은 자율 프로젝트 회고이므로 "
                    f"category: \"프로젝트/<기술도메인명>\" 형식을 따라야 하나, 현재 \"{actual_category}\"(으)로 기재되었습니다."
                )

    # 3. 회고 포스트 검증 (retro-)
    if stem.startswith("retro-"):
        if actual_category not in ("회고", "엔지니어링 회고"):
            errors.append(
                f"회고 카테고리 규격 위반: [{current_file.name}]은 엔지니어링 회고이므로 "
                f"category: \"회고\" 또는 \"엔지니어링 회고\"를 지정해야 하나, 현재 \"{actual_category}\"(으)로 기재되었습니다."
            )

    return errors


def check_paragraph_pacing(content: str) -> list[str]:
    """단일 문단이 4문장 이상이면서 320자를 초과하는 텍스트 벽 감지 및 자가 교정 지침 반환"""
    errors = []

    # Frontmatter 제거
    body = re.sub(r"^---\s*\n.*?\n---\s*\n", "", content, flags=re.DOTALL)
    # 코드 블록 제거
    body = re.sub(r"```.*?```", "", body, flags=re.DOTALL)
    # 테이블 제거
    body = re.sub(r"(\|[^\n]+\|\r?\n\|[-:\s|]+\|\r?\n(?:\|[^\n]+\|\r?\n?)+)", "", body)

    paragraphs = body.split("\n\n")
    for p in paragraphs:
        clean_p = p.strip()
        if not clean_p:
            continue

        # 헤더, 인용구, 불릿/숫자 리스트, HTML 태그 제외
        lines = [line.strip() for line in clean_p.splitlines() if line.strip()]
        if not lines:
            continue
        if any(lines[0].startswith(prefix) for prefix in ("#", ">", "-", "*", "+", "<")):
            continue
        if re.match(r"^\d+\.\s", lines[0]):
            continue

        # 순수 줄글 문단 텍스트 조합
        paragraph_text = " ".join(lines)

        # 문장 분리 (온점, 물음표, 느낌표 뒤 공백 또는 문자열 끝)
        sentences = [s.strip() for s in re.split(r"[.!?](?:\s+|$)", paragraph_text) if s.strip()]
        sent_count = len(sentences)
        char_len = len(paragraph_text)

        # 4문장 이상이면서 250자 이상이거나, 단일 문단이 350자를 초과하는 경우 텍스트 벽으로 판정
        is_too_many_sentences = sent_count >= 4 and char_len >= 250
        is_too_long = char_len >= 350

        if is_too_many_sentences or is_too_long:
            preview = paragraph_text[:45].replace("\n", " ")
            errors.append(
                f"문단 호흡 위반 ('{preview}...'): 단일 문단이 {sent_count}문장({char_len}자)으로 구성되어 가독성을 저해하는 텍스트 벽이 감지되었습니다.\n"
                f"  -> [자가 교정 지침]:\n"
                f"     1. 기술적 내용이나 맥락을 절대 요약·축약하거나 삭제하지 마십시오.\n"
                f"     2. 문맥이 전환되는 지점(2~3문장 단위)에서 빈 줄(엔터 2번, \\n\\n)을 삽입하여 문단을 2개 이상으로 자연스럽게 분절하십시오."
            )

    return errors


def validate_markdown_file(file_path: Path) -> tuple[bool, list[str], list[str]]:
    """마크다운 파일 전체 무결성 검증 (하드 에러와 소프트 경고 분리)"""
    if not file_path.exists():
        return False, [f"파일을 찾을 수 없습니다: {file_path}"], []

    content = file_path.read_text(encoding="utf-8-sig")
    hard_errors = []
    soft_warnings = []

    is_retro = file_path.stem.startswith("retro-") or bool(re.search(r"^category:\s*[\"']?(?:회고|엔지니어링 회고)[\"']?", content, re.MULTILINE))

    hard_errors.extend(check_emojis(content))
    hard_errors.extend(check_parentheses_english(content))
    hard_errors.extend(check_frontmatter_slug(content, file_path))
    hard_errors.extend(check_category_mapping(content, file_path))
    hard_errors.extend(check_paragraph_pacing(content))

    if not is_retro:
        hard_errors.extend(check_required_sections(content))
        hard_errors.extend(check_mermaid(content))

    hard_errors.extend(check_code_paths(content, file_path))
    hard_errors.extend(check_local_links(content))

    cliche_errors, cliche_warnings = check_ai_cliches(content)
    hard_errors.extend(cliche_errors)
    soft_warnings.extend(cliche_warnings)

    topic_warnings = check_duplicate_topics(content, file_path)
    soft_warnings.extend(topic_warnings)

    mermaid_warnings = check_mermaid_complexity(content)
    soft_warnings.extend(mermaid_warnings)

    sec2_warnings = check_section2_visualization(content)
    soft_warnings.extend(sec2_warnings)

    code_len_warnings = check_code_block_length(content)
    soft_warnings.extend(code_len_warnings)

    budget_errors, budget_warnings = check_code_budget(content, file_path)
    hard_errors.extend(budget_errors)
    soft_warnings.extend(budget_warnings)

    jargon_errors, jargon_warnings = check_internal_jargon(content)
    hard_errors.extend(jargon_errors)
    soft_warnings.extend(jargon_warnings)

    is_valid = len(hard_errors) == 0
    return is_valid, hard_errors, soft_warnings


def check_git_branch_status(repo_root: Path | None = None) -> tuple[bool, str]:
    """
    현재 Git 작업 브랜치 무결성 검증 (하드 가드)
    1. main/master 브랜치 직접 작업 및 커밋 차단
    2. 원격 추적이 삭제된([gone]) 과거 머지 브랜치 재사용 차단
    3. Detached HEAD 상태 차단
    """
    cwd = str(repo_root) if repo_root else None
    try:
        res = subprocess.run(
            ["git", "branch", "-vv"],
            cwd=cwd,
            capture_output=True,
            text=True,
            check=True,
        )
    except Exception as e:
        return False, f"Git 브랜치 정보 조회 실패: {e}"

    lines = res.stdout.splitlines()
    current_line = None
    for line in lines:
        if line.startswith("*"):
            current_line = line
            break

    if not current_line:
        return False, "현재 체크아웃된 Git 브랜치를 식별할 수 없습니다."

    # Detached HEAD 검출: * (HEAD detached at ...)
    if "(HEAD detached" in current_line:
        return False, "현재 Git이 Detached HEAD 상태입니다. 작업 전 최신 origin/main에서 신규 브랜치를 분기하십시오."

    # 브랜치명 추출: * <branch_name> <commit_hash> [...]
    match = re.match(r"^\*\s+(\S+)", current_line)
    if not match:
        return False, f"브랜치명 파싱 실패: '{current_line}'"

    branch_name = match.group(1)

    # 1. main/master 브랜치 직접 작업 차단
    if branch_name in ("main", "master"):
        return False, (
            f"현재 브랜치가 보호 브랜치('{branch_name}')입니다. "
            "main 브랜치 직접 작업 및 커밋은 엄격히 금지됩니다. "
            "최신 origin/main에서 신규 작업 브랜치를 분기(git switch -c <branch> origin/main)하십시오."
        )

    # 2. [origin/...: gone] 과거 머지 브랜치 재사용 차단
    if ": gone]" in current_line or ": gone," in current_line:
        return False, (
            f"현재 브랜치('{branch_name}')는 이미 원격에서 머지되어 추적이 삭제된([gone]) 브랜치입니다. "
            "머지 완료 브랜치 재사용은 엄격히 금지됩니다. "
            "최신 origin/main에서 신규 작업 브랜치를 분기하십시오."
        )

    return True, f"정상 작업 브랜치 확인 완료: '{branch_name}'"


EXCLUDED_ROOT_DIRS = {
    ".git",
    ".github",
    "docs",
    "blog",
    "pipeline",
    "projects",
    "tests",
    "build",
    "dist",
    "venv",
    ".venv",
    "venv.bak",
    "node_modules",
    "security_agent_toolkit.egg-info",
    "__pycache__",
}


def extract_course_prefix(course_dir: Path, fallback_index: int, day_id: str | None = None) -> str:
    """과목 README.md 또는 디렉토리명에서 과목 접두사(c01, c02, ...) 추출"""
    # mini-watch 4-5과목 통합 프로젝트 분기
    if course_dir.name in ("mini-watch", "mini_watch") and day_id:
        day_match = re.search(r"\d+", day_id)
        if day_match and int(day_match.group()) >= 6:
            return "c05"
        return "c04"

    readme_path = course_dir / "README.md"
    if readme_path.exists():
        content = readme_path.read_text(encoding="utf-8")
        match = re.search(r"#\s*(\d+)(?:-\d+)?과목", content)
        if match:
            return f"c{int(match.group(1)):02d}"

    # 디렉토리명 자체에 c01, c02 등의 패턴이 있는 경우
    name_match = re.search(r"c(\d+)", course_dir.name.lower())
    if name_match:
        return f"c{int(name_match.group(1)):02d}"

    # 기본 폴백: 순번 기반 접두사
    return f"c{fallback_index:02d}"


def scan_pending_targets(repo_root: Path) -> list[dict[str, str]]:
    """docs/posts/에 아직 포스트가 생성되지 않은 실습 및 프로젝트 타겟 동적 탐색"""
    posts_dir = repo_root / "docs" / "posts"
    existing_slugs = {f.stem for f in posts_dir.glob("*.md")} if posts_dir.exists() else set()
    pending = []

    # 1. 동적 과목 실습 디렉토리 탐색 (dayXX 서브디렉토리를 보유한 모든 디렉토리)
    candidate_dirs = [
        d for d in sorted(repo_root.iterdir())
        if d.is_dir() and d.name not in EXCLUDED_ROOT_DIRS and not d.name.startswith(".")
    ]

    course_dirs = []
    for d in candidate_dirs:
        has_day_dirs = any(sub.is_dir() and sub.name.startswith("day") for sub in d.iterdir())
        if has_day_dirs:
            course_dirs.append(d)

    for idx, course_dir in enumerate(course_dirs, 1):
        for item in sorted(course_dir.iterdir()):
            if item.is_dir() and item.name.startswith("day"):
                # 타 일차 통합 또는 의도적 제외 마커 파일 확인
                if (item / ".integrated").exists() or (item / ".skip").exists():
                    continue

                prefix = extract_course_prefix(course_dir, fallback_index=idx, day_id=item.name)
                target_slug = f"{prefix}-{course_dir.name.replace('_', '-')}-{item.name}"
                if target_slug not in existing_slugs:
                    pending.append({
                        "type": "course",
                        "course_id": course_dir.name,
                        "day_id": item.name,
                        "path": str(item.relative_to(repo_root)),
                        "target_slug": target_slug,
                        "expected_file": f"docs/posts/{target_slug}.md",
                    })

    # 2. 자율 프로젝트 메모 파일 동적 탐색
    projects_dir = repo_root / "projects"
    if projects_dir.exists() and projects_dir.is_dir():
        for proj_dir in sorted(projects_dir.iterdir()):
            if not proj_dir.is_dir():
                continue
            proj_name = proj_dir.name
            for md_file in sorted(proj_dir.glob("*.md")):
                if md_file.name.lower() == "readme.md":
                    continue

                # Frontmatter 내 status: draft 또는 draft: true 선언 시 대기 타겟에서 배제
                try:
                    content = md_file.read_text(encoding="utf-8").lstrip("\ufeff \t\r\n")
                    if content.startswith("---"):
                        parts = content.split("---", 2)
                        if len(parts) >= 3:
                            fm = yaml.safe_load(parts[1])
                            if isinstance(fm, dict):
                                if fm.get("draft") is True or fm.get("ignore") is True:
                                    continue
                                if str(fm.get("status", "")).lower() in ("draft", "ignore", "wip"):
                                    continue
                except Exception:
                    pass

                target_slug = f"proj-{proj_name.replace('_', '-')}-{md_file.stem.replace('_', '-')}"
                if target_slug not in existing_slugs:
                    pending.append({
                        "type": "project",
                        "project_name": proj_name,
                        "note_file": md_file.name,
                        "path": str(md_file.relative_to(repo_root)),
                        "target_slug": target_slug,
                        "expected_file": f"docs/posts/{target_slug}.md",
                    })

    return pending


def main():
    if len(sys.argv) < 2:
        print("사용법:")
        print("  1. 하네스 검증: python harness.py <검증할_마크다운_파일경로>")
        print("  2. 브랜치 가드 검증: python harness.py --check-branch")
        print("  3. 대기 타겟 스캔: python harness.py --scan-pending")
        print("  4. 커리큘럼 컨텍스트 조회: python harness.py --fetch-curriculum <course_id> <day_id>")
        print("  5. 프로젝트 컨텍스트 조회: python harness.py --fetch-project <project_name> <note_file>")
        sys.exit(1)

    arg = sys.argv[1]

    if arg == "--check-branch":
        repo_root = Path(__file__).resolve().parent.parent
        ok, msg = check_git_branch_status(repo_root)
        if ok:
            print(f"[통과] {msg}")
            sys.exit(0)
        else:
            print(f"[하드 에러] {msg}")
            sys.exit(1)

    if arg in ("--scan-pending", "--list-pending"):
        repo_root = Path(__file__).resolve().parent.parent
        pending = scan_pending_targets(repo_root)
        if not pending:
            print("[확인] 모든 실습 및 프로젝트가 이미 블로그 포스트로 작성되었습니다. (대기 타겟: 0건)")
            sys.exit(0)

        print(f"=== 미작성 대기 타겟 ({len(pending)}건) ===")
        for idx, item in enumerate(pending, 1):
            print(f"[{idx}] {item['type'].upper()} | 소스: {item['path']} -> 대상: {item['expected_file']}")
        sys.exit(0)

    if arg == "--scan-topics":
        repo_root = Path(__file__).resolve().parent.parent
        ledger = scan_all_topics(repo_root)
        prefix_filter = sys.argv[2] if len(sys.argv) > 2 else None
        if prefix_filter:
            ledger = [item for item in ledger if item["slug"].startswith(prefix_filter)]
            print(f"=== 발행된 블로그 포스트 및 핵심 주제 색인 [필터: {prefix_filter}] ({len(ledger)}건) ===")
        else:
            print(f"=== 발행된 블로그 포스트 및 핵심 주제 색인 ({len(ledger)}건) ===")
        for item in ledger:
            print(f"• [{item['slug']}] {item['title']}")
            for t in item['topics']:
                print(f"    - {t}")
        sys.exit(0)

    if arg in ("--fetch-curriculum", "--fetch-notion"):
        from pipeline.context_loader import fetch_day_lecture_note

        if len(sys.argv) < 4:
            print("사용법: python harness.py --fetch-curriculum <course_id> <day_id>")
            sys.exit(1)
        c_id = sys.argv[2]
        d_id = sys.argv[3]
        note = fetch_day_lecture_note(c_id, d_id)
        print(note)
        sys.exit(0)

    if arg == "--fetch-project":
        from pipeline.analyze_project import analyze_project_context

        if len(sys.argv) < 4:
            print("사용법: python harness.py --fetch-project <project_name> <note_file>")
            sys.exit(1)
        proj_name = sys.argv[2]
        note_name = sys.argv[3]
        repo_root = Path(__file__).resolve().parent.parent
        context_str = analyze_project_context(repo_root, proj_name, note_name)
        print(context_str)
        sys.exit(0)

    target_path = Path(arg)
    repo_root = Path(__file__).resolve().parent.parent

    # 로컬 환경에서 마크다운 검증 시 브랜치 가드 사전 수행 (CI 환경 예외)
    import os
    if os.environ.get("CI") != "true" and os.environ.get("GITHUB_ACTIONS") != "true":
        is_branch_ok, branch_msg = check_git_branch_status(repo_root)
        if not is_branch_ok:
            print(f"[하드 에러] 브랜치 거버넌스 위반: {branch_msg}")
            sys.exit(1)

    is_valid, hard_errors, soft_warnings = validate_markdown_file(target_path)

    print(f"=== 하네스 검증 시작: {target_path.name} ===")
    if soft_warnings:
        print(f"[알림] {len(soft_warnings)}건의 권장 스타일 검토 항목이 있습니다:")
        for idx, warn in enumerate(soft_warnings, 1):
            print(f"  (i) {warn}")

    if is_valid:
        print("[통과] 모든 거버넌스 및 무결성 검사를 통과했습니다.")
        sys.exit(0)
    else:
        print(f"[실패] {len(hard_errors)}개의 필수 거버넌스 위반 사항이 발견되었습니다:")
        for idx, err in enumerate(hard_errors, 1):
            print(f"  {idx}. {err}")
        sys.exit(1)


if __name__ == "__main__":
    main()

