---
title: "CloudShield: 직무 경계 침범 사고 이후 로컬·CI 검증 체계 보강과 크로스 플랫폼 패키징 결함 해결"
slug: "proj-aleph-project-07-rnr-scope-guard-and-harness-evolution"
description: "병합 요청에서 발생한 직무 경계 침범 사고 이후 역할 사칭과 우회 차단, Python 단일 런타임 전환, PowerShell 종료 코드 가드, pip 역추적 차단, 문서 전용 변경 판별기를 통합해 로컬과 CI 검증을 일치시킨 과정을 정리한다."
pubDate: 2026-12-08
category: "프로젝트/CloudShield 서버리스 보안 오케스트레이션"
tags: ["Governance", "Harness", "PowerShell", "Packaging", "CI", "CloudShield"]
status: "published"
---

## 1. 개요 및 프로젝트 배경

CloudShield는 네트워크, 로그 수집·알림, 탐지 룰, 플랫폼 인프라를 맡은 4개 직무가 병렬로 기능을 구현하는 서버리스 보안 자동 대응 파이프라인이다. 프로젝트 초기에는 [1편 계약 거버넌스 포스트](/security-agent-toolkit/blog/proj-aleph-project-01-contract-governance-harness/)에서 다룬 Pydantic V2 계약 동결과 초기 CI 검사로 스키마 변형을 막았다.

그러나 본격적인 기능 구현이 진행되면서 문서 지침과 실행 환경의 틈새에서 세 가지 운영 결함이 연쇄적으로 드러났다. 첫째는 로그 수집 설정을 수정하던 병합 요청에서 로그 수집 담당자가 플랫폼 전담 영역인 `scripts/`를 수정한 커밋이 코드오너 승인 없이 `main`에 머지된 사건이었다.

둘째는 Windows PowerShell 로컬 검증 스크립트 `scripts/check.ps1`이 실패한 테스트를 성공으로 오판하고 Lambda 패키징 빌더 `scripts/package_lambda.py`가 `pip` 역추적으로 구버전 패키지를 내려받는 환경 불일치였다. 셋째는 마크다운 문서나 이미지 같은 정적 자산만 고쳐도 전체 단위 테스트와 Terraform 초기화가 매번 실행되는 병목이었다.

> 핵심 설계 원칙은 사람의 주의력이나 자연어 지침에 기대지 않고 직무 경계와 종료 코드와 네이티브 바이너리 검증까지 로컬과 CI 코드가 직접 Fail-Closed 방식으로 강제하는 것이다.

이번 작업에서는 경계 침범 사고 이후 `scripts/verify_rnr_scope.py`와 Python 단일 런타임 도구를 구축하고 크로스 플랫폼 빌드·검증 설계 기준에 따라 PowerShell 종료 코드 가드와 Lambda 패키징 제약, `scripts/is_docs_only.py` 변경 범위 판별기를 통합했다.

---

## 2. 전체 산출물 구조 및 하네스 파이프라인 체계

로컬 Windows 진입점 `scripts/check.ps1`과 원격 GitHub Actions 진입점 `.github/workflows/ci.yml`은 모두 동일한 공통 검증 스크립트를 호출해 직무 경계, 코드 품질, 테스트 범위를 판정한다.

```mermaid
flowchart LR
    A["로컬 check.ps1"] -->|공통 검증 호출| C["verify_rnr_scope.py"]
    B["원격 ci.yml"] -->|공통 검증 호출| C
    C -->|경계와 시크릿 통과| D["테스트 경로와 Ruff 검사"]
    D -->|변경 범위 판별| E["is_docs_only.py"]
    E -->|코드 변경 판정| F["Terraform과 Pytest 실행"]
    E -->|문서 변경 판정| G["테스트 생략 후 통과"]
```

위 파이프라인은 순수 문서 변경일 때만 Terraform 초기화와 Pytest를 건너뛰며 직무 경계, 시크릿 경로 차단, 테스트 위치 검사, Ruff 린트는 예외 없이 실행한다. 한편 AWS Lambda 배포 번들을 생성하는 `scripts/package_lambda.py`는 병합 요청 검증 흐름과 분리된 독립 패키징 빌더로 동작한다.

