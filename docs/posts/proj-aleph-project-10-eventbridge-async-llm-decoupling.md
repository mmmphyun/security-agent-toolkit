---
title: "CloudShield: EventBridge 비동기 분리로 10초 차단과 사후 LLM 분석 경계 격리"
slug: "proj-aleph-project-10-eventbridge-async-llm-decoupling"
pubDate: 2026-12-25
category: "프로젝트/CloudShield 서버리스 보안 오케스트레이션"
tags: ["EventBridge", "Bedrock", "Lambda", "AsyncDecoupling", "FaultIsolation", "CloudShield"]
description: "10초 차단 Lambda와 수십 초 소요 Bedrock 사후 분석을 EventBridge로 분리하고, 페이로드 상한 절단과 지연 임포트, 실행 시간 예산 제어 및 최소 권한 한계를 정리한다."
status: "published"
---

## 1. 개요 및 프로젝트 배경

CloudShield의 1차 대응 함수인 `CloudShield-Threat-Orchestrator`는 10초 타임아웃 안에서 로그 파싱, DynamoDB 상태 조회, L4 보안 그룹 격리와 L7 WAF 차단, 1차 Slack 알림까지 마쳐야 한다. 반면 Amazon Bedrock 기반 사후 심층 분석은 호출과 응답 파싱만으로 수 초에서 수십 초가 소요될 수 있다. 두 작업을 같은 Lambda 실행 컨텍스트에 묶어두면 추론 지연이나 API 제한이 실시간 차단 경로까지 멈춘다.

[이전 오케스트레이터 결함 격리 기록](/security-agent-toolkit/blog/proj-aleph-project-06-orchestrator-slack-fault-isolation/)에서는 1차 Slack 전송 실패가 차단 상태를 되돌리지 않도록 경계를 나눴다. 이 글은 그 다음 단계로, 10초 긴급 차단과 사후 LLM 분석을 EventBridge 이벤트 버스로 완전히 분리한 설계와 런타임 방어 로직을 다룬다.

구현 범위는 기능적 역할에 따라 나뉘었다. Amazon Bedrock 프롬프트 빌더와 정형 응답 파서는 분석 프롬프트 담당이, 2차 Slack Block Kit 카드 빌더와 전송 엔진은 알림 카드 담당이 구현했다. 이 글의 대상 범위는 두 경로를 잇는 EventBridge 규칙과 IAM 정책, 오케스트레이터의 이벤트 발행 함수, 비동기 분석 Lambda 워커 오케스트레이션, 그리고 결함 격리다.

- 1차 오케스트레이터: 차단 성공 확인 후 `Source="cloudshield.security"`, `DetailType="ThreatRemediated"` 이벤트를 발행하고 종료한다.
- 2차 분석 워커: `cloudshield-llm-analyzer`가 이벤트를 받아 Bedrock Converse API로 `apac.amazon.nova-micro-v1:0` 모델을 호출하고 여건이 되면 S3 보고서 생성과 2차 Slack 알림을 이어서 수행한다.

## 2. 비동기 이벤트 분리 및 호출 시퀀스

실시간 차단 경로와 사후 분석 경로의 실행 경계와 장애 격리 방향은 아래 시퀀스 다이어그램 하나로 요약된다. 모든 참여자는 실제 AWS 서비스나 외부 SaaS, 독립 Lambda 런타임이다.

