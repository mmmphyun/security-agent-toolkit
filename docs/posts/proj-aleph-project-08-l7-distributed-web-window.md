---
title: "CloudShield: Web L7 분할 로그 탐지를 위한 DynamoDB 분산 윈도우와 무음 실패 제거"
slug: "proj-aleph-project-08-l7-distributed-web-window"
pubDate: 2026-12-11
description: "CloudWatch Logs 분할 배치 환경에서 Nginx L7 웹 공격을 놓치지 않기 위해 DynamoDB 슬롯 청킹과 양방향 3-버킷 슬라이딩 윈도우를 구현하고, IAM 암묵적 호출 폴백과 저장소 무음 실패를 제거한 과정을 정리한다."
category: "프로젝트/CloudShield 서버리스 보안 오케스트레이션"
tags: ["AWS", "Lambda", "DynamoDB", "SlidingWindow", "WAFv2", "CloudShield"]
status: "published"
---

## 1. 개요 및 학습 개념 요약

CloudWatch Logs 구독 필터는 짧은 시간에 발생한 Nginx 웹 접근 로그를 여러 Lambda 호출 배치로 나누어 전달한다. 이전 [CloudShield 인증 실패 누적 윈도우 동시성 벤치마크 글](/security-agent-toolkit/blog/proj-aleph-project-05-auth-window-concurrency-benchmark/)에서 다룬 SSH 인증 카운터는 계정별 실패 횟수만 누적했다. 반면 Web L7 디렉터리 열거 탐지는 10초 시간창 안에서 의심 경로 5개 이상과 401, 403, 404 실패 경로 3개 이상을 동시에 만족해야 한다.

단일 배치만 전달받는 무상태 함수나 컨테이너 내부 `dict` 메모리로는 3건과 2건으로 쪼개진 4초 구간 스캔 공격을 합산할 수 없다. 본 작업에서는 Nginx 로그 원문과 타임스탬프를 DynamoDB에 영속 집계하는 `WebAttackWindow`를 구현했다. 또한 [CloudShield 위협 오케스트레이터 파이프라인 결합과 결함 격리 글](/security-agent-toolkit/blog/proj-aleph-project-06-orchestrator-slack-fault-isolation/)의 결함 격리 원칙을 확장해 저장소 장애가 정상 응답으로 숨겨지는 무음 실패를 제거했다.

## 2. 전체 산출물 구조 및 파이프라인 체계

분산된 두 Lambda 실행 컨테이너가 DynamoDB `WebAttackWindow` 테이블을 매개로 분할 배치를 합산하고 AWS WAFv2 차단 또는 재처리 예외를 분기하는 흐름은 다음과 같다.

```mermaid
sequenceDiagram
    autonumber
    participant CW as CloudWatch Logs
    participant L1 as Lambda 컨테이너 1
    participant L2 as Lambda 컨테이너 2
    participant DDB as DynamoDB WebAttackWindow
    participant WAF as AWS WAFv2 IPSet

    CW->>L1: 1차 배치 전달 (404 요청 3건)
    L1->>DDB: update_item (WEB#버킷#슬롯 list_append)
    L1->>DDB: get_item (3-버킷 슬롯, ConsistentRead=True)
    DDB-->>L1: 누적 3건 반환 (임계치 미달)

    CW->>L2: 2차 배치 전달 (404 요청 2건)
    L2->>DDB: update_item (동일 파티션 키 append)
    L2->>DDB: get_item (3-버킷 슬롯, ConsistentRead=True)
    DDB-->>L2: 병합 5건 반환 (10초 임계치 충족)
    L2->>WAF: /32 IP 차단 등록
    L2->>DDB: clear_ip 최근 버킷 이력 delete_item 삭제

    alt DynamoDB 쓰기/읽기 실패 또는 5개 슬롯 고갈
        Note over L2: PersistenceError 예외 전파로 런타임 비정상 종료
    end
```

## 3. 기존 체계의 한계와 도전 과제: 무상태 분할 배치와 저장소 무음 실패

초기 오케스트레이터는 웹 접근 로그 상태를 Lambda 프로세스 내부 `dict`로만 유지했다. CloudWatch Logs 버퍼링 정책으로 4초 내 발생한 5회의 404 스캔 요청이 3건과 2건으로 나뉘어 다른 Lambda 컨테이너에 도착하면 상태가 공유되지 않았다. 그 결과 임계치에 도달하지 못해 차단이 한 번도 일어나지 않았다.