---

## 3. 기존 체계의 한계와 도전 과제: 문서 규범과 실행 환경의 괴리

초기 협업 규칙은 `AGENTS.md` 문서에 직무별 폴더 분리를 명시하는 수준에 머물렀다. 여기에 플랫폼 리드에게 리뷰 요청이 몰리는 병목을 줄이려고 도입한 `.github/workflows/auto_assign_reviewer.yml`은 직무별로 지정된 1차 동료 리뷰어 1명 외의 다른 리뷰어를 GitHub API로 삭제하도록 동작했다.

문제는 초기 보조 도구가 GitHub Actions 러너 환경에 맞춘 Node.js 기반 `.js` 스크립트로 작성되어 있었다는 점이다. 로컬에 Node.js가 없던 로그 수집 담당자는 도구를 Python으로 중복 구현해 `scripts/`에 커밋했고 리뷰어 정리 워크플로우가 `CODEOWNERS` 기준 플랫폼 리드 리뷰 요청까지 지우면서 침범 커밋이 그대로 `main`에 머지되었다.

실행 환경 차이에 따른 은폐 결함도 겹쳤다. Windows PowerShell은 `$ErrorActionPreference = "Stop"`을 선언해도 내부 cmdlet 예외만 잡을 뿐 `pytest.exe`나 `ruff.exe` 같은 외부 네이티브 바이너리의 비정상 종료 코드를 예외로 처리하지 않았다. 그 결과 단위 테스트가 실패해도 `scripts/check.ps1`이 다음 단계로 넘어가 최종 `[성공]`을 출력하고 종료 코드 `0`을 반환하는 거짓 양성이 발생했다.

배포 아티팩트 빌더 `scripts/package_lambda.py`에서도 크로스 플랫폼 함정이 나타났다. AWS Lambda Python 3.12 런타임은 Linux x86_64 환경인데 `uv` 실패 시 폴백으로 호출한 `pip` 명령이 `"pydantic"` 버전 하한 없이 실행되었다. 무효한 플랫폼을 넘겼을 때 `pip` 의존성 해결사가 `pydantic_core` 휠을 찾지 못하자 C-Extension이 없는 순수 파이썬 구버전 `pydantic 1.10.26-py3-none-any.whl`로 역추적해 다운로드를 성공시키는 결함이 드러났다.

---

## 4. 엔지니어링 의사결정 및 리팩터링

### 4.1. 직무 경계 검증, 에이전트 우회 방어, Python 단일 런타임 통일

리뷰 병목을 막으려면 1:1 상호 리뷰 흐름은 유지하면서 타 직무 파일 수정만 기계적으로 차단해야 했다. 플랫폼 리드 필수 승인을 복구하는 대신 `scripts/verify_rnr_scope.py`를 신설해 로컬 `check.ps1`과 원격 `ci.yml` 양쪽에 배치하는 방식을 택했다.

`resolve_role` 함수는 CI 환경에서 브랜치명이 아닌 `PR_AUTHOR` 또는 `GITHUB_ACTOR`를 `CI_ACTOR_MAP`과 대조해 직무를 확정한다. 이어 `PR_HEAD_REF`의 접두사와 작성자 직무가 어긋나는 역할 사칭 시도가 감지되면 즉시 종료 코드 `1`로 차단한다.

```python
# scripts/verify_rnr_scope.py
    if is_ci:
        actor = os.getenv("PR_AUTHOR") or os.getenv("GITHUB_ACTOR") or ""
        role = CI_ACTOR_MAP.get(actor)
        if not role:
            ...
            sys.exit(1)

        # 브랜치명 교차 검증: 타 직무 브랜치 사칭(Role Spoofing) 차단
        head_ref = os.getenv("PR_HEAD_REF") or os.getenv("GITHUB_HEAD_REF") or ""
        branch_role = detect_role_from_branch(head_ref)
        if branch_role and branch_role != role:
            ...
            sys.exit(1)
        return role
```