```mermaid
sequenceDiagram
    participant CW as CloudWatch Logs
    participant Orch as Orchestrator Lambda (10s)
    participant Net as EC2 / WAFv2
    participant EB as EventBridge Default Bus
    participant Worker as LLM Analyzer Lambda (30s)
    participant BR as Amazon Bedrock
    participant S3 as S3 Reports Bucket
    participant Slack as Slack Webhook

    CW->>Orch: 압축 로그 배치 전달
    Orch->>Net: L4 격리 및 L7 /32 차단 집행
    Net-->>Orch: 조치 성공 반환
    Orch->>Slack: 1차 긴급 차단 알림
    Orch->>EB: PutEvents (ThreatRemediated, raw_logs 32KiB 제한)
    EB-->>Orch: 발행 결과 (실패해도 차단 유지)
    EB-->>Worker: 비동기 호출 (재시도 0회, 수명 60초)
    Worker->>BR: Converse 호출 (연결 2s, 읽기 20s, 시도 1회)
    BR-->>Worker: 정형 JSON 또는 원본 폴백
    opt 버킷 설정 및 잔여 시간 8,000ms 이상
        Worker->>S3: HTML 보고서 업로드 및 URL 발급
    end
    opt 잔여 시간 500ms 초과
        Worker->>Slack: 2차 분석 카드 (최대 5s 제한)
    end
```

1차 오케스트레이터가 차단 완료를 확인한 시점에서 제어 흐름과 실패 영향이 분리된다. EventBridge 발행 이후에는 2차 분석 워커가 Bedrock 지연이나 Slack 오류를 겪더라도 이미 반영된 L4 격리와 L7 WAF 차단 상태가 흔들리지 않는다.

## 3. 기존 체계의 한계와 도전 과제: 10초 차단 예산과 수십 초 추론의 충돌

실시간 차단과 LLM 추론을 하나의 함수에 동기 결합하면 응답 시간 목표가 곧바로 깨진다. 침해 대응 파이프라인은 10초 이내에 격리와 1차 전파를 끝내야 하지만 외부 추론 서비스는 일시적인 Throttling이나 긴 출력 생성 때문에 지연 변동이 크다. 추론을 기다리다 10초 타임아웃에 걸리면 뒤이은 차단 마킹이나 1차 관제 알림까지 끊어진다.

그렇다고 이벤트 버스만 사이에 둔다고 문제가 끝나지는 않는다. EventBridge `PutEvents`는 단일 엔트리 크기 상한이 256KB이므로 공격 원문 로그를 제한 없이 담으면 발행 자체가 실패한다. 또한 [계약 동결 기록](/security-agent-toolkit/blog/proj-aleph-project-01-contract-governance-harness/)에서 고정한 `IncidentReport`는 `extra="forbid"` 설정으로 미정의 필드를 거부하므로 원문 로그와 시각 정보를 함께 싣는 이벤트 페이로드를 그대로 검증하면 역직렬화가 실패한다.

분리된 워커 쪽에도 새 위험이 생긴다. Bedrock 장애나 429 제한이 발생할 때 EventBridge와 Lambda 기본 재시도 정책이 그대로 동작하면 실패한 호출이 반복 증폭된다. 여기에 30초 타임아웃 안에서 Bedrock이 최대 22초를 쓰고 나면 남은 실행 시간을 확인하지 않은 채 시작한 S3 업로드나 Slack HTTP 재시도가 함수 강제 종료로 이어진다.

## 4. 엔지니어링 의사결정 및 리팩터링

### 4.1. EventBridge 발행 규격, 비대칭 결함 격리 및 원문 로그 상한 절단

`src/remediation/orchestrator.py`의 `emit_threat_resolved_event`는 Web L7 분기와 SSH 분기 모두에서 `is_remediation_successful` 판정이 참일 때만 호출된다. 클라이언트가 외부 주입되지 않으면 연결 타임아웃 2초, 읽기 타임아웃 3초, `total_max_attempts=1` 설정으로 기본 EventBridge 클라이언트를 만든다. 호출에서 `ClientError` 등 예외가 발생하거나 응답의 `FailedEntryCount > 0`이 반환되어도 오류 로그만 남기고 `False`를 반환하여 기존 L4 및 L7 차단을 유지한다.

