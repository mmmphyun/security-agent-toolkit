---
title: "CloudShield: 실인프라 프로비저닝과 제어·데이터 평면 시차 실측"
slug: "proj-aleph-project-09-aws-provisioning-and-dataplane-verification"
description: "배포 전 3단계 로컬 사전 검증과 AWS 실인프라 프로비저닝을 거쳐 제어 평면 응답과 데이터 평면 패킷 차단 사이의 1,888ms 시차를 규명하고, 능동 탐침과 원자적 롤백 엔진으로 허위 성공 보고를 제거한 과정."
pubDate: 2026-12-15
category: "프로젝트/CloudShield 서버리스 보안 오케스트레이션"
tags: ["AWS", "Terraform", "Docker", "Trivy", "DataPlane", "CloudShield"]
status: "published"
---

## 1. 개요 및 프로젝트 배경

로컬에서 Moto 기반 가상 AWS 단위 테스트가 모두 통과하더라도 실제 클라우드 배포 직전에는 두 가지 공백이 남았다. Windows 개발 환경에서 패키징한 Lambda ZIP 아티팩트가 Linux x86_64 런타임에서 C-Extension을 정상 로드하는지 여부와 Terraform 선언이 실제 AWS API 제약을 통과하는지를 검증해야 했다.

여기에 더해 시드니 리전에 실제 VPC, EC2, DynamoDB, Lambda, ALB, WAFv2를 프로비저닝한 뒤 모의 침해 트래픽을 유입해 임계치 도달 기준 10초 이내 차단 목표를 실측해야 했다. 이 실측 과정에서 제어 평면 API의 성공 응답과 실제 데이터 평면 패킷 차단 시점 사이에 시차가 발생함을 확인했고 능동 탐침과 원자적 롤백 도구를 추가 구현했다.

---

## 2. 제어·데이터 평면 연동 및 시차 관측 흐름

실제 AWS 인프라에서 SSH 무차별 대입 공격이 유입된 뒤 Lambda 오케스트레이터의 제어 평면 호출, Slack 상황 전파, 공격자 측 데이터 평면 단절 관측, 그리고 기준선 보안 그룹 복구까지 이어지는 시간순 상호작용은 다음과 같다.

```mermaid
sequenceDiagram
    participant Attacker as 공격자 호스트
    participant Target as 대상 EC2 데이터 평면
    participant CW as CloudWatch Logs
    participant Lambda as Lambda 오케스트레이터
    participant EC2CP as AWS EC2 제어 평면
    participant Slack as Slack 웹훅 API
    participant Rollback as 복구 CLI

    Attacker->>Target: SSH 인증 실패 5회 누적 도달
    Target->>CW: auth.log 이벤트 수집 인입 +1.942s
    CW->>Lambda: Subscription Filter 트리거 +0.141s
    Lambda->>EC2CP: modify_instance_attribute 격리 SG 교체 요청
    EC2CP-->>Lambda: 제어 평면 교체 검증 완료 +1.506s
    Lambda->>Slack: 격리 완료 알림 카드 게시 임계치 대비 +5.182s
    Attacker-xTarget: 최초 무응답 SYN 관측 임계치 대비 +5.477s
    Note over Lambda,Target: 후속 보완으로 probe_socket_dropped 타임아웃 확증 추가
    Rollback->>EC2CP: restore_baseline_sg.py 기준선 SG 복구 1.740s
    Attacker->>Target: TCP 22 정상 재연결 확인
```

---

## 3. 기존 체계의 한계와 도전 과제: 모의 테스트와 실인프라 전파 지연의 간극

가상 AWS 테스트 환경은 Boto3 호출 규격과 Python 분기 논리를 빠르게 검증해 주지만 운영 환경의 물리 제약을 대신하지 못한다. Windows 호스트에서 의존성을 묶은 Lambda 패키지에 Windows DLL이 섞이거나 IAM 설명 문자열이 AWS API의 ASCII/Latin-1 정규식을 위반하면 실제 배포 단계에서 런타임과 프로비저닝이 즉시 실패한다.