로컬에서는 `.agent-role` 파일, 현재 Git 브랜치명, `AGENT_ROLE` 환경변수 순서로 직무를 판별하며 미인식 시 즉시 중단한다. 변경 파일 수집에서는 `git merge-base HEAD origin/main`을 기준점으로 삼아 타인 커밋 오탐을 없애고 `.gemini/**`, `.codex-build/**`, `build/**` 같은 예외 경로를 뺀 미추적 신규 파일까지 `RNR_WHITELIST`와 대조한다.

코딩 에이전트가 검증 스크립트를 우회하는 편법은 세 가지 경로로 나누어 방어했다. 첫째는 브랜치명 위조를 막는 `PR_AUTHOR` 교차 검증이다. 둘째는 에이전트가 타 직무 경계를 피하려다 `tests/` 밖에 `test_*.py`를 만들어 CI 수집에서 누락되던 문제를 로컬과 CI 정적 경로 검사로 차단한 조치다.

셋째로 에이전트가 로컬 상위 `.gitignore` 충돌을 회피하려 `--no-respect-gitignore` 플래그를 쓰던 우회 습관은 역설적으로 PR 본문 텍스트 차단을 배제해 방어했다. 본문 키워드까지 막으면 우회 사실 자체를 지워 감시 사각지대가 생기므로 우회 흔적은 동료 리뷰에 남기고 원격 CI가 항상 순정 `ruff`와 `pytest` 명령만 실행하도록 강제했다.

시크릿 차단은 플랫폼 전담인 `cloud-a`의 전 영역 허용 분기보다 먼저 `check_forbidden_secrets`를 실행해 `.env`, `*.pem`, `*.key`, `.aws/**` 파일 추적을 차단하며 `.env.example`만 통과시킨다. 다만 이 검사는 파일 경로 패턴 차단일 뿐 `gitleaks` 같은 코드 콘텐츠 스캐너는 도입되어 있지 않고 CI가 PR 브랜치의 스크립트를 실행하는 구조상 검증기 자체 변조는 `CODEOWNERS`와 브랜치 보호 설정으로 막아야 한다.

런타임 파편화를 없애기 위해 `scripts/*.js`와 `tests/unit/*.js` 파일 4종을 삭제하고 `scripts/get_my_tasks.py`와 `scripts/list_team_members.py`를 Python 3.12 표준 라이브러리만으로 재구현했다. 덕분에 팀원은 Node.js 없이 `uv`와 `gh` 두 도구만으로 모든 로컬 스크립트를 실행할 수 있다.

### 4.2. Windows PowerShell 외부 바이너리 종료 코드 은폐 해결과 메타 테스트

Linux POSIX 셸에서 `set -e`는 자식 프로세스가 0이 아닌 종료 코드를 반환하면 즉시 스크립트를 멈춘다. 반면 Windows PowerShell의 `$ErrorActionPreference = "Stop"`은 내부 cmdlet 오류만 가로채고 외부 PE 바이너리 종료 코드는 `$LASTEXITCODE` 변수에만 남긴 채 다음 줄을 계속 실행한다.

이 차이를 메우기 위해 `scripts/check.ps1`에서 외부 바이너리를 실행하는 직무 경계 검사, Ruff 린트, Ruff 포맷, Pytest 4개 단계 직후마다 `if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }` 가드를 넣었다. 참고로 테스트 파일 위치를 검사하는 `[1/5]` 단계는 PowerShell 내장 `Get-ChildItem`과 명시적 `exit 1`로 동작하므로 `$LASTEXITCODE` 트랩 대상에 포함하지 않았다.

검증 스크립트를 고치다가 종료 코드 가드를 실수로 빠뜨리는 회귀를 막으려고 `tests/unit/test_scripts.py`에 정적 메타 테스트 `test_check_ps1_contains_exit_code_guards`를 추가했다. 이 테스트는 `scripts/check.ps1` 원문을 읽어 4개 단계 문자열과 최소 4개 이상의 `exit $LASTEXITCODE` 구문 존재 여부를 CI에서 상시 점검한다.

### 4.3. Lambda 패키징 pip 백트래킹 차단과 리눅스 네이티브 바이너리 검증