원문 로그는 `Detail` 직렬화 전에 `_bound_raw_logs_for_event`로 건수와 바이트를 제한한다. 줄 수는 50줄, 한 줄 길이는 4,096자, 전체 로그 바이트는 32KiB로 고정했다. 멀티바이트 UTF-8 문자가 바이트 절단 경계에서 깨져 역직렬화나 인코딩 오류를 내지 않도록 인코딩 후 슬라이싱하고 `decode("utf-8", errors="ignore")`로 복원한다.

```python
# src/remediation/orchestrator.py (L53-L76)
def _bound_raw_logs_for_event(raw_logs: list[str] | None) -> list[str]:
    # ... 빈 입력 및 str 타입 검사 생략
    bounded: list[str] = []
    remaining_bytes = MAX_RAW_LOG_BYTES_PER_EVENT
    for line in raw_logs[:MAX_RAW_LOG_LINES_PER_EVENT]:
        if remaining_bytes <= 0:
            break
        prefix = line[:MAX_RAW_LOG_LINE_CHARS]
        encoded = prefix.encode("utf-8")
        trimmed = encoded[:remaining_bytes].decode("utf-8", errors="ignore")
        if trimmed:
            bounded.append(trimmed)
            remaining_bytes -= len(trimmed.encode("utf-8"))
    return bounded
```

이 설계에는 현재 코드에 남아 있는 한계 세 가지가 있다. 첫째, 오케스트레이터는 `raw_logs`만 32KiB로 자르며 JSON 이스케이프나 보고서 본문을 포함한 전체 `Detail` 바이트가 EventBridge의 256KB 한도를 넘는지 직접 검사하지 않는다.

둘째, 생산자 측에서 미리 50줄과 32KiB로 자르기 때문에 하류 `llm_deep_analyzer.py`는 원본 로그 몇 줄이 버려졌는지 정확한 절단 건수를 알 수 없다. 셋째, Web L7 분기는 `active_events`와 현재 배치를 함께 모으지만 SSH 분기는 현재 배치의 `payload.logEvents` 중 해당 출발지 IP 로그만 담으므로 배치 간 분할된 SSH 실패 이력은 프롬프트에 모두 실리지 않는다.

또한 `PutEvents` 실패를 예외 없이 삼키는 구조이므로 별도 재시도나 경보가 없으면 사후 분석 누락을 조용히 놓칠 수 있다.

### 4.2. 불변 계약 역직렬화, 지연 임포트 및 워커 장애 폴백

오케스트레이터가 발행하는 `detail` 딕셔너리에는 `IncidentReport` 필드 외에도 `raw_logs`와 `pipeline_timestamps`가 함께 들어간다. 그런데 `IncidentReport`는 `model_config = ConfigDict(extra="forbid", frozen=True)`로 잠겨 있어 그대로 `model_validate`에 넘기면 검증 오류가 난다.

`src/remediation/llm_worker.py`의 `_parse_incident_report`는 `model_fields.keys()`에 있는 키만 추려 검증함으로써 데이터 계약을 완화하지 않고 확장 필드를 분리 수신한다.

```python
# src/remediation/llm_worker.py (L226-L246)
def _parse_incident_report(detail: Any) -> Any | None:
    incident_cls = _get_incident_report_class()
    # ... str 입력의 json.loads 처리 생략
    if isinstance(detail, dict):
        try:
            valid_keys = incident_cls.model_fields.keys()
            filtered_detail = {k: v for k, v in detail.items() if k in valid_keys}
            return incident_cls.model_validate(filtered_detail)
        except Exception as exc:
            # ... 경고 로깅 후 None 반환
            return None
    return None
```

공통 배포 번들을 오케스트레이터와 워커가 함께 쓰는 환경에서 초기 임포트 충돌과 불필요한 로딩을 줄이려고 지연 임포트를 적용했다. `_get_incident_report_class`는 `contracts.incident`를 호출 시점에 불러오고 `execute_bedrock_analysis`와 `send_deep_analysis_slack_alert`, S3 보고서 렌더러도 실제로 그 단계가 실행될 때만 모듈을 임포트한다.