실인프라에서 제어 평면 응답과 데이터 평면 집행이 어긋나는 현상은 훨씬 더 치명적이다. Boto3가 보안 그룹 교체나 WAF IPSet 갱신에 성공 응답을 돌려주더라도 해당 시각은 제어 평면이 변경 요청을 접수한 시점일 뿐 하이퍼바이저나 ALB 경로가 패킷을 즉시 폐기하기 시작한 시점은 아니다.

> 제어 평면 API의 200 OK 응답만으로 차단 완료를 확정하면 실제 패킷이 통과하는 전파 지연 구간에서 허위 성공 알림이 먼저 전송되는 보안 사각지대가 생긴다.

반복적인 모의 공격 실측을 수행하려면 테스트 직후 인스턴스와 WAF 상태를 안전하게 원복하는 도구도 필요했다. 특히 EC2 모듈의 `user_data_replace_on_change = true` 설정 때문에 인바운드 규칙 변경만으로 인스턴스가 재생성되거나 WAF 전파 지연 중에 API 삭제 완료만으로 트래픽 복구를 오판하는 위험을 함께 차단해야 했다.

---

## 4. 엔지니어링 의사결정 및 리팩터링

### 4.1. 배포 전 3단계 사전 검증과 실인프라 프로비저닝 결함 해결

실인프라 배포 전에 [패키징 하네스 개선 과정](/security-agent-toolkit/blog/proj-aleph-project-07-rnr-scope-guard-and-harness-evolution/)에서 구축한 `scripts/package_lambda.py`를 포함해 로컬 3단계 사전 검증 게이트를 실행했다.

먼저 `x86_64-unknown-linux-gnu` 타깃으로 빌드한 약 2.60MB 크기의 `orchestrator.zip`을 공식 `public.ecr.aws/lambda/python:3.12` Docker 컨테이너에 마운트해 `pydantic_core`와 `threat_orchestrator_handler`가 동적 링킹 오류 없이 임포트되는지 검증을 마쳤다.

이어 모의 `auth.log`와 Nginx 접근 로그 원문을 파서 및 룰 엔진에 역주입해 비실패 로그와 정상 경로의 오탐 0건을 확인했다. 마지막으로 `terraform validate`와 `trivy config` 정적 분석을 돌려 `CRITICAL`, `HIGH`, `MEDIUM` 취약점 0건을 검증했고 DynamoDB와 CloudWatch Logs의 AWS 관리형 기본 KMS 키 관련 `LOW` 2건만 데모 비용 제약상 유지하기로 했다.

정적 검증과 실배포 과정에서 세 가지 Terraform 결함도 손보았다. 먼저 `infra/terraform/modules/lambda/main.tf`에서 미선언 `aws_iam_policy.least_privilege.arn`을 참조하던 오타를 `aws_iam_policy.lambda_least_privilege.arn`으로 바로잡고 `tests/unit/test_remediation.py`에 정적 회귀 테스트를 추가했다.

AWS IAM Role과 Policy의 `Description` 필드가 한글 입력 시 `ValidationError: 400`을 일으키는 제약도 영문 ASCII 문자열로 정규화해 풀었다.

루트 `infra/terraform/main.tf`의 `quarantine_sg` 모듈에 `var.quarantine_traffic` 바인딩을 복원하는 작업도 병행했다. 동시에 `infra/terraform/variables.tf`의 `10.42.0.0/16` 전 대역 기본 송신 규칙을 패키지 설치와 로그 전송용 TCP 80과 443 규칙으로 교체했다.

모의 공격자 호스트의 공인 `/32` IP는 Git 평문 노출을 막기 위해 `.gitignore` 대상인 로컬 `terraform.tfvars`에만 분리 주입했다. `infra/terraform/modules/ec2/main.tf`가 `user_data_replace_on_change = true`를 선언하고 있어 테스트 중 인스턴스가 재생성되지 않도록 `terraform apply -target="module.quarantine_sg"`로 보안 그룹 규칙만 인플레이스 갱신했다.

### 4.2. 제어 평면 응답과 데이터 평면 패킷 차단 간 1,888ms 시차 규명