`scripts/package_lambda.py`는 AWS Lambda Python 3.12 환경에 내장되지 않은 `pydantic`, `pydantic_core`, `typing_inspection` 등 5개 패키지를 `src/`와 함께 `orchestrator.zip`으로 묶는다. 무효한 플랫폼 타깃을 넣는 단위 테스트에서 1순위 `uv pip install`은 즉시 실패했지만 2순위 `pip` 폴백이 버전 제약 없는 `"pydantic"`을 받으면서 문제가 생겼다.

`pip`는 C-Extension이 포함된 최신 `pydantic` 2.x 휠을 찾지 못하자 과거 버전으로 역추적해 순수 파이썬 패키지인 `pydantic 1.10.26-py3-none-any.whl`을 설치하고 종료 코드 `0`을 반환했다. 그 결과 의존성 수집 단계에서 실패하지 않고 3단계 네이티브 바이너리 검사까지 넘어가 테스트가 기대한 예외와 어긋났다.

Docker 데몬 설치를 강제하는 대신 `uv`와 `pip` 호출 인자에 `"pydantic>=2.0"` 제약을 고정하고 `(target_dir / "pydantic_core").exists()` 확인을 성공 조건에 결합했다.

```python
# scripts/package_lambda.py
        cmd_pip = [
            sys.executable, "-m", "pip", "install",
            "--target", str(target_dir),
            "--platform", pip_platform,
            "--python-version", python_version,
            "--only-binary=:all:", "pydantic>=2.0",
        ]
        res = subprocess.run(cmd_pip, capture_output=True, text=True, check=False)
        if res.returncode == 0 and (target_dir / "pydantic_core").exists():
            return True
```

여기에 `validate_linux_native_binaries`가 번들 내부에서 Windows 전용 `.pyd` 파일을 차단하고 `pydantic_core/_pydantic_core*.so` ELF 라이브러리의 존재를 사후 검증한 뒤 ZIP 파일을 완성한다.

### 4.4. Fail-Closed 기반 `is_docs_only.py` 문서 전용 변경 판별기와 CI·로컬 연동

문서나 다이어그램만 수정했을 때 1,900여 개 전체 테스트와 Terraform 초기화가 매번 실행되는 지연을 줄이려고 `scripts/is_docs_only.py`를 도입했다. 반대로 코드가 섞였는데 테스트를 건너뛰는 사고를 막기 위해 철저히 Fail-Closed 기준으로 분류 순서를 세웠다.

`get_changed_files`는 `GITHUB_BASE_REF` 또는 `origin/main`과의 `git merge-base` 기준 커밋 변경분, 스테이징, 작업 트리, `.tmp-`를 뺀 미추적 파일까지 수집한다. 이어 `is_docs_only_file`은 `CRITICAL_CONFIG_FILES`, `CODE_DIRECTORIES`, `CODE_EXTENSIONS`에 걸리는 파일은 `docs/` 아래에 있더라도 즉시 `False`를 반환하며 화이트리스트 확장자만 통과시킨다.

변경 목록이 비어 있거나 `git` 조회 중 예외가 발생하면 `evaluate_changes`와 `main`은 안전하게 `"code_changed"`와 종료 코드 `1`을 돌려준다. 원격 `.github/workflows/ci.yml`과 로컬 `scripts/check.ps1`은 이 판별 결과를 받아 순수 문서 변경일 때만 Terraform 초기화와 Pytest 단계를 건너뛴다.

```yaml
# .github/workflows/ci.yml
      - name: Check Change Scope
        id: change_scope
        env:
          GITHUB_BASE_REF: ${{ github.base_ref }}
        run: |
          if uv run python scripts/is_docs_only.py; then
            echo "docs_only=true" >> "$GITHUB_OUTPUT"
            echo "순수 문서 변경만 감지되었습니다. 테라폼 초기화 및 단위 테스트를 스킵합니다."
          else
            echo "docs_only=false" >> "$GITHUB_OUTPUT"
            echo "코드 및 설정 변경이 감지되었습니다. 전체 테스트를 실행합니다."
          fi
```