`llm_analysis_handler`는 `analyze_incident_with_bedrock` 호환 래퍼 대신 `execute_bedrock_analysis`를 직접 호출해 보강 성공 여부인 `is_enhanced` 불리언을 돌려받는다.

Bedrock 호출은 `connect_timeout=2`, `read_timeout=20`, `retries={"mode": "standard", "total_max_attempts": 1}`, `maxTokens=2048`, `temperature=0`으로 제한한다. `client.converse` 호출 장애나 `_converse_response_text`의 봉투 검증 `ValueError`가 나면 `execute_bedrock_analysis`의 `except`가 예외를 잡아 `call_failed` 상태를 남기고 원본 `IncidentReport`와 `False`를 반환한다.

반면 JSON 형식·양식·보호 필드 검증 오류는 `src/detection/llm_deep_analyzer.py`의 `parse_bedrock_response_to_incident`가 내부에서 잡아 `parse_failed` 상태로 기록하고 원본 객체를 돌려준다. 이후 `execute_bedrock_analysis`는 `summary_ko`와 `recommendations` 변경 여부만 대조해 `is_enhanced=False`로 판정한다.

다만 두 가지 코드 불일치가 남아 있다. 모듈 독스트링에는 플랫폼 재시도와 DLQ 연동을 위해 미처리 예외를 전파한다고 적혀 있지만 실제로는 Bedrock·S3·Slack 실패를 모두 내부에서 격리하며 입력이 `dict`가 아닐 때만 `ValueError`를 올린다.

또한 워커 모듈에 정의된 `_extract_converse_text`는 현재 실행 경로에서 호출되지 않고 대신 분석 모듈의 `_converse_response_text`가 사용된다.

### 4.3. Lambda 잔여 실행 시간 예산 제어와 S3·Slack 단계별 보호

30초 타임아웃을 가진 분석 워커에서 Bedrock 읽기 타임아웃 20초와 연결 타임아웃 2초가 모두 소진되면 후속 단계에 남는 시간이 짧다. `_get_context_remaining_ms`는 `execute_bedrock_analysis` 내부가 아니라 Bedrock 호출이 끝난 직후 `llm_analysis_handler`에서 두 번 실행된다. 먼저 S3 상세 HTML 보고서 생성 직전에 잔여 시간이 `S3_MIN_REMAINING_BUDGET_MS`인 8,000ms 미만이면 보고서 업로드를 생략하고 2차 Slack 전송 예산을 지킨다.

S3 단계를 지나면 잔여 시간을 다시 읽어 `SLACK_DEADLINE_BUFFER_SECONDS`인 0.5초를 뺀 가용 예산을 구한다. 가용 예산이 0 이하이면 강제 종료를 피하기 위해 Slack 전송을 포기하고 양수일 때도 기본 상한인 5.0초와 가용 예산 중 작은 값으로 타임아웃을 잘라 넘긴다.

```python
# src/remediation/llm_worker.py (L401-L418)
    current_rem_ms = _get_context_remaining_ms(context)
    if current_rem_ms is not None:
        remaining_sec = current_rem_ms / 1000.0
        usable_budget = remaining_sec - SLACK_DEADLINE_BUFFER_SECONDS
        if usable_budget <= 0:
            # ... 경고 로깅 생략
            response["slack_notified"] = False
            return response
        slack_timeout = min(DEFAULT_SLACK_TIMEOUT_SECONDS, usable_budget)
    else:
        slack_timeout = DEFAULT_SLACK_TIMEOUT_SECONDS
```

이 방식은 Bedrock 이후 단계가 타임아웃 직전까지 끌려가 강제 종료되는 일을 막아준다. 반대로 `execute_bedrock_analysis` 자체는 `context`를 받지 않으므로 초기화가 길어지면 20초 읽기 타임아웃이 그대로 소진될 수 있다.

`send_llm_slack_alert`가 전체 제한 시간을 데몬 스레드 경계로 통제한다. 그래도 잔여 시간이 500ms 이하로 떨어진 사건에서는 2차 분석 카드가 발송되지 않은 채 `slack_notified=False`로 끝난다.