2026년 10월 14일 시드니 리전에서 실행한 SSH 무차별 대입 공격 실측은 공격자 호스트의 패킷 캡처, 타깃 서버의 CloudWatch Logs 수집 시각, Lambda 실행 로그, Slack API 타임스탬프를 대조해 종단간 흐름을 계측했다.

서버에 5회차 인증 실패가 기록된 13:47:48.911 KST를 기점으로 CloudWatch 수집 1.942초, Lambda 트리거 0.141초, Boto3 격리 SG 교체 검증 1.506초가 걸려 임계치 도달 후 3.589초 시점인 13:47:52.500에 제어 평면 변경이 끝났다.

그런데 13:47:54.092 KST에 Slack 알림이 게시된 뒤 0.296초가 지난 13:47:54.388 KST에서야 공격자 측 패킷 캡처에 최초 무응답 TCP SYN이 잡혔다. 임계치 도달 기준 최초 무응답 SYN까지는 5.477초로 10초 목표 범위 안에 들었으나 제어 평면 완료 후인 13:47:53.388에도 공격자의 정상 TCP 3-way handshake 탐침이 한 차례 더 성공했다.

첫 공격 패킷 송신 시점부터 계산하면 4회 실패가 먼저 누적되는 18.459초가 포함되어 총 23.936초가 소요되었다.

> 제어 평면 SG 교체 완료와 데이터 평면 최초 무응답 SYN 사이의 1,888ms 간극은 모두 하이퍼바이저 전파 지연이 아니라 탐침 주기와 계측 환경 제약이 결합된 관측 상한이다.

이 간극을 단일 계층 지연으로 과장하지 않기 위해 원인을 세 갈래로 분해했다. 첫째는 AWS 보안 그룹 메타데이터 반영과 실제 데이터 경로 패킷 필터링 적용 사이의 전파 지연으로 상태 저장 방화벽 특성상 규칙 변경이 기존 추적 연결이 아닌 신규 SYN 핸드셰이크부터 무응답 폐기하기 때문이다.

둘째는 1초 주기와 0.8초 소켓 타임아웃으로 동작한 공격자 탐침 스크립트에서 비롯된 최대 1초의 표본화 지연이다. 셋째로 공격자 WSL2 환경과 AWS·Slack 서버 간 NTP 시계 편차를 별도 계측하지 않아 밀리초 단위 절대 비교에는 오차 한계가 남는다.

이 제어·데이터 평면 괴리는 10월 16일 L7 웹 디렉터리 스캐닝 실측에서도 고스란히 재현되었다. 초기 모바일 테더링 환경의 출구 IP 분산, CloudWatch 이벤트 스키마의 `extractedFields` 허용 누락, `wafv2:GetWebACLForResource` 권한 오류를 차례로 해결한 뒤 고정 IP 환경에서 다시 계측했다.

Lambda는 1.399초 만에 IPSet 등록과 Slack 발송을 마쳤지만 실행 11.222초 뒤에도 HTTP 200 응답이 통과했다. 최초 HTTP 403 응답은 Lambda 시작 기준 18.197초, 첫 GET 기준 26.324초 뒤에 관측되었다.

다만 스캔 종료 약 3초, 10초, 20초, 30초 뒤에만 단발 HEAD 요청을 전송해 17:10:02의 200 응답과 17:10:09의 403 응답 사이에 약 7초의 탐침 공백이 남는다. 이 때문에 18.197초와 26.324초는 최초 403 관측 시점일 뿐 AWS `UpdateIPSet` 전파가 완료된 정확한 정책 활성화 순간이 아니다.

### 4.3. L4 소켓 능동 탐침과 L7 ALB-WebACL 결합 동기 검증 보완

제어 평면 API 성공만으로 차단 완료를 선언하던 허위 성공 문제를 해결하기 위해 `src/remediation/remediation.py`에 데이터 평면 확인과 리소스 결합 검증을 추가했다. L4 계층의 `quarantine_ec2_instance`는 격리 SG 교체 직후와 이미 격리된 상태의 멱등 재호출 경로 모두에서 `probe_socket_dropped`를 호출하며 `socket.create_connection` 또는 주입된 `socket_fn`으로 타깃 TCP 22 연결을 시도한다.