공유 저장소로 DynamoDB를 연결한 뒤에도 세 가지 분산 환경 결함이 연쇄로 드러났다. 단일 키에 로그 원문을 계속 `list_append`하면 DynamoDB 항목 크기 상한인 400KB를 넘어 `ValidationException`이 발생하며 이후 쓰기가 모두 막혔다.

또한 Boto3 리소스 모델의 암묵적 `DescribeTable` 권한 누락이 광범위 `except Exception`에 삼켜져 인메모리 폴백으로 조용히 전환되었다. 오케스트레이터 역시 DB 오류를 내부 목록에만 적고 `200 OK`를 반환해 Lambda 비동기 재시도 경로를 무력화했다.

여기에 시간창 절단 기준 결함까지 겹쳤다. `get_active_events` 초기 구현은 저장된 전체 이벤트의 최대 시각인 `anchor_time`을 기준으로 10초 이전 데이터를 일괄 잘라냈다. 그 결과 15초 시점의 정상 `/health` 요청이 먼저 저장된 상태에서 0-1초에 발생한 지연 공격 배치가 뒤늦게 도착하면 평가 단계에 넘어가기도 전에 삭제되었다.

## 4. 엔지니어링 의사결정 및 리팩터링

### 4.1. 10초 시간 버킷 파티셔닝과 400KB 상한 회피 슬롯 청킹

SSH 인증 윈도우는 계정별 실패 횟수 정수만 누적하면 된다. 반면 Web L7 탐지 엔진 `evaluate_web_rules`는 고유 경로와 HTTP 상태 코드를 함께 검사하므로 로그 원문 문자열 자체를 보존해야 한다. 단일 DynamoDB 항목에 로그 원문을 무제한 누적하면 정상 트래픽이 몰리는 IP에서 400KB 상한에 도달해 공격 탐지가 함께 마비된다.

이를 피하기 위해 파티션 키를 `WEB#{target_identifier}#{source_ip}#{bucket_id}[#{slot}]` 구조로 설계했다. `bucket_id`는 `int(timestamp_epoch) // 10`으로 10초 단위 시간 버킷을 나눈다. `expire_at = (bucket_id + 3) * 10`으로 30초 TTL 자동 만료를 설정해 별도 정리 배치 없이 저장 공간을 회수한다.

단일 10초 버킷 안에서도 요청이 폭주해 `ValidationException` 크기 초과 오류가 나면 슬롯 인덱스를 0에서 4까지 올리며 다음 항목으로 넘기는 슬롯 청킹을 적용했다.

```python
for slot in range(MAX_SLOTS_PER_BUCKET):
    target_key = self._get_target_key(target_identifier, source_ip, bucket_id, slot=slot)
    try:
        self._table.update_item(
            Key={"target_key": target_key},
            UpdateExpression="SET events = list_append(if_not_exists(events, :empty), :new_entry), expire_at = :exp, last_seen = :now",
            # ExpressionAttributeValues (:new_entry, :empty, :exp, :now) 생략
        )
        persisted = True
        break
    except ClientError as exc:
        err_code = exc.response.get("Error", {}).get("Code", "")
        err_msg = exc.response.get("Error", {}).get("Message", "")
        if err_code == "ValidationException" and ("exceeded" in err_msg.lower() or "size" in err_msg.lower()):
            continue
        last_client_error = exc
        break
```

최대 슬롯 수를 `MAX_SLOTS_PER_BUCKET = 5`로 제한한 이유는 단일 공격 IP의 무제한 키 생성으로 읽기 비용이 폭증하는 상황을 막기 위해서다. 5개 슬롯이 모두 가득 차 `persisted`가 거짓으로 남으면 `add_event`는 방금 추가한 로컬 인메모리 캐시 항목을 즉시 롤백한 뒤 `PersistenceError`를 발생시킨다.

### 4.2. Boto3 암묵적 DescribeTable 제거와 Terraform 최소 권한 정합화