### 4.4. 재시도 폭풍 차단과 단일 모듈 내 최소 권한 IAM 경계

EventBridge 규칙 `cloudshield-threat-remediated-${var.environment}`, 타깃, 호출 권한, 비동기 호출 설정은 별도 모듈 디렉터리 없이 `infra/terraform/modules/lambda/main.tf` 한곳에 선언했다. 두 Lambda 함수가 동일한 `orchestrator.zip` 아티팩트를 참조하므로 배포 단위가 단순해지는 대신 코드 크기와 변경 반경이 묶인다.

Bedrock 지연이나 제한 오류가 반복 재호출로 증폭되지 않도록 재시도 횟수를 두 계층에서 모두 0으로 고정했다. Lambda 비동기 호출 설정인 `aws_lambda_function_event_invoke_config`와 EventBridge 타깃의 `retry_policy` 모두 `maximum_retry_attempts = 0`으로 두고 타깃 이벤트 수명도 60초로 제한했다.

```hcl
# infra/terraform/modules/lambda/main.tf (L374-L377, L400-L409)
resource "aws_lambda_function_event_invoke_config" "llm_analyzer_async" {
  function_name          = aws_lambda_function.llm_analyzer.function_name
  maximum_retry_attempts = 0
}
# ... aws_cloudwatch_event_rule "threat_remediated" (L382-L398) 생략
resource "aws_cloudwatch_event_target" "llm_analyzer" {
  # ... rule, target_id, arn 바인딩 생략
  retry_policy {
    maximum_retry_attempts       = 0
    maximum_event_age_in_seconds = 60
  }
}
```

IAM 역할은 실행 주체별로 분리했다. 오케스트레이터는 `arn:aws:events:${region}:${account}:event-bus/default` 대상 `events:PutEvents` 권한만 추가로 갖는다. 반면 워커 정책에는 `ec2:ModifyInstanceAttribute`, `wafv2:UpdateIPSet`, `dynamodb:UpdateItem` 권한을 넣지 않았으며 CloudWatch Logs 쓰기, `bedrock:InvokeModel`, X-Ray Active Tracing 쓰기, 그리고 버킷 ARN이 주어질 때만 활성화되는 S3 `PutObject`·`GetObject` 권한만 부여했다.

다만 현재 Terraform 코드 기준의 보안과 운영 공백도 숨기지 않고 남긴다. 첫째, `aws_cloudwatch_event_target`과 `aws_lambda_function_event_invoke_config` 어느 쪽에도 DLQ 설정이 없어 재시도 0회로 탈락한 이벤트가 자동 복구 큐에 보존되지 않는다. 둘째, 워커에 `reserved_concurrent_executions` 상한이 없어 다수 위협이 몰리면 Bedrock 호출이 병렬로 늘어날 수 있다.

셋째, `BedrockInvokeModel` 정책은 `foundation-model/*`(리전·모델 ID 와일드카드)와 현재 리전·계정 범위의 `inference-profile/*`(프로파일 ID 와일드카드)를 함께 열어 두어 Nova Micro 모델만 허용하도록 조이지 않은 상태다. CloudWatch Logs 권한 ARN 역시 리전과 계정 위치에 `*:*`를 사용하고 있다.

## 5. 검증 및 회고

### 5.1. 보고서 시점 기록과 현재 저장소 재실행 검증 분리

프로젝트 당시 문서 기록과 글 작성 시점의 저장소 재실행 결과를 시점별로 분리해 정리한다.