```python
    try:
        sock = connect_fn((target_host, port), timeout=timeout)
        ...  # sock.close() 후 미차단 판정
        return False
    except TimeoutError:
        return True
    except ConnectionRefusedError:
        return False
    except OSError:
        return False
```

AWS 보안 그룹은 허용되지 않은 인바운드 패킷에 TCP RST를 보내지 않고 조용히 폐기하므로 `TimeoutError`가 발생할 때만 물리적 격리가 적용된 `True`로 판정한다. 반대로 소켓 연결이 체결되거나 SSH 데몬 중지로 포트가 닫혀 `ConnectionRefusedError`가 돌아오면 `False`를 반환하며 네트워크 오류인 `OSError` 역시 동일하다.

기본 타임아웃은 비-VPC Lambda 환경에서 동일 리전 내 타깃 EC2 공인 IP로 통신하는 지연 특성을 고려해 10초 대응 예산을 넘기지 않도록 0.3초로 잡았다.

다만 이 탐침은 격리 전 도달 가능 여부를 사전 검증하지 않고 모든 `TimeoutError`를 `True`로 판정하는 구조적 한계를 안고 있다. 실제 `infra/terraform/modules/lambda/main.tf`의 오케스트레이터에는 `vpc_config`가 없고 Baseline SG도 TCP 22를 `10.42.0.0/16`과 승인된 공격자 `/32`에만 열어 둔다.

따라서 비-VPC Lambda 송신 IP 차단이나 사설 IP 폴백, 일시적 패킷 유실 상황에서도 타임아웃이 나면 거짓 양성이 발생할 수 있다. 반대로 실측된 1,888ms 전파 구간 중에 단발 0.3초 탐침이 성공해 연결이 체결되면 이미 격리 SG를 붙인 뒤에도 재시도 없이 `False`를 반환해 오케스트레이터의 DynamoDB 격리 마킹이 누락된다.

L7 계층에서는 타깃 ALB가 없거나 WebACL이 ALB에 연결되지 않은 상태에서 IPSet 등록만으로 차단 성공을 반환하는 결함을 줄였다. `infra/terraform/modules/alb/main.tf`와 루트 `aws_wafv2_web_acl_association`으로 ALB와 WebACL을 결합하고 `block_ip_wafv2`가 `TARGET_ALB_ARN`이나 `ALB_ARN` 지정 시 실제 WebACL 연결과 차단 규칙을 동기 검증하도록 고쳤다.

```python
    try:
        web_acl_res = waf_client.get_web_acl_for_resource(ResourceArn=target_alb_arn)
        web_acl = web_acl_res.get("WebACL")
        if not web_acl or not web_acl.get("ARN"):
            return False
        has_blocking_rule = False
        for rule in web_acl.get("Rules", []):
            ...  # Action의 "Block"/"block" 여부 확인
            statement = rule.get("Statement", {})
            ip_set_stmt = statement.get("IPSetReferenceStatement") or statement.get("ip_set_reference_statement")
            if not ip_set_stmt:
                continue
            stmt_arn = ip_set_stmt.get("ARN") or ip_set_stmt.get("arn", "")
            if ipset_name in stmt_arn or (ipset_id and ipset_id in stmt_arn):
                has_blocking_rule = True
                break
        if not has_blocking_rule:
            return False
    except ClientError:
        return False
```

이 검증 루프는 `ClientError`뿐 아니라 예기치 않은 예외에서도 `False`를 반환해 무결합 차단을 막는다. 다만 `TARGET_ALB_ARN`과 `ALB_ARN`이 모두 비어 있으면 이 검사 분기를 건너뛰는 Fail-Open 동작을 택해 배포 환경변수 누락 시 미결합 성공 보고가 재발할 수 있다.