최소 권한 원칙에 따라 Lambda 실행 역할에 데이터 평면 액션인 `GetItem`, `PutItem`, `UpdateItem`, `DeleteItem`만 부여했을 때 예기치 않은 인메모리 퇴행이 발생했다. Boto3의 `Table` 리소스 객체 자체는 실제 요청 전까지 API를 호출하지 않는 지연 바인딩 구조다. 그러나 초기 구현의 초기화 단계에서 테이블 메타데이터를 읽는 `Table.load()` 호출이 암묵적으로 `dynamodb:DescribeTable`을 유발했고 `AccessDeniedException`이 포괄 예외 처리기에 잡혀 DynamoDB 연결이 꺼졌다.

코드와 인프라 양쪽에서 원인을 함께 차단했다. `WebAttackWindow.__init__`은 `Table.load()` 호출을 제거하고 `self._dynamodb.Table(self.table_name)` 객체 바인딩만 수행해 `DescribeTable` 권한이 없어도 `_use_dynamodb = True`를 유지하도록 수정했다.

동시에 Terraform Lambda 모듈 `infra/terraform/modules/lambda/main.tf`의 `DynamoDBWindowAccess` 인라인 정책에도 대상 테이블 ARN으로 한정해 `dynamodb:DescribeTable`을 명시했다. 다만 초기화 시점에 `boto3.resource("dynamodb")` 생성 자체가 실패하면 `_use_dynamodb`가 `False`로 남는 한계는 존재하므로 런타임 환경 변수와 IAM 정책 정합성 회귀 테스트를 함께 유지한다.

### 4.3. 강한 일관성 읽기와 참조 시각 기준 양방향 10초 구간 복원

분할 배치가 수초 간격으로 서로 다른 Lambda 컨테이너에 들어올 때 기본 최종 일관성 읽기를 쓰면 직전 컨테이너가 쓴 로그를 후속 컨테이너가 놓칠 수 있다. 또한 미래 버킷 요청이 먼저 도착하고 과거 버킷 요청이 뒤늦게 도착하는 순서 역전 상황에서는 과거 방향 2-버킷 조회만으로는 10초 연속 구간을 합칠 수 없다.

이에 `get_active_events`는 `cur_bucket - 1`, `cur_bucket`, `cur_bucket + 1`의 3개 인접 버킷과 활성 슬롯을 `ConsistentRead=True`로 조회하도록 확장했다. 아울러 기존 `anchor_time` 단일 최댓값 기준 자르기 대신 현재 평가 대상 이벤트 시각인 `ref_time`을 기준으로 양방향 10초 구간을 반환했다. 그 결과 `evaluate_web_rules`의 투 포인터 탐색이 밀집 공격 구간을 전수 검사할 수 있게 되었다.

```python
cur_bucket = self._get_bucket_id(ref_time)
for b_id in (cur_bucket - 1, cur_bucket, cur_bucket + 1):
    for slot in range(MAX_SLOTS_PER_BUCKET):
        target_key = self._get_target_key(target_identifier, source_ip, b_id, slot=slot)
        try:
            res = self._table.get_item(Key={"target_key": target_key}, ConsistentRead=True)
            item = res.get("Item")
            if not item:
                if slot > 0:
                    break
                continue
            # 이벤트 역직렬화 및 seen_ids 중복 제거 생략
        except ClientError as exc:
            raise PersistenceError(f"DynamoDB 웹 공격 이력 조회 실패 (key={target_key}): {exc}") from exc

low_bound = ref_time - self.window_seconds
high_bound = ref_time + self.window_seconds
active_entries = [e for e in merged_entries if low_bound <= e.timestamp_epoch <= high_bound]
```

슬롯 1 이상에서 빈 항목을 만나면 해당 버킷의 나머지 슬롯 조회를 `break`로 조기 종료해 불필요한 `GetItem` 왕복을 줄였다. 반면 슬롯 0은 400KB 포화가 아니라 빈 버킷일 수도 있으므로 `slot == 0`에서는 `continue`로 다음 버킷 조회를 이어간다.

### 4.4. 배치 내 개별 IP 격리와 PersistenceError 명시 전파

오케스트레이터 한 배치에는 여러 출발지 IP의 요청이 섞여 들어온다. 특정 IP의 DynamoDB 쓰기나 읽기가 실패했다고 해서 같은 배치 안의 다른 IP가 보낸 `/../../etc/passwd` 경로 탈출 공격까지 차단을 멈추면 보안 공백이 생긴다.

