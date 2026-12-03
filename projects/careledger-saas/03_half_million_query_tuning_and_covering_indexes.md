---
repo: "https://github.com/mmmphyun/careledger-saas"
topic: "200기관 504,000건 EXPLAIN ANALYZE 실측: 감사 영수증 OR 조인 결함 수정과 V4 커버링 인덱스 튜닝"
tags: ["PostgreSQL", "QueryTuning", "CoveringIndex", "EXPLAIN", "MyBatis", "Flyway", "CareLedger"]
---

# 프로젝트 제목: CareLedger — 504,000건 EXPLAIN ANALYZE 실측과 감사 영수증 OR 조인·커버링 인덱스 튜닝

## 1. 프로젝트 시작 배경 및 문제 정의 (Why)
- **다기관 스케일에서의 집계 병목 검증 필요성:** 단일 센터 수십 명 규모에서는 드러나지 않던 ORM N+1 조회와 조인 플랜 열화가, 200기관·6,000명 아동·504,000건 출결·100,000건 문서·100,000건 영수증 규모로 커지면 정산·감사 배치의 응답 지연을 급격히 키운다.
- **동일 워밍 조건 실측 벤치마크:** Naive 반복 조회 대비 MyBatis 단일 SQL과 V3 정규화, V4 커버링 인덱스 적용 전후를 `VACUUM ANALYZE` 및 워밍업 후 동일 `shared hit` 캐시 조건에서 `EXPLAIN (ANALYZE, BUFFERS)`로 비교 계측했다.

## 2. 주요 설계 의사결정 및 기술 스택 선정 (Architecture & Trade-offs)
- **V3 비정규화 JSONB 관계형 정규화 (`V3__normalize_jsonb_participants_and_receipts.sql`):**
  - 다기관 공동 집계와 무결성 검증에 적합하도록 비정규화 JSONB 참여자·영수증 데이터를 정규화 테이블과 외래키 구조로 백필 이관했다.
- **V4 커버링 복합 인덱스 설계 (`V4__add_analytics_covering_indexes.sql`):**
  - 급식 정산(`idx_children_center_grade_status`, `idx_attendances_center_date_meals`)과 감사 영수증 검증(`idx_documents_center_program_type_date` 등)에 필요한 컬럼을 인덱스에 포함해, `FORCE RLS` 조건 평가까지 테이블 힙 접근 없이 `Index Only Scan`(`Heap Fetches: 0`)으로 처리하도록 구성했다.

## 3. 핵심 기술적 난관 및 트러블슈팅 (Challenges & Breakthroughs)
- **감사 영수증 검증의 `OR` 조인 결함과 Parallel Seq Scan:**
  - 초기 V3 감사 영수증 검증 쿼리에서 조인 및 조건 구조 탓에 `Parallel Seq Scan on receipts`와 `Parallel Seq Scan on documents`가 발생해, 버퍼 `3,615` 페이지(`shared hit`)를 읽고 `13.903 ms`가 소요되었다(`Rows Removed by Filter` 각 약 5만 건).
  - V4에서 영수증 `OR` 조인 버그를 수정하고 커버링 복합 인덱스를 적용한 결과, `Nested Loop Left Join`과 `Index Only Scan`(`Heap Fetches: 0`)으로 실행 계획이 전환되며 버퍼가 `3,615 -> 306`으로, 실행 시간이 `13.903 ms -> 0.354 ms`로 단축되었다.
- **급식 정산 집계의 힙 스캔 제거:**
  - 급식 정산 집계 역시 V3의 `Bitmap Heap Scan` + `Index Scan`(버퍼 `2,563`, `2.763 ms`)에서 V4 커버링 인덱스 적용 후 전 구간 `Index Only Scan`(`Heap Fetches: 0`, 버퍼 `109`, `1.136 ms`)으로 줄었다.
  - Naive 기준 3회 왕복+루프 `7 ms` -> `2 ms`, 감사 검증 Naive N+1(100건/프로그램) `832 ms` -> `1 ms` 수준으로 격차를 확인했다.

## 4. 인제스터 탐색 힌트 (Key Modules & Functions)
- **핵심 파일:** `docs/benchmark-report.md`, `src/main/resources/db/migration/V3__normalize_jsonb_participants_and_receipts.sql`, `src/main/resources/db/migration/V4__add_analytics_covering_indexes.sql`, `src/main/resources/mapper/AuditValidationMapper.xml`, `src/main/resources/mapper/MealSettlementMapper.xml`, `src/main/resources/mapper/SuperAnalyticsMapper.xml`
- **주요 쿼리/인덱스:** `idx_children_center_grade_status`, `idx_attendances_center_date_meals`, `idx_documents_center_program_type_date`, `AuditValidationMapper`, `MealSettlementMapper`

## 5. 결과 및 회고 (Results & Lessons Learned)
- **성과:** 200기관·504,000건 시드 환경에서 감사 영수증 검증 `13.903 ms -> 0.354 ms`(버퍼 91.5% 감소), 급식 정산 `2.763 ms -> 1.136 ms`(버퍼 95.7% 감소)를 `EXPLAIN (ANALYZE, BUFFERS)`로 실증했다.
- **회고:** `FORCE RLS`가 모든 쿼리에 `center_id` 조건식을 붙이는 환경에서는 인덱스 선두 컬럼 구성과 커버링 컬럼 포함 여부가 곧바로 `Heap Fetches`와 버퍼 읽기 비용을 가른다.