---

## 5. 검증 및 회고

### 5.1. 프로젝트 당시 검증 기록 및 최종 저장소 재검증 근거

프로젝트 당시의 1차 검증 기록은 2026-09-17 경계 검증 도입 보고서에 남아 있다. 해당 시점에는 타 직무 침범, 역할 사칭, 미등록 계정, 정상 변경 4종의 결함 주입 테스트와 `check.ps1` 전체 회귀 테스트 217건을 통과했다.

이어 2026-10-08 배포 전 사전 검증 보고서에는 `scripts/package_lambda.py`가 만든 `orchestrator.zip` 2,603,646바이트 번들의 컨테이너 검증이 기록되어 있다. `public.ecr.aws/lambda/python:3.12` 컨테이너에서 `pydantic_core`와 `threat_orchestrator_handler`를 정상 로드해 `SUCCESS_LOAD_OK`를 출력했다. 같은 시점의 `check.ps1` 전체 회귀 테스트 800건도 통과했다.

이후 전체 저장소 테스트는 `check.ps1`과 `is_docs_only.py` 문서 표기 기준 1,907건으로 확장되었으며 최종 저장소에서는 `pytest --collect-only`로 1,939건이 수집된다. 다만 `is_docs_only.py` 상단 주석에 적힌 약 3분 절감 효과는 설계 배경 기록이며 문서 변경 시 전체 CI 전후 소요 시간은 별도로 실측하지 않았다.

이와 별도로 최종 저장소 스냅샷에서 하네스와 패키징 관련 4개 단위 테스트 파일을 선택해 다시 실행한 결과 총 74건이 모두 통과했다.

- `tests/unit/test_rnr_scope.py`: 직무별 화이트리스트 매칭과 CI `PR_AUTHOR` 강제, 역할 사칭 차단, 미등록 계정 차단, `cloud-a` 포함 시크릿 경로 차단 등 16건 통과.
- `tests/unit/test_scripts.py`: `get_my_tasks.py`의 열린 PR 차단과 직무 별칭 필터링, `check.ps1`의 `$LASTEXITCODE` 정적 메타 테스트 등 16건 통과.
- `tests/unit/test_is_docs_only.py`: 문서·자산 허용과 `docs/scripts/helper.py` 우회 경로 차단, 빈 변경 목록 `False` 반환 등 32건 통과.
- `tests/unit/test_lambda_package.py`: `typing_inspection` 포함 여부, `.pyd` 차단과 `.so` 검증, `python -S` 격리 임포트, 무효 플랫폼 입력 시 2단계 Fail-Closed 차단 등 10건 통과.

### 5.2. 현실적 회고 및 교훈

경계 침범 사고와 PowerShell 종료 코드 은폐, `pip` 백트래킹 결함은 문서 규칙만으로는 협업 경계와 실행 환경 차이를 막을 수 없다는 사실을 드러냈다. 이에 `verify_rnr_scope.py`, Python 단일 런타임, `$LASTEXITCODE` 전수 가드, `"pydantic>=2.0"` 제약 고정, `is_docs_only.py`를 하나의 검증 체인으로 결합해 로컬과 CI의 판정 일치성을 실증했다.

보안과 유지보수 측면의 경계도 분명히 확인되었다. 파일 경로 기반 시크릿 차단만으로는 소스 코드 내부 하드코딩 키를 탐지할 수 없으므로 `gitleaks` 같은 콘텐츠 스캐너 보강이 별도 과제로 남아 있으며 `verify_rnr_scope.py` 자체 변조를 막기 위한 `CODEOWNERS`와 브랜치 보호 설정 유지가 필수다.

또한 `CI_ACTOR_MAP`과 `RNR_WHITELIST`는 팀원 합류나 디렉터리 변경 시 수동 동기화가 필요하다. 실제로 테스트가 1,939개까지 늘어난 뒤에도 `check.ps1` 로그와 `is_docs_only.py` 주석에는 `1,907`이라는 숫자가 남아 있어 검증 스크립트 자체의 메타데이터도 변경 시점마다 함께 갱신해야 한다는 결론을 도출했다.