- 2026-10-21 구현 문서 기록: `emit_threat_resolved_event` 발행 스키마, 통신 실패 시 차단 유지, 워커 결합 단위 테스트 구성을 기록했다. 당시 문서는 워커가 `analyze_incident_with_bedrock`를 호출한다고 적었으나 현재 코드는 보강 성공 플래그를 받기 위해 `execute_bedrock_analysis`를 직접 호출한다.
- 2026-10-23 배포 및 정적 감사 보고서 기록: 시드니 리전 `ap-southeast-2` 배포 기준으로 EventBridge 규칙 `cloudshield-threat-remediated-dev`, 워커 `cloudshield-llm-analyzer`, 공통 번들 `orchestrator.zip` 2,732,318바이트(2.73MB) 구성을 남겼다. 보고서 기준 `trivy config infra/terraform/modules/lambda`는 HIGH와 CRITICAL 결함 0건, `terraform validate`는 통과로 기록되어 있다.
- 테스트 성격과 실측 한계 구분: 같은 보고서의 시나리오 1과 시나리오 2 종단 간 항목은 `tests/unit/` 안에서 Moto와 `MagicMock`으로 EventBridge·Bedrock·Slack을 모의해 검증한 단위 통합 테스트이며 라이브 AWS 종단 간 테스트가 아니다. 같은 날짜의 별도 관측 보고서에서는 동일 사건 ID와 공통 X-Ray TraceId로 1·2차 Slack 카드가 연속 게시된 기록을 확인했으나 EventBridge 발행 상세 로그와 개별 Bedrock 추론 시간은 수집되지 않아 전체 10초 SLA는 미평가 상태였다.
- 2026-12-25 캐시 저장소 재실행 결과: 현재 스냅샷에서 `uv run python -m pytest`로 `tests/unit/test_remediation.py` 내 EventBridge·워커·발행 관련 13건, `tests/unit/test_scenario1_e2e.py` 비동기 파이프라인 1건, `tests/unit/test_scenario2_e2e.py` 비동기 파이프라인 1건, `tests/unit/test_report_renderer.py` 잔여 시간 제어(`-k "remaining or budget or slack_timeout"`) 5개 함수·파라미터 전개 11건 등 총 26건을 재실행해 모두 통과했다. 환경 의존 단발 소요 시간은 기재하지 않는다.
- 미실행 항목: 이번 작성 환경에서는 `terraform validate`, `trivy config`, `scripts/package_lambda.py` 번들 재빌드, 라이브 AWS Bedrock 호출을 실행하지 않았으며 캐시 저장소에도 `orchestrator.zip`은 포함되어 있지 않다.

### 5.2. 현실적 회고 및 교훈

10초 안에 끝나야 하는 차단 경로와 수십 초가 걸릴 수 있는 LLM 분석 경로를 EventBridge로 갈라놓은 설계가 런타임 수명 주기와 장애 반경을 실제로 분리한다는 점을 코드와 테스트로 실증했다. `emit_threat_resolved_event`가 발행 실패를 격리해 차단 상태를 지키고 워커가 `extra="forbid"` 계약을 유지한 채 필드를 선별 검증하며 Bedrock 이후 잔여 시간으로 S3와 Slack 타임아웃을 캡핑하는 구조는 단일 함수 결합 대비 실패 원인이 훨씬 명확하다.

동시에 문서와 코드 사이의 간극과 남아 있는 공백도 확인했다. 재시도 0회 설정과 `PutEvents` 실패 격리는 재시도 폭풍과 차단 롤백을 막아주지만 DLQ 부재와 무음 실패 때문에 이벤트 유실 감지가 약해지는 트레이드오프를 만든다.

또한 `raw_logs` 바이트만 자르고 전체 `Detail` 크기를 검사하지 않는 점, `BedrockInvokeModel` ARN에 와일드카드가 남은 점, 원문 절단 건수가 하류 프롬프트에 이어지지 않는 점은 현재 구조의 명확한 경계다. 결국 비동기 분리의 유효성은 "느린 호출을 떼어냈다"는 선언이 아니라, 페이로드 상한, 잔여 시간 예산, 재시도 정책, IAM 범위를 실제 코드 수준에서 대조하고 공백까지 드러낼 때 완성된다는 결론을 도출했다.
