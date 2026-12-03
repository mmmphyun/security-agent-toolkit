---
repo: "https://github.com/mmmphyun/careledger-saas"
topic: "단일 기관 비공개 경계와 Java 21·Spring Boot 3.4 다기관 SaaS 전환, FORCE RLS 이중 격리 및 Redis 세션 차단"
tags: ["SpringBoot", "PostgreSQL", "RLS", "MultiTenancy", "Redis", "Security", "CareLedger"]
---

# 프로젝트 제목: CareLedger — Spring Boot 3.4 다기관 SaaS 전환, FORCE RLS 이중 격리 및 즉시 세션 차단

## 1. 프로젝트 시작 배경 및 문제 정의 (Why)
- **실운영 보안 경계와 아키텍처 확장 요구:** 단일 지역아동센터 실운영 시스템(v1)은 아동 개인정보와 기관 운영 보안을 위해 비공개로 유지해야 했다. 현장 도메인을 전국 100-500개 센터가 공용으로 쓰는 다기관 SaaS 백엔드 코어(`careledger-saas`, v2)로 재설계하며 세 가지 핵심 과제가 생겼다.
- **기술 스택 전환의 이유:** v1(Python/FastAPI)은 단일 센터의 AI 일지 초안과 HWPX 파서 연동에 적합했다. 반면 다기관 정산·감사 코어는 선언적 트랜잭션(`REQUIRES_NEW` 독립 커밋), Command(JPA)와 Query(MyBatis) 분리, Dual `SecurityFilterChain`, 국내 공공 도메인 운영 표준 정합성이 요구되어 Java 21 + Spring Boot 3.4를 선택했다.

## 2. 주요 설계 의사결정 및 기술 스택 선정 (Architecture & Trade-offs)
- **Shared Schema(`center_id`) + App·PostgreSQL `FORCE RLS` 이중 격리:**
  - 애플리케이션 계층(`TenantContext` ThreadLocal + Hibernate `@Filter` + `TenantMyBatisInterceptor`)과 DB 계층(PostgreSQL Row-Level Security)을 함께 적용했다.
  - 마이그레이션 계정(`careledger_migrator`)과 런타임 계정(`careledger_app`, `NOSUPERUSER NOBYPASSRLS`)을 분리하고 `FORCE ROW LEVEL SECURITY`를 활성화해 소유자 우회나 SQL 필터 누락 시에도 교차 테넌트 조회를 DB가 차단한다.
- **Command(JPA)와 Query(MyBatis) 엄격 분리:**
  - 상태 변경(아동 등록, 출결 Upsert, 결재 `@Version`·시퀀스 `PESSIMISTIC_WRITE`)은 JPA 엔티티로 보호하고, 대용량 정산·감사 통계는 MyBatis XML 단일 SQL로 분리했다.
- **Dual `SecurityFilterChain`과 Redis `user:revoked-before` 즉시 차단:**
  - Stateless REST API(`/api/**`, Bearer JWT / `X-Kiosk-Device-Token`)와 SSR 콘솔(`/admin/**`, `/kiosk/**`, HttpOnly Cookie JWT + `X-XSRF-TOKEN`)을 분리했다.
  - `CENTER_ADMIN`이 직원 계정을 변경·정지하면 Redis `user:revoked-before` 타임스탬프를 갱신해 만료 전 Access/Refresh 토큰을 밀리초 단위로 무효화한다.

## 3. 핵심 기술적 난관 및 트러블슈팅 (Challenges & Breakthroughs)
- **`REQUIRES_NEW` 감사 로그의 테넌트 컨텍스트 유실과 풀 고갈 위험:**
  - `AuditLogService`가 `Propagation.REQUIRES_NEW`로 새 커넥션을 열면 기존 커넥션의 `SET LOCAL app.current_center_id`가 승계되지 않고, 단일 요청이 커넥션 2개를 동시 점유해 HikariCP 풀 고갈(Pool Starvation) 위험이 발생했다.
  - `TenantAwareTransactionManager`가 `JpaTransactionManager.doBegin` 시점마다 외부 트랜잭션과 `REQUIRES_NEW` 모두에 `SELECT set_config('app.current_center_id', ?, true)`를 주입하도록 통일하고, HikariCP 풀 크기를 동시 요청 스레드 2배 이상(최소 30)으로 산정하며 감사 서비스 내부의 외부 I/O를 금지했다.
- **256-bit 불투명 QR 토큰 이중 저장과 단말 인가:**
  - 손글씨 서명 한계를 풀기 위해 발급한 QR URL(`/kiosk/qr?t=...`)을 DB에 그대로 두지 않고, 조회 인덱스용 `qr_token_hash`(SHA-256, `UNIQUE`)와 관리자 이름표 재출력용 `qr_token_encrypted`(AES-256-GCM)로 이중 저장했다. 비인가 단말 스캔은 `403 Forbidden`으로 막고 분실 시 `rotate` API로 구 토큰을 즉시 폐기한다.

## 4. 인제스터 탐색 힌트 (Key Modules & Functions)
- **핵심 파일:** `docs/adr/0001-why-v2-multitenant-spring-boot.md`, `src/main/java/com/careledger/global/tenant/TenantAwareTransactionManager.java`, `src/main/java/com/careledger/global/tenant/TenantContext.java`, `src/main/java/com/careledger/global/tenant/TenantMyBatisInterceptor.java`, `src/main/java/com/careledger/global/security/SecurityConfig.java`, `src/main/java/com/careledger/domain/audit/AuditLogService.java`, `src/main/resources/db/migration/V2__enable_rls_and_least_privilege.sql`
- **주요 클래스/함수:** `TenantAwareTransactionManager`, `TenantContext`, `TenantMyBatisInterceptor`, `SecurityConfig`, `AuditLogService`

## 5. 결과 및 회고 (Results & Lessons Learned)
- **성과:** 앱 필터 누락이나 비인가 단말 접근 시에도 DB `FORCE RLS`와 Redis 토큰 폐기가 방어선으로 작동하는 다기관 격리 구조를 구축했다.
- **회고:** `REQUIRES_NEW` 트랜잭션 분리와 `FORCE RLS` 세션 변수를 함께 쓸 때는 트랜잭션 경계 훅과 커넥션 풀 배수 계산을 동시에 설계해야 무음 누락과 풀 고갈을 막을 수 있다.