실제 고정 IP 테스트에서 `get_web_acl_for_resource` 호출이 `AccessDeniedException`으로 실패한 원인을 추적해 `infra/terraform/modules/lambda/main.tf`의 IAM 정책도 보완했다. ALB 대상 WebACL 조회에는 `wafv2:GetWebACLForResource` 외에도 WebACL ARN 대상 `wafv2:GetWebACL`과 ALB ARN 대상 `elasticloadbalancing:GetLoadBalancerWebACL` 권한이 함께 필요하다는 공식 명세를 반영하고 정적 정책 테스트로 회귀를 막았다.

### 4.4. 원자적 인프라 롤백 엔진과 WAF 전파 지연 분리 계측

실측 직후 테스트베드를 정상 상태로 되돌리고 오탐 차단을 즉시 해제할 수 있도록 L4 복구 도구인 `scripts/restore_baseline_sg.py`와 L7 해제 도구인 `scripts/unblock_waf_ip.py`를 분리 구현했다.

`restore_baseline_security_group`은 대상 인스턴스의 보안 그룹 목록을 조회해 이미 기준선 SG만 단독 적용된 상태면 불필요한 쓰기 없이 `unchanged`를 반환한다. 다른 보안 그룹이 붙어 있으면 `modify_instance_attribute`로 교체한 직후 `describe_instances`를 동기 재조회해 추가 SG 잔존이나 불일치가 감지되면 `RuntimeError`와 비정상 종료 코드를 전파한다.

WAF 차단 해제는 제어 평면 갱신 시각인 `t_api_updated`와 데이터 평면 트래픽 복구 시각인 `t_restored`를 엄격히 분리해 계측하도록 `unblock_waf_ip_entry`와 `unblock_ip_wafv2`를 설계했다. `update_ip_set`은 동시 수정 충돌인 `WAFOptimisticLockException` 발생 시 최신 `LockToken`으로 최대 3회 재시도하며 `_find_covering_cidrs`로 대상 IP를 덮는 `/24` 같은 상위 CIDR 잔류 여부까지 교차 검사한다.

```python
    if should_verify_traffic and not unblock_all and source_ip:
        ...  # target_host_ip 정규화 및 actual_observed_ip 조회
        if not actual_observed_ip:
            should_verify_traffic = False
        else:
            observed_host_ip = normalize_single_ipv4(actual_observed_ip)
            if target_host_ip != observed_host_ip:
                should_verify_traffic = False
    ...  # unblock_ip_wafv2 실행 및 t_api_updated_iso 기록
    if not should_verify_traffic:
        ...  # status="api_updated", t_restored_iso=None 반환
    is_restored = verify_waf_traffic_restored(verify_url=verify_url, timeout=verify_timeout, poll_interval=poll_interval)
    if not is_restored:
        raise RuntimeError(...)
```

특히 `--verify-url`로 HTTP 2xx/3xx 복구를 폴링할 때는 `observed_source_ip`가 해제 대상 IP와 일치하는지 먼저 검증한다. 앞서 모바일 NAT 환경에서 출발지 IP가 달라져 200 응답이 섞여 들었던 실패를 반영해, 출발지 일치가 입증되지 않으면 HTTP 200이 돌아와도 `t_restored`를 비워 두고 제어 평면 갱신 사실만 기록한다.

반면 `scripts/unblock_waf_ip.py`의 CLI 진입점인 `main` 함수는 `observed_source_ip_fn` 자동 조회 콜백을 연결하지 않고 사용자가 넘긴 `--observed-source-ip` 값만 전달한다. 운영자가 실제 송신 IP를 수동으로 확인해 입력하지 않으면 `--verify-url`을 지정해도 `api_updated` 상태로 남아 트래픽 복구 시각은 미확정 상태가 된다.

또한 `verify_waf_traffic_restored`는 단조 시계 기반 마감 시각을 초과해 늦게 도착한 200 응답도 실패로 처리해 전파 지연 중 조기 복구 판정을 차단한다.

---

## 5. 검증 및 회고

### 5.1. 사전 검증, 실인프라 실측 및 단위 테스트 재실행 결과

검증 결과는 프로젝트 당시 보고서 기록과 글 작성 시점의 저장소 스냅샷 재실행으로 구분한다. 먼저 2026년 10월 8일 사전 검증 보고서 기준 `orchestrator.zip`은 공식 Linux Lambda 컨테이너에서 `pydantic_core`와 핸들러 임포트를 통과했다.