이를 막기 위해 `threat_orchestrator_handler`는 반복문 내부에서 `PersistenceError`를 잡아 `response["persistence_errors"]` 목록에 기록한 뒤 다음 이벤트 처리를 계속한다. 루프가 끝나고 정상 IP에 대한 WAFv2 차단 집행까지 완결한 시점에 미처리 저장소 오류가 남아 있으면 `PersistenceError`를 상위로 다시 발생시킨다.

```python
    except PersistenceError as exc:
        logger.error("웹 이벤트 윈도우 영속화 실패 격리 (IP=%s, EventID=%s): %s", source_ip, event_id, exc)
        response.setdefault("persistence_errors", []).append(f"{source_ip}:{event_id}")
        continue
# ... active_events 조회 및 WAF 차단/Slack 알림 처리 ...
if response.get("persistence_errors"):
    failed_keys = ", ".join(response["persistence_errors"])
    raise PersistenceError(
        f"DynamoDB 윈도우 영속화/조회 실패로 Lambda 재처리 신호 전달: [{failed_keys}]"
    )
```

이 구조 덕분에 정상 경로의 즉각 차단은 훼손하지 않으면서도 저장소 실패 배치에 대해서는 Lambda 런타임이 비정상 종료를 인식해 비동기 재시도 경로를 타도록 보장할 수 있다. 반대로 차단 완료 뒤 이력을 지우는 `clear_ip`의 `delete_item` 실패는 보안 차단 결과에 영향이 없으므로 예외를 전파하지 않고 30초 TTL 만료에 위임했다.

## 5. 검증 및 회고

### 5.1. 검증 결과 및 시점별 근거 분리

2026-10-07 마일스톤 검증 보고서 기준으로 Ruff 린트와 포매터 109개 파일 검사 및 Moto 가상 분산 테스트베드 기반 Pytest 단위·계약 테스트 683건이 전수 통과했다. 당시 검증에서는 독립된 두 런타임 간 3+2 분할 배치 차단, 400KB 버킷 포화 시 슬롯 오버플로 차단, 동일 버킷 및 버킷 경계 순서 역전 차단을 확인했다. 또한 쓰기·읽기·슬롯 고갈 시 `PersistenceError` 전파와 15초 정상 요청 선인입 후 0-1초 지연 스캔 및 단일 `/.env` 탐색 차단도 함께 통과했다.

이와 별도로 최종 저장소 스냅샷에서 `tests/unit/test_remediation.py` 내 웹 윈도우와 `DescribeTable` 정책 정합성 관련 단위 테스트 28건을 필터링해 재실행한 결과 모두 통과했다. 다만 모든 단위·통합 검증은 Moto 가상 AWS 목 환경에서 수행했으므로 실제 운영 트래픽의 동시 쓰기 경합이나 CloudWatch 구독 필터 실부하 지연은 측정하지 않았다.

구현 범위 측면의 운영 한계도 남아 있다. 버킷당 최대 5개 슬롯을 초과하는 극단적 플러딩 상황은 `PersistenceError` 재처리 대상으로 남는다. 아울러 Terraform 모듈 `infra/terraform/modules/lambda/main.tf`의 `aws_lambda_function.orchestrator`에는 `dead_letter_config`가 아직 연결되어 있지 않아 재시도 소진 이후 사후 격리 큐로 적재하는 경로는 별도 구성이 필요하다.

### 5.2. 현실적 회고 및 교훈

예외를 넓게 잡아 인메모리 폴백이나 `200 OK` 정상 응답으로 덮는 방어 코드는 겉으로 안정적으로 보이지만 실제로는 IAM 권한 누락과 분산 상태 유실을 숨긴다. 분산 환경에서는 개별 IP 차단 트랜잭션의 격리를 유지하되 저장소 영속화 실패만큼은 명시적으로 예외를 전파해야 `PersistenceError` 기반 Lambda 비동기 재시도 트리거 조건을 확보할 수 있다는 점을 실증했다.

또한 시간 윈도우 설계에서 전역 최댓값 1개에 의존해 데이터를 먼저 잘라내면 순서 역전과 정상 트래픽 혼재 시 과거 공격 이력이 소실된다는 한계를 확인했다. 상태 저장소는 참조 시각 기준 양방향 후보 구간을 일관성 있게 보존하고 실제 임계치 판정은 투 포인터 시그니처 엔진에 일임하는 역할 분리가 분산 탐지 정확도를 보장한다는 결론을 도출했다.
