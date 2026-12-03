---
repo: "https://github.com/mmmphyun/careledger-saas"
topic: "RustFS Presigned PUT·Magic Bytes 위변조 차단, 공문서 CSV 방어 및 로컬 k3d 무중단 롤링 교체 실증"
tags: ["Kubernetes", "k3d", "PgBouncer", "S3", "MagicBytes", "Security", "CareLedger"]
---

# 프로젝트 제목: CareLedger — 영수증 Magic Bytes 검증과 로컬 k3d 무중단 롤링 교체 실증

## 1. 프로젝트 시작 배경 및 문제 정의 (Why)
- **실무 서류·영수증 업로드 보안 위험:** 기관 직원이 영수증 이미지를 올릴 때 앱 서버를 거치면 메모리·대역폭 부담이 커지고, 반대로 Presigned URL만 열어주면 확장자만 바꾼 악성 파일이나 실행 파일이 스토리지에 남을 위험이 있다.
- **다기관 SSR 서비스 무중단 배포 검증:** Flyway 마이그레이션과 Spring Boot 앱 롤링 교체 중 연결 풀 고갈이나 요청 실패가 발생하지 않는지 로컬 쿠버네티스(`k3d`) 환경에서 실측해야 했다.

## 2. 주요 설계 의사결정 및 기술 스택 선정 (Architecture & Trade-offs)
- **RustFS(S3 호환) Presigned `PUT` + 서버 `HEAD`·16바이트 Magic Bytes 검증:**
  - 클라이언트가 Presigned `PUT`으로 오브젝트를 직접 올린 뒤 확정 API를 호출하면, 서버(`ReceiptStorageService`)가 `HEAD` 메타데이터와 앞 16바이트 Magic Bytes(JPEG/PNG/PDF 등)를 대조한다.
  - 위변조가 감지된 객체는 즉시 S3에서 삭제(`deleteObject`)하고 DB 등록을 거부한다. 열람은 60초 만료 Presigned `GET`으로 제한했다.
- **공문서 CSV 수식 인젝션 방어와 CSP 격리:**
  - 월말 급식정산·출석부 CSV 다운로드(`OfficialReportService`) 시 Excel에서 수식으로 실행될 수 있는 선두 문자(`=`, `+`, `-`, `@`, `\t`, `\r`)를 이스케이프하고 UTF-8 BOM을 포함했다.
  - 모든 SSR 화면은 외부 CDN과 인라인 스크립트·스타일 없는 단일 CSS(`/css/krds.css`)와 엄격한 `Content-Security-Policy`로 통제했다.
- **`k3d` + `PgBouncer` 트랜잭션 풀링 아키텍처:**
  - `k3d` 클러스터에서 다수 앱 파드가 PostgreSQL 커넥션을 고갈시키지 않도록 `PgBouncer`(transaction pooling, `prepareThreshold=0`)를 앞단에 배치하고, `Deployment`·`HPA`·`PDB`·`NetworkPolicy` 매니페스트를 분리했다.

## 3. 핵심 기술적 난관 및 트러블슈팅 (Challenges & Breakthroughs)
- **트랜잭션 풀링 환경의 Prepared Statement 충돌 방지:**
  - `PgBouncer` transaction pooling 모드에서는 트랜잭션마다 백엔드 서버 커넥션이 바뀔 수 있어 JDBC 서버측 Prepared Statement가 오류를 낼 수 있다. 데이터소스 설정에 `prepareThreshold=0`을 명시해 커넥션 풀링과 호환되게 맞췄다.
- **로컬 `k3d` 환경 `v1 -> v2` 롤링 교체 무중단 실측:**
  - `v1`에서 `v2`로 파드를 롤링 교체하는 84.7초 동안 외부 HTTP 연속 프로브를 쏜 결과, 총 510회 요청 중 510회 모두 `200 OK`를 반환했다(`NON_200=0`, `CONN_ERR=0`).

## 4. 인제스터 탐색 힌트 (Key Modules & Functions)
- **핵심 파일:** `src/main/java/com/careledger/domain/document/ReceiptStorageService.java`, `src/main/java/com/careledger/domain/document/DocumentApprovalService.java`, `src/main/java/com/careledger/query/service/OfficialReportService.java`, `k8s/15-pgbouncer.yaml`, `k8s/30-app-deployment.yaml`, `k8s/40-hpa-pdb-ingress.yaml`, `k8s/50-network-policy.yaml`
- **주요 클래스/함수:** `ReceiptStorageService`, `DocumentApprovalService`, `OfficialReportService`

## 5. 결과 및 회고 (Results & Lessons Learned)
- **성과:** Presigned `PUT` 직후 16바이트 Magic Bytes 검증 및 위변조 객체 자동 삭제, CSV 수식 인젝션 방어, `k3d` 환경 84.7초 롤링 교체 무오류(`510/510`)를 실측으로 확인했다.
- **회고:** 스토리지 업로드를 앱 밖으로 빼더라도 검증 책임까지 넘기면 안 되며, 커넥션 풀러와 쿠버네티스 배포 경계는 프로브를 직접 쏘아 계측해야 실제 무중단 여부를 판단할 수 있다.