같은 보고서에서 노이즈가 포함된 `mock_auth_noisy.log` 13건 중 실패 6건 탐지 및 비실패 7건 무시, Nginx 3종 웹 공격 탐지 및 정상 트래픽 4건 오탐 0건, Terraform 구문 검증, Trivy 스캔, 로컬 회귀 테스트 800건을 모두 통과했다.

2026년 10월 13일과 14일 `ap-southeast-2` 실인프라 프로비저닝 및 SSH 실측 보고서 기준으로는 VPC, EC2, DynamoDB, Lambda, WAFv2 실배포와 CloudWatch Logs 인입을 확인한 뒤 공격자 측 1Hz 신규 연결 탐침 60회 중 24회 성공 후 36회 연속 타임아웃을 관측했다.

5회차 인증 실패 기준 격리 SG 검증까지 3.589초, Slack 게시까지 5.182초, 최초 무응답 SYN 관측까지 5.477초가 걸렸다. 이후 기준선 SG 롤백은 1.740초 만에 끝났으며 14:35:23.944 KST에 TCP 22 정상 재연결을 확인했다.

2026년 10월 16일 ALB와 WebACL을 결합한 고정 IP L7 재실측에서는 사후 3-30초 간격 단발 탐침 조건에서 Lambda 시작 기준 최초 HTTP 403 응답까지 18.197초, 첫 GET 요청 기준 26.324초가 기록되었다.

이와 별도로 글 작성 시점의 최종 저장소 스냅샷에서 관련 단위 테스트 4개 파일 총 135건(`test_restore_baseline_sg.py` 6건, `test_unblock_waf_ip.py` 9건, `test_lambda_package.py` 10건, `test_remediation.py` 110건)을 재실행해 모두 통과했다.

다만 이 단위 테스트들은 Moto 모의 AWS와 주입된 소켓·HTTP 프로브 함수를 사용하므로 실제 AWS 하이퍼바이저 및 리전 WAF 전파 지연 자체를 대신 검증하지는 않는다.

### 5.2. 현실적 회고 및 교훈

실인프라 검증을 거치며 클라우드 API의 정상 반환은 제어 평면의 상태 저장이 끝났음을 뜻할 뿐 데이터 평면의 패킷 차단이 완료되었다는 뜻이 아님을 실증했다. 초기 설계에서는 제어 평면 응답과 데이터 평면 집행을 동일시해 실제 차단보다 0.296초 앞서 격리 완료 알림을 보내는 역전 현상이 발생했고 능동 소켓 탐침, 리소스 결합 조회, 복구 폴링 분리로 허위 성공 보고를 없앴다.

운영 자동화의 현실적인 한계도 확인했다. `probe_socket_dropped`는 사전 도달성 검증 없이 모든 타임아웃을 격리 성공으로 판정해 비-VPC Lambda 환경에서 거짓 양성 위험이 따른다. 반대로 전파 지연 중 단발 탐침이 실패하면 이미 격리 SG가 적용된 뒤에도 DynamoDB 격리 마킹이 누락된다.

기존에 수립된 상태 저장 SSH 세션을 종료하지 못하는 점 역시 한계로 남는다. `block_ip_wafv2`는 `TARGET_ALB_ARN` 미주입 시 Fail-Open으로 동작하며 `unblock_waf_ip.py` CLI는 수동 `--observed-source-ip` 입력에 의존한다. 더불어 `-target="module.quarantine_sg"` 부분 배포로 `cloudshield_test` 계정이 누락된 `invalid user` 로그가 발생해 EC2 Instance Connect로 초기화 스크립트를 별도 동기화해야 했다.

결과적으로 모의 테스트의 통과만으로 배포 안전성을 보장할 수는 없다. 런타임 바이너리 호환성 검증, 제어·데이터 평면 상태 분리, 전파 지연과 계측 오차를 전제로 한 능동 확인 절차가 결합되어야 실인프라 보안 자동화의 신뢰성을 확보할 수 있다는 결론을 도출했다.
