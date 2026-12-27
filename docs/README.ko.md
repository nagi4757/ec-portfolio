# EC Portfolio

[日本語](../README.md) | **한국어** | [English](README.en.md)

![Kotlin](https://img.shields.io/badge/Kotlin-2.0-7F52FF?logo=kotlin&logoColor=white) ![Spring Boot](https://img.shields.io/badge/Spring%20Boot-3.5-6DB33F?logo=springboot&logoColor=white) ![React](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black) ![TypeScript](https://img.shields.io/badge/TypeScript-3178C6?logo=typescript&logoColor=white) ![MariaDB](https://img.shields.io/badge/MariaDB-10.11-003545?logo=mariadb&logoColor=white) ![Docker](https://img.shields.io/badge/Docker-2496ED?logo=docker&logoColor=white) ![AWS](https://img.shields.io/badge/AWS-232F3E?logo=amazonwebservices&logoColor=white) ![Terraform](https://img.shields.io/badge/Terraform-844FBA?logo=terraform&logoColor=white) ![GitHub Actions](https://img.shields.io/badge/GitHub%20Actions-2088FF?logo=githubactions&logoColor=white)

## 목차

1. [프로젝트 개요](#프로젝트-개요)
2. [데모 사이트](#데모-사이트)
3. [주요 기능 및 화면](#주요-기능-및-화면)
4. [기술적 특징](#기술적-특징)
5. [시스템 아키텍처](#시스템-아키텍처)
6. [백엔드 설계](#백엔드-설계)
7. [인프라 운영 자동화](#인프라-운영-자동화)
8. [CI/CD 및 보안](#cicd-및-보안)
9. [기술 스택](#기술-스택)
10. [개발 환경 구축](#개발-환경-구축)
11. [개발 현황 및 로드맵](#개발-현황-및-로드맵)
12. [상세 기술 문서](#상세-기술-문서)

## 프로젝트 개요

Kotlin / Spring Boot와 React / TypeScript로 구축한 EC 사이트 포트폴리오입니다. 상품·장바구니·주문의 CRUD에 그치지 않고, **결제와 환불처럼 "실패할 수 있는 외부 호출"을 포함한 처리를 어떻게 안전하게 설계할 것인가**를 주제로 합니다. 결제 gateway의 응답이 유실되면, 같은 요청이 두 번 도착하면, DB migration을 포함한 release를 자동 배포해도 되는가 — 이런 판단을 transaction 경계·idempotency·row lock·release guard로 구현했습니다.

인프라는 Terraform으로 관리하고, GitHub Actions에서 OIDC로 AWS를 조작합니다. API origin은 **ECS on EC2 Spot**을 운영계로, **정지 상태의 On-Demand EC2를 cold standby**로 두고, Step Functions와 DynamoDB가 평일 08:00~22:00 JST의 기동·감시·전환·정지를 자동으로 수행합니다. 개인 포트폴리오로서 월 비용을 억제하기 위해 ALB와 NAT Gateway는 사용하지 않습니다.

이 README는 상태를 다음과 같이 구분해서 적습니다.

| 표기 | 의미 |
|---|---|
| 운영 적용 완료 | AWS Demo 환경에 적용했고, 실제 운영에서 동작을 확인한 것 |
| 미적용 | main에 Merge되었지만 AWS에는 아직 적용하지 않은 것 |
| 운영 미확인 | 적용 또는 구현이 끝나 오프라인 테스트로 확인했지만, 실제 운영에서는 아직 발생하지 않은 것 |
| 진행 중·계획 | 설계 중이거나 아직 착수하지 않은 것 |

## 데모 사이트

| | URL |
|---|---|
| Store | <https://demo.yoonec.dev> |
| Admin | <https://admin.yoonec.dev> |
| API | <https://api.yoonec.dev> |

- **가동 시간**: API는 평일 08:00~22:00 JST에 가동합니다. 야간과 주말에는 API를 정지합니다. Store / Admin은 S3 + CloudFront이므로 항상 표시되지만, API가 정지된 동안에는 데이터를 불러올 수 없습니다.
- **표시 언어**: UI 기본값은 일본어이며, Store / Admin 모두 일본어와 한국어를 전환할 수 있습니다. 화면 문구는 모두 ja / ko 번역 리소스에서 표시하며, 키 일치와 하드코딩 여부를 테스트로 확인합니다. 금액은 표시 언어가 아니라 통화(JPY)에 따라 형식을 정하므로, 한국어에서도 엔으로 표시합니다(예: 1,200円 / 1,200엔).
- **도메인**: 3개의 CloudFront distribution에 독자 도메인을 설정했습니다. CloudFront 기본 도메인(`*.cloudfront.net`)도 유효하며, frontend의 API 호출과 runtime end-to-end 확인에는 이쪽을 사용합니다.
- **릴리스 반영**: 기존 데이터를 바꿀 수 있는 DB migration은 사람이 확인한 뒤 반영하므로, Demo 반영이 main보다 늦어질 수 있습니다.

## 주요 기능 및 화면

main branch에 구현된 기능입니다.

| 영역 | Store | Admin |
|---|---|---|
| 인증 | 회원가입 / 로그인(JWT) | 관리자 로그인, `ROLE_ADMIN` 라우트 가드 |
| 상품 | 목록·상세, 키워드 검색, 가격대 필터, 정렬, 페이지네이션 | CRUD, 재고·공개 상태 관리 |
| 카테고리 | 필터 | CRUD |
| 장바구니 | DynamoDB에 저장(host 교체와 야간 정지 뒤에도 남는 설계. 운영 미확인). 추가 / 수량 변경 / 삭제 / 전체 비우기 | — |
| Checkout | 장바구니에서 주문을 생성하고 결제. 금액은 서버가 장바구니에서 산출 | — |
| 주문 | 목록 / 상세, 영수증 PDF(일본어, 한국어) 다운로드, 미결제 legacy 주문 취소 | 목록 / 상세, 서버 측 전이표를 따르는 상태 변경 |
| Refund | 환불 신청, 미확정 환불 재개(reconcile) | 고객이 시작한 환불을 포함한 처리와 reconcile |

Demo 화면(2026-12-25 촬영):

| Store(일본어) | Store(한국어) |
|---|---|
| ![Store 상품 목록(일본어)](images/demo-store-products-ja.jpg) | ![Store 상품 목록(한국어)](images/demo-store-products-ko.jpg) |

![Admin 상품 관리(일본어)](images/demo-admin-products-ja.jpg)

Admin 화면은 헤더의 계정 표시를 마스킹하고 목록의 위 7건까지만 잘라 냈습니다. 전체 11건에는 판매 중지된 테스트 상품(ID 4)이 1건 들어 있으며, 이 상품은 2026-12-08부터 Store와 공개 API에는 표시되지 않습니다([테스트 상품 운영 절차](demo-e2e-catalog.md)).

## 기술적 특징

- **Transaction 경계를 나눈 checkout** — 외부 gateway 호출을 DB transaction 밖에 두고, 예약·결과 기록·확정을 독립된 transaction으로 분리
- **환불 orchestration과 복구** — 주문 행 잠금 아래에서 "지금 유효한 refund attempt"를 확인하고, 오래된 attempt의 replay가 새 환불을 깨뜨리지 않도록 보호
- **Idempotency와 동시성 제어** — idempotency key, request fingerprint, `SELECT ... FOR UPDATE`, 조건부 상태 전이에 의한 재고 복원 중복 방지
- **Migration을 판정하는 fail-closed release** — 추가만 하는 Flyway migration은 자동으로 반영하고, 그 밖의 것과 판정할 수 없는 것은 멈추고 사람의 확인을 요구
- **ECS on EC2 Spot과 Valkey sidecar** — Spot host 위의 ECS service에서 Spring Boot와 Valkey를 하나의 task로 실행하고, ALB·NAT Gateway 없이 origin을 구성
- **On-Demand cold standby와 자동 failover / failback** — Spot을 확보할 수 없거나 중단되면 정지 중인 On-Demand host를 자동으로 기동하고, Elastic IP를 옮겨 origin을 전환. 정상 Spot이 돌아오면 Spot으로 복귀
- **Step Functions와 DynamoDB에 의한 운영 자동화** — 기동·감시·전환·정지를 5개의 state machine으로 구현. DynamoDB lease(token·기한·fencing 조건부 쓰기)로 runtime을 변경할 수 있는 workflow를 항상 하나로 제한
- **Merge만으로 진행되는 release** — main에 Merge하면 CI가 image를 저장하고, Step Functions가 task를 교체하며, 확인에 실패하면 이전 image로 자동으로 되돌림. 화면 배포까지 하나의 run에서 진행. plan gate의 mutation test를 8 shard로 나눠 병렬화해 전체 mutant를 실행하는 CI를 260.1분에서 7.9~9.9분으로 단축(약 96~97%, 2026-12-07에 mutant 397개로 실측)

## 시스템 아키텍처

![시스템 구성 (Demo 환경)](diagrams/architecture.ko.svg)

실선은 평상시 요청 경로, 주황색 파선은 장애 시 경로, 점선은 운영 자동화에 의한 제어입니다. 사용자의 요청은 CloudFront를 거쳐 Store / Admin은 S3로, API는 Elastic IP를 가진 host로 전달됩니다. 평상시에는 ECS on EC2 Spot host가 Elastic IP를 가지며, Spot을 쓸 수 없을 때만 정지 중인 On-Demand host를 기동해 Elastic IP를 옮깁니다. 구성도는 [`docs/diagrams/build_diagrams.py`](diagrams/build_diagrams.py)에서 AWS 공식 아이콘으로 생성합니다.

| Component | 역할 |
|---|---|
| CloudFront | Store / Admin / API를 별도 distribution으로 제공. 독자 도메인과 ACM 인증서(us-east-1, DNS 검증), TLS 종료, 일본과 한국만 허용하는 geo restriction. API는 필요한 header만 origin으로 전달하고 `X-Origin-Verify`를 부여 |
| S3 | Store / Admin 정적 산출물(private bucket + OAC)과 origin TLS state(Let's Encrypt 인증서와 ACME account, versioning이 켜진 private bucket), 주문 영수증 PDF(private bucket, 7일 뒤 삭제하고 필요할 때 다시 만듦) |
| Elastic IP / Route 53 | `demo` / `admin` / `api.yoonec.dev`는 Route 53 alias로 각 distribution을 가리키고, origin용 `origin-demo.yoonec.dev`는 고정 Elastic IP를 가리킴. origin 전환은 EIP를 옮기는 것만으로 하며 DNS와 CloudFront는 바꾸지 않음 |
| ECS on EC2 Spot | Auto Scaling group(t3a.medium 또는 t3.medium, 0~2대)의 Spot host에서 ECS service(DAEMON)를 실행. Spring Boot API와 Valkey를 하나의 task(host network, Valkey는 127.0.0.1만)로 실행하고, host의 Nginx가 TLS 종료와 `X-Origin-Verify` 검증을 수행 |
| On-Demand EC2 | cold standby(t3a.medium). 평소에는 정지 상태이며, Spot을 쓸 수 없을 때만 workflow가 기동해 같은 API를 Docker로 제공 |
| DynamoDB | 회원의 장바구니. 상품마다 item 1개, on-demand, 만료는 TTL로 삭제. API 전용 IAM role만 읽고 씀 |
| RDS | MariaDB 10.11(db.t4g.micro, Single-AZ), private subnet, 암호화, public access 비활성. 앱은 `sslMode=verify-full`로 접속. 야간과 주말에는 정지 |
| ECR / Parameter Store | API 이미지를 full Git SHA의 immutable tag로 보관. runtime 설정과 DB password / JWT secret 등의 SecureString, release state를 Parameter Store로 관리 |

### 이 구성을 선택한 이유

- **ALB와 NAT Gateway를 쓰지 않음** — 트래픽이 적은 Demo에서는 고정비가 가치를 넘기 때문에 host를 public subnet에 두고, Security Group은 CloudFront prefix list만 허용합니다. SG만으로는 경로를 강제할 수 없으므로 Nginx가 공유 secret header를 검증합니다. RDS는 private subnet에 둡니다.
- **Spot을 운영계, On-Demand를 cold standby로** — Spot으로 compute 비용을 낮추면서, Spot을 확보할 수 없거나 중단될 때의 대비책으로 정지 중에는 EBS 비용만 드는 On-Demand host를 남겨 둡니다.
- **origin 전환은 Elastic IP로** — CloudFront origin 이름과 DNS는 고정한 채 EIP 연결만 옮깁니다. DNS TTL을 기다릴 필요도, distribution을 갱신할 필요도 없습니다.
- **운영을 state machine과 lease로 표현** — 기동·전환·정지를 cron script가 아닌 Step Functions로 구현해 판단 조건과 실패 상태를 정의로 남깁니다. 여러 workflow가 동시에 실행되어도 DynamoDB lease와 fencing으로 쓸 수 있는 것은 하나뿐입니다.
- **origin TLS state 영속화** — Spot host는 교체되는 것을 전제로 하므로, Let's Encrypt 인증서와 ACME account를 private S3에 저장하고 기동 시 복원합니다. 기동할 때마다 발급하면 duplicate certificate rate limit에 도달하기 때문입니다.
- **immutable 릴리스 산출물** — image tag는 full Git SHA이며 `latest`를 금지해, 실행 중인 이미지와 커밋이 항상 일대일로 대응합니다.
- **secret을 image에 넣지 않음** — 설정은 runtime 환경 변수로 주입하고, 값은 Parameter Store의 SecureString에서 가져옵니다. CI가 image 안에 secret이 없는지 검증합니다.

### 비용

- Spot(t3a.medium 또는 t3.medium)을 운영계로 쓰고, On-Demand host는 정지 상태로 대기(정지 중에는 EBS만 과금)
- 평일 08:00~22:00 JST 외에는 ECS·On-Demand host·RDS를 정지
- ALB·NAT Gateway·WAF·Multi-AZ·ElastiCache를 쓰지 않고, Valkey는 sidecar
- ECS 로그는 CloudWatch Logs에 7일 보관
- 월 Budget(세금 포함 30.30 USD)으로 실적 70 / 90 / 100%와 예측 90%를 알림

실제 청구 금액은 아직 집계하지 않았습니다. 요금표와 구성으로 계산한 추정치는 On-Demand host가 월 6시간 가동할 경우 세금 포함 약 36 USD입니다. Step Functions 상태 전이는 월 약 55,000회(약 1.3 USD)로 예상합니다. 둘 다 추정이며 Budget 30.30 USD를 넘을 전망입니다. 내역과 전제는 [aws-demo.md](architecture/aws-demo.md#cost)에 있습니다. ALB + ECS/Fargate + Multi-AZ를 포함한 운영 상정 참조 설계(미구축)는 [aws-production.md](architecture/aws-production.md)에 있습니다.

## 백엔드 설계

### Checkout과 Refund의 orchestration

결제 gateway 호출을 DB transaction 안에 두면 네트워크를 기다리는 동안 잠금을 계속 쥐게 됩니다. 그래서 외부 호출을 transaction 밖으로 빼고, 그 앞뒤를 독립된 transaction으로 나눴습니다. 뒤 단계의 실패가 앞에서 확정된 사실을 되돌리지 않게 하기 위해서입니다. 각 단계는 별도의 Spring bean으로 구현했습니다. 같은 클래스 안의 호출은 proxy를 거치지 않아 `@Transactional` 경계가 사라지기 때문입니다.

```mermaid
sequenceDiagram
    participant C as Client
    participant S as Coordinator
    participant DB as MariaDB
    participant G as Payment Gateway
    Note over S,DB: T1 / R1 — reserve (row lock)
    C->>S: POST /checkout or /refund (Idempotency-Key)
    S->>DB: lock row, check eligibility, persist attempt
    DB-->>S: attempt (PENDING)
    Note over S,G: external call — no transaction
    S->>G: charge / refund (persisted idempotency key)
    G-->>S: SUCCESS / FAILED / UNKNOWN
    Note over S,DB: T2 / R2 — record
    S->>DB: persist outcome (conditional update)
    Note over S,DB: T3 / R3 — finalize
    S->>DB: confirm or restore order, restore stock
    S-->>C: order + outcome
```

### Idempotency, 동시성 제어, 복구

- **Idempotency key와 request fingerprint** — 같은 key로 재전송하면 원래 결과를 재생합니다. 같은 key로 다른 내용(금액이나 대상 charge)이 오면 fail-closed로 거부합니다.
- **Row lock** — 고객과 운영자가 같은 주문을 동시에 조작해도 같은 주문 행의 잠금을 다투므로 환불은 하나만 시작됩니다.
- **오래된 attempt 보호** — 환불 확정 처리는 주문 행 잠금 아래에서 "지금 유효한 attempt"를 DB에 조회합니다. 거부된 과거 attempt가 replay되어도 새 환불이 확보한 `REFUND_PENDING`을 해제하지 않습니다.
- **재고 복원 중복 방지** — 재고를 되돌리는 것은 조건부 UPDATE가 실제로 상태를 전이시킨 transaction뿐입니다. 같은 처리를 다시 실행해도 재고는 늘지 않습니다.
- **미확정 처리** — gateway가 결과를 돌려주지 않으면 주문을 취소하지도 해제하지도 않고 보류합니다. 환불이 확정되지 않았는데 재고를 되돌리거나, 환불되었을지도 모르는 주문을 출하 가능 상태로 되돌리는 일을 피하기 위해서입니다.
- **server-side reconcile** — client가 idempotency key를 잃어도 서버에 저장된 attempt의 key로 처리를 재개할 수 있습니다. 저장된 key를 client에 돌려주지도, 새 key를 기존 attempt에 연결하지도 않습니다.
- **알려진 트레이드오프** — checkout의 마지막 단계인 장바구니 정리는 best-effort입니다. 결제·주문·재고가 확정된 뒤 장바구니 정리 전에 프로세스가 죽으면 구매한 행이 장바구니에 남을 수 있습니다. transaction 경계를 의도적으로 나눈 결과이며, 재시도할 때마다 장바구니를 다시 읽어 고객이 추가한 항목을 지우는 것보다 안전하다고 판단했습니다.

### 데이터베이스와 migration 안전성

- **Flyway forward migration** — down script 없이 전진만으로 운영합니다.
- **불변 조건을 DB 제약으로 보장** — 주문 status의 CHECK, 환불 완료 attempt에는 provider 참조 ID 필수, 주문당 성공한 charge는 1건까지 같은 조건을 애플리케이션이 아닌 DB에서 보장합니다.
- **기존 데이터가 있는 DB의 upgrade 검증** — Testcontainers로 실제 MariaDB에 migration을 검증합니다. 빈 테이블로는 데이터를 바꾸는 migration의 순서 오류를 잡을 수 없기 때문입니다.
- **DDL은 하나의 statement로** — MariaDB는 DDL을 롤백하지 않으므로, CHECK 제약 교체는 `DROP`과 `ADD`를 나누지 않고 단일 `ALTER TABLE`로 수행합니다. 도중에 실패해 제약이 사라진 상태가 되는 것을 피하기 위해서입니다.

## 인프라 운영 자동화

![평일 자동 운영과 장애 시 전환](diagrams/operations.ko.svg)

EventBridge Scheduler와 EventBridge가 5개의 Step Functions workflow를 기동하고, DynamoDB 제어 테이블이 runtime의 유일한 상태를 가집니다.

| Workflow | 기동 | 역할 |
|---|---|---|
| day-open | 평일 07:15 | RDS를 기동하고 Spot을 1대로 scale out. Spot이 제때 준비되지 않으면 od-standby로 On-Demand host를 기동 |
| ready-check | 평일 08:00 | 개점 시각의 origin과 readiness를 대조 |
| origin-guard | 평일 08:00~21:30 30분마다, EventBridge signal | Spot 중단 경고·rebalance·ASG·ECS task·On-Demand host의 상태 변화를 받아 origin을 대조하고, 필요하면 failover / failback을 시작 |
| od-standby | day-open / origin-guard에서 | On-Demand host를 기동하고 end-to-end 확인 후 EIP를 옮김(failover). On-Demand 가동 1시간 후 정상 Spot이 1대 있으면 Spot으로 복귀(failback, 하루 2회까지) |
| day-close | 평일 22:00 | ECS를 0대로 하고 On-Demand host를 정지한 뒤 EIP를 대기 위치로 되돌림. RDS는 22:30에 정지 |

- **쓸 수 있는 것은 하나뿐** — 실행 중인 workflow는 DynamoDB lease(owner, token, 기한)를 가지며, runtime을 변경하기 직전에 조건부 쓰기로 token을 확인합니다(fencing). lease를 잃은 실행은 아무것도 변경할 수 없습니다.
- **fail-closed** — 입력이나 사전 상태가 예상과 다르면 workflow는 아무것도 쓰지 않고 멈추며, 도중의 실패는 SNS로 알립니다. 장애가 아닌 평상시 상태 변화로는 실패 처리하지 않습니다.
- **야간 정지 안전장치** — workflow가 실패해도 비용이 계속 나가지 않도록, Spot을 0대로 만드는 schedule과 On-Demand host 정지 schedule을 22:15~06:15에 매시 독립적으로 실행합니다.

상태 목록, 각 workflow의 판정 조건, 운영 기록의 상세는 [aws-demo.md](architecture/aws-demo.md#runtime-automation)에 있습니다.

### 운영 실적

- **정시 운영**: 2026-12-07 22:00 day-close와 22:30 RDS 정지, 2026-12-08 07:15 day-open과 08:00 ready-check가 수동 조작 없이 성공했습니다. 첫 정시 기동(2026-12-07)은 Scheduler 입력의 escape 결함을 workflow 입력 검증이 거부해 아무것도 바꾸지 않고 멈췄으며, 수정을 적용했습니다.
- **자동 failover / failback**: 2026-12-07에 Spot을 기다릴 수 없는 시각의 기동에서 On-Demand host를 자동으로 기동해 origin으로 삼았고, 1시간 뒤 11:00 tick부터 수동 조작 없이 Spot으로 돌아왔습니다.
- **첫 운영 Spot 중단(2026-12-08)**: 10:01 중단 경고를 받아 On-Demand host를 기동하고, 10:05에 EIP를 옮겨 origin으로 삼았으며, 11:30~11:34에 새 Spot으로 되돌렸습니다. 모두 수동 조작은 없었습니다. EIP가 어떤 host에도 연결되지 않은 시간은 관측상 52초 이상, 추정 약 1.5분입니다. 사용자 측 영향은 측정하지 않았습니다. 주변 실행 5건이 `FAILED`로 끝나 알림을 보냈고, 그 수정은 같은 날 18:08에 AWS에 적용했고, 19:39의 convergence plan은 `No changes`였습니다([개발 현황](#개발-현황-및-로드맵)).
- **두 번째 운영 Spot 중단(2026-12-08 18:08)**: #115 적용(18:08:22~18:08:30) 직후인 18:08:31에 중단 경고를 받았습니다. On-Demand host를 기동하고 18:11에 EIP를 옮겨 origin으로 삼았으며, 19:30 tick부터 19:31~19:32에 새 Spot으로 되돌렸습니다. 수동 조작은 없었고, 18:00부터 convergence plan까지의 실행은 모두 `SUCCEEDED`로 끝났습니다. 적용과 중단의 시각은 겹치지만 인과관계는 확인하지 않았습니다. EIP가 연결되지 않은 시간과 사용자 측 영향은 측정하지 않았습니다.
- **세 번째 운영 Spot 중단(2026-12-09)**: 09:19:12 중단 경고를 받아 On-Demand host를 기동하고, 09:21:50에 EIP를 옮겨 origin으로 삼았으며, 10:30 tick부터 10:31:41에 새 Spot으로 되돌렸습니다(On-Demand host는 10:32:37에 정지). 수동 조작은 없었고, 당일 12:01까지의 `origin-guard` / `od-standby` 실행은 모두 `SUCCEEDED`로 끝났습니다. 후속 Spot 기동은 용량 부족으로 1회 실패했고, 7초 후 재시도에서 성공했습니다. EIP가 연결되지 않은 시간은 약 35초(실측)입니다. Spot host의 draining으로 API task가 경고 직후에 정지했기 때문에, API 부재는 약 2분 33초(추정)입니다. failback은 EIP 재연결만으로 전환했습니다. 외부 HTTP probe는 하지 않았으며, 사용자 측의 실제 중단 시간은 측정하지 않았습니다([기록](architecture/aws-demo.md#2026-12-09)).
- **네 번째 운영 Spot 중단(2026-12-09 13:21)**: failover의 EIP 연결이 종료 중인 Spot host의 네트워크 인터페이스와 겹쳐 1회 실패했고, 재시도되지 않은 채 `origin-guard`와 `od-standby`가 `FAILED`로 끝나 알림을 보냈습니다. 복구는 수동 조작 없이 13:33에 완료되었지만, `degraded`에서의 복구 경로가 readiness를 마친 On-Demand host를 한 번 정지한 뒤 다시 기동했기 때문에 늦어졌습니다. EIP가 연결되지 않은 시간은 약 9분(실측), API 부재는 약 12분(추정)입니다. 수정(확인된 형식의 오류로 한정한 재시도와, 준비된 On-Demand host의 재사용)은 2026-12-10에 AWS에 적용했습니다([#138](https://github.com/nagi4757/ec-portfolio/issues/138), [기록](architecture/aws-demo.md#2026-12-09)).

## CI/CD 및 보안

![CI/CD와 릴리스](diagrams/cicd.ko.svg)

- **Backend 자동 release** — main에 Merge하면 테스트, image 저장, 반영까지 하나의 run에서 진행됩니다. 사람의 조작은 main에 Merge하는 것뿐입니다. API에 변경이 없으면 반영하지 않습니다. 반영은 Step Functions의 `api-release`가 합니다. task를 교체하고 origin을 거쳐 확인하며, 실패하면 이전 revision으로 자동으로 되돌립니다. 평일 08:05~21:30에 Spot host가 가동 중일 때만 실행합니다. 그 밖의 시각에 Merge하면 아무것도 바꾸지 않고, 다음 운영 시간에 자동으로 다시 합니다. 확인에 실패한 release는 자동으로 다시 하지 않습니다. 교체하는 동안 API는 약 1~2분 멈출 것으로 예상합니다(추정, 미계측).
- **Production image 검증** — 실행 이미지에 JAR 이외의 빌드 산출물이 남지 않았는지, RDS CA bundle이 올바른 권한으로 존재하는지, 환경 변수나 레이어 이력에 secret이 없는지 CI가 확인합니다.
- **Migration 판정** — 새 Flyway migration을 문장 단위로 판정합니다. 추가만 하고 기존 행에서도 실패하지 않는 것은 자동으로 반영합니다. 그 밖의 것과 판정할 수 없는 것은 사람이 확인한 뒤 `Run workflow`로 반영합니다. 어느 쪽이든 운영 중인 API가 새 schema에서 동작하는지 CI가 확인하고, 복원할 수 있는 시점이 15분 이내에 있는지 반영 직전에 확인합니다. 이미 적용된 migration 파일을 바꾸는 PR은 실패합니다.
- **운영 중인 image 기록** — 운영 중인 image의 SHA를 Parameter Store에 둡니다. `api-release`가 확인에 성공한 뒤에 쓰고, CI는 읽기만 합니다. image와 설정은 동시에 바꾸지 않습니다. Terraform으로 바꾼 설정이 아직 반영되지 않은 동안에는 새 image를 거부합니다. 되돌릴 image가 ECR에 없는 release도 거부합니다.
- **frontend / backend 순서** — 화면은 필요한 API보다 먼저 배포하지 않습니다. API에 반영할 것이 없거나 반영이 성공했을 때만 Store / Admin 배포로 넘어가고, 직전 배포 이후 변경이 있을 때만 배포합니다. API 반영이 멈추거나 거부되거나 실패하면 배포하지 않습니다.
- **Merge가 release의 승인** — `demo-backend`와 `demo-frontend` GitHub Environment는 main만 허용하고, 승인자를 두지 않습니다(2026-12-25부터). Demo에는 실제 사용자가 없으므로 PR의 CI와 Merge 판단을 확인하는 자리로 삼습니다. Terraform apply, 확인이 필요한 migration, 설정만의 반영, 이전 image로의 rollback은 사람이 시작합니다. image를 저장하는 role에는 반영 권한이 없습니다.
- **운영과 계측에 같은 container 정의** — Spot host 크기를 정하기 위한 계측용 ECS stack은 운영과 같은 Terraform local에서 container 정의를 생성합니다.
- **CI 고속화** — runtime plan gate는 mutant로 테스트 자체의 검출력을 확인합니다(mutant는 gate 변경과 함께 늘어납니다). mutant마다 fork해 병렬로 실행하고, 다시 8개 shard로 나눠 병렬 job으로 실행합니다. 모든 shard 결과를 집계해 모든 mutant가 각각 한 번씩 kill되었는지 확인합니다. mutant를 줄이지 않고 검증 강도를 그대로 둔 채, 전체 mutation을 실행하는 CI를 260.1분에서 7.9~9.9분으로 단축했습니다(약 96~97%, 2026-12-07에 당시 397개로 실측). gate가 읽지 않는다고 확인된 변경에서는 mutation을 생략하며, 애플리케이션만의 변경은 약 3분입니다(실측). 또한 각 mutant를 먼저 기록된 killer test의 단독 실행으로 판정하고, 그것으로 kill되지 않은 mutant만 suite 전체로 판정하도록 바꿨습니다. mutant별 판정은 기존과 같으며, 비교한 두 run에서도 일치했습니다. 전체 mutation을 실행하는 cold standby 경로(첫 cold standby job 시작부터 마지막 job 종료까지)는 36.4분에서 3.1분, 가장 느린 shard는 1974초에서 166초, cold standby job의 runner 사용량은 189.3분에서 17.8분이 되었습니다(2026-12-15, 같은 650개 mutant로 main push run과 PR run을 1회씩 비교한 실측). mutant를 추가하는 gate 변경에서는 같은 변경에서 기록도 갱신합니다. 기록이 없는 mutant는 suite 전체로 판정되므로, 2026-12-19에는 827개 중 177개가 기록 밖이어서 cold standby 경로가 28.2분으로 돌아가 있었습니다(실측). 827개 모두를 다시 기록한 뒤(#201)에는 cold standby 경로가 PR run에서 4.2분, main push run에서 4.1분, 가장 느린 shard가 3.8분과 3.5분이 되었고, 827개 모두가 기록된 killer의 단독 실행으로 kill되었습니다(2026-12-21 실측). mutant가 1,200개로 늘어난 뒤 전체 mutation을 실행하는 CI 전체는 6.1분이었습니다(2026-12-23, PR #225의 run에서 실측).

| 영역 | 구현 |
|---|---|
| 인증 / 인가 | JWT. `/api/admin/**`는 `ROLE_ADMIN`, 사용자는 자신의 주문만 조작 가능 |
| 정보 노출 억제 | 다른 사람의 주문에 대한 조작은 "권한 없음"이 아니라 "존재하지 않음"으로 응답해 ID의 존재를 추측할 수 없게 함 |
| DB 접속 | `sslMode=verify-full`과 RDS Tokyo CA bundle. system trust store fallback 비활성 |
| Cache 접속 | Demo에서는 Valkey를 외부에 공개하지 않고 Spring Boot와 같은 host 안에서만 도달하게 합니다(ECS host에서는 127.0.0.1에 bind, On-Demand host에서는 private Docker network). 이 구성에서 TLS와 인증을 쓰지 않는 것은 Demo 한정의 명시적 예외입니다. production profile에서는 Valkey의 TLS와 username / password를 필수로 합니다 |
| Secret | image에 넣지 않고 Parameter Store의 SecureString에서 가져옴 |
| IMDS | host network의 container가 instance role 자격 증명을 얻지 못하도록, ECS host에서는 root 이외의 프로세스가 IMDS에 접근하는 것을 차단 |
| Container | multi-stage build, non-root 실행 |
| API 문서 | OpenAPI UI는 production profile에서 기본 비활성 |
| 네트워크 | RDS는 private. host로의 직접 접근은 SG로 차단하고, Nginx가 origin header를 검증 |
| AWS 인증 | GitHub Actions는 OIDC 단기 자격 증명만 사용하며 static access key는 저장하지 않음. 운영 workflow의 role은 대상 resource를 ARN으로 한정 |

## 기술 스택

| Layer | Technology |
|---|---|
| Backend | Kotlin 2.0, Spring Boot 3.5, Java 21 |
| Persistence | MariaDB 10.11, MyBatis, Flyway |
| Cache / Session | Valkey (Redis protocol) |
| Frontend | React 19, TypeScript, Vite, React Router, i18next |
| Infrastructure | AWS (CloudFront, S3, ECS on EC2 Spot, EC2, RDS, ECR, Step Functions, DynamoDB, EventBridge, SSM, SNS, Route 53, ACM), Terraform |
| CI/CD | GitHub Actions, GitHub OIDC |
| Runtime | Amazon ECS, Docker, Nginx |
| Testing | JUnit 5, Testcontainers, Vitest |

## 개발 환경 구축

Docker Desktop과 Node.js 22가 필요합니다. backend를 로컬에서 직접 기동하는 경우에만 Java 21을 사용합니다.

```zsh
git clone git@github.com:nagi4757/ec-portfolio.git
cd ec-portfolio
npm install
cp .env.example .env            # DB / JWT 등의 로컬 값을 설정

docker compose up -d            # API + MariaDB + Valkey
npm run dev:store               # Store
npm run dev:admin               # Admin
```

Flyway migration은 기동 시 자동으로 적용됩니다. Java 21로 backend를 직접 기동하는 경우는 다음과 같습니다.

```zsh
cd apps/api
set -a && source ../../.env && set +a
./gradlew bootRun
```

### 테스트

```zsh
cd apps/api
./gradlew test                  # unit
./gradlew integrationTest       # Testcontainers(MariaDB와 Redis 7을 기동)

npm run test  --workspace=store-web
npm run lint  --workspace=store-web
npm run build --workspace=store-web
```

`integrationTest`에는 checkout / refund orchestration, 동시성, DB 제약, migration upgrade 검증이 포함됩니다. 배포 스크립트는 `infra/runtime/demo/*.test.sh`에, Step Functions 정의와 Terraform plan gate는 `infra/terraform/demo/scripts`에 자체 검증 스위트(mutation test 포함)를 두고 CI에서 실행합니다.

### 저장소 구성

```
apps/api          Kotlin / Spring Boot API(domain / application / infra / presentation)
apps/store-web    Store frontend(React + TypeScript)
apps/admin-web    Admin frontend(React + TypeScript)
packages          workspace 공유 패키지(contracts / i18n / ui / config)
infra/terraform   AWS Demo 환경(Step Functions 정의 포함)과 IAM 권한의 Terraform
infra/runtime     배포·수렴·호스트 설정 스크립트와 그 검증 스위트
docs              아키텍처 설계, ADR, 구성도
```

배포와 운영 절차는 [infra/runtime/demo/README.md](../infra/runtime/demo/README.md), 인프라 구성은 [infra/terraform/demo/README.md](../infra/terraform/demo/README.md)를 참고하세요.

## 개발 현황 및 로드맵

### 운영 적용 완료

- 인증·상품·카테고리·검색·장바구니·주문, Checkout과 결제 orchestration, Refund orchestration과 server-side reconcile
- AWS Demo 환경의 Terraform화, GitHub OIDC, build-only CI, migration guard와 release state 관리
- ECS on EC2 Spot과 Valkey sidecar, origin TLS state의 S3 영속화
- On-Demand cold standby와 Step Functions / DynamoDB에 의한 runtime 제어(5 workflow). 정시 운영, 자동 failover / failback, 운영 중 Spot 중단(2026-12-08~12-23에 22회, 그중 Spot이 서비스하던 18회에서 failover)으로부터의 복구를 확인([운영 실적](#운영-실적))
- 독자 도메인(`demo.yoonec.dev` / `admin.yoonec.dev` / `api.yoonec.dev`): 2026-12-07에 적용하고 HTTPS, API 응답, CORS를 확인
- 계측용 ECS stack의 container 정의를 운영과 공통화(2026-12-08)
- Store / Admin 일본어·한국어 표시: 2026-12-09 Demo에 배포하고, Store와 Admin 각 7개 화면에서 표시 언어와 다른 문자가 없음을 실제 화면으로 확인([#117](https://github.com/nagi4757/ec-portfolio/issues/117))
- 금액과 우편번호 표시([#133](https://github.com/nagi4757/ec-portfolio/issues/133)): 2026-12-09 Demo에 배포하고, Store 상품 목록·상세, 주문 내역·상세에서 금액이 ja `円` / ko `엔`, 주문 상세의 우편번호가 ja `〒` / ko `우편번호`로 표시됨을 실제 화면으로 확인. Admin 금액 표시는 로컬 mock 환경에서만 확인
- Spot 중단 failover 도중 중단되는 Spot host의 정기 refresh 실패 기록이 prepare에 의한 mode 변경(`failover-prep`)과 겹쳤을 때 `od-standby`를 `FAILED`가 아닌 `refresh-superseded`로 종료하는 수정([#152](https://github.com/nagi4757/ec-portfolio/issues/152), 2026-12-10 20:40 AWS 적용, 21:40 convergence plan `No changes`). 2026-12-14 11:05의 중단에서 이 경로가 운영에서 실행되어 `SUCCEEDED`로 끝난 것을 확인했습니다
- 후속 Spot launch의 loop breaker(`CoolSpot`) 수정([#154](https://github.com/nagi4757/ec-portfolio/issues/154), P3-c3, 2026-12-11 09:40에 AWS에 적용했고, 2026-12-14 09:11의 convergence plan은 `No changes`): 성공한 launch도 실패와 같이 세어 정상 Spot을 종료하고, 60분 cooldown이 실제로는 90분이 되던 결함을 고쳤습니다. 마지막 성공 이후의 실패만 세고, 마지막 실패에서 60분이 지난 뒤 첫 tick에서 launch를 재개합니다. 2026-12-14 11:05의 중단에서는 용량 부족에 의한 launch 실패 14건 뒤 11:30 tick에서 cooldown에 들어갔고, 12:30 tick에서 재개했으며, 13:30 tick부터 Spot으로 돌아왔습니다. 다음 경로는 운영 미확인입니다: InService 이후 readiness를 기다리는 유예(50분), lease 획득 후 재판정에서의 cooldown 취소(`CooldownSuperseded`), launch 실패 이외의 이유에 의한 cooldown, 하루 횟수 상한에 의한 재개 보류
- failover의 EIP 전환 전 대기 단축([#124](https://github.com/nagi4757/ec-portfolio/issues/124), P3-c5): 중단 경고나 terminate hook이 기록되고 API task가 멈췄으며 On-Demand host가 이번 기동으로 ready가 된 경우에만, promote-od의 60초 안정화 대기를 생략하는 변경(2026-12-16 21:10에 AWS에 적용했고, 21:40의 convergence plan은 `No changes`). 2026-12-18~12-23의 failover 7회에서 동작했고, 승격 시작부터 EIP 연결 성공까지 6.6~6.8초였습니다(이력을 저장한 4회의 실측). API 부재는 생략 전 152~157초(6회)에서 91~95초(7회)가 되었습니다(AWS 기록의 시각 차이. 일부는 실행 종료 시각에서 계산). EIP가 연결되지 않은 시간은 연속으로 관측하지 않았고, 사용자 측 영향도 측정하지 않았습니다([기록](architecture/aws-demo.md#every-spot-interruption-2026-12-08-to-2026-12-23))
- Spot 조달 다양화([#155](https://github.com/nagi4757/ec-portfolio/issues/155) Stage 1): Spot Auto Scaling group을 같은 subnet(ap-northeast-1a)에서 `t3a.medium`과 `t3.medium`의 MixedInstancesPolicy(`price-capacity-optimized`, On-Demand 0%)로 바꿔, capacity 부족으로 후속 Spot launch가 실패하는 경우를 줄입니다. On-Demand cold standby는 바꾸지 않습니다. 2026-12-15 23:25에 AWS에 적용했고, 2026-12-16 00:25의 convergence plan은 `No changes`입니다. 다음 날 아침 day-open의 Spot은 새 launch template(version 6)으로 `t3a.medium`에서 기동했습니다. Stage 2(AZ 추가)는 하지 않습니다(2026-12-23 결정)
- origin Nginx의 viewer별 제한([#121](https://github.com/nagi4757/ec-portfolio/issues/121)): CloudFront가 붙인 viewer address별로 API 전체를 초당 10회(burst 40)와 동시 20개로, 비밀번호 로그인과 회원가입을 추가로 분당 10회(burst 5)로 제한하고, 초과하면 API와 같은 형식의 `429`와 `Retry-After`를 반환합니다. 이 설정을 포함한 runtime bundle은 2026-12-22 09:09에 AWS에 적용했고(Spot launch template은 version 7), 14:09의 convergence plan은 `No changes`였습니다. 적용 후 version 7로 기동한 Spot host 2대는 모두 bootstrap에 성공했습니다. 적용 후 정시 ready-check(2026-12-23 08:00)도 성공했습니다. 같은 날 11:10에 Spot host가 응답하는 공개 URL에서 설계대로 `200`과 `429`를 확인했습니다(동시 20개 상한은 로컬 테스트로만 확인). On-Demand host는 부팅할 때마다 Spot과 같은 bundle로 설정을 맞춥니다. AWS 적용은 2026-12-25 11:34:29에 끝났고, host에는 17:15에 설치해, 17:21에 다시 켠 host에서 이 제한이 들어간 것을 확인했습니다. failover 중의 공개 URL에서는 아직 확인하지 않았습니다([#187](https://github.com/nagi4757/ec-portfolio/issues/187))
- plan gate mutation test 병렬화와 8 shard 분할로 CI 단축(260.1분 → 7.9~9.9분, 약 96~97%, 2026-12-07에 mutant 397개로 실측. mutant는 줄이지 않음)
- API image만 바꾸는 첫 release(Terraform image pin, [#193](https://github.com/nagi4757/ec-portfolio/issues/193)까지의 Backend 변경과 Flyway V14~V18): image SHA 한 줄을 바꾸는 PR, 전용 plan gate로 검사한 saved plan, 승인된 apply로 진행했습니다. 2026-12-24 22:47에 AWS에 적용했고(`2 added / 2 changed / 2 destroyed`), 22:55의 convergence plan은 `No changes`입니다. 2026-12-25 아침 day-open에서 Spot task가 V14~V18을 적용했고(API 로그에서 0.96초), On-Demand cold standby도 같은 image로 전환했으며, Store / Admin을 배포했습니다. 이 release에서는 Cognito와 PAY.JP를 비활성으로 두었습니다. 이전 image로 되돌리는 rollback(`api-rollback`)은 운영에서 실행하지 않았습니다
- PAY.JP test mode 결제([#163](https://github.com/nagi4757/ec-portfolio/issues/163)): 2026-12-25 18:56에 Demo의 결제를 mock에서 PAY.JP API v2의 test mode로 바꿨습니다(`payjp_demo_stage`는 `on`). 실제 청구는 없습니다. Payment Flow의 status lookup에 기반한 2단계 checkout이며, 전액 환불과 결과 불명 해소, webhook과 자동 reconciliation, 신규 checkout 중지를 포함합니다. 같은 날 Demo에서 3-D Secure를 포함한 결제 3건, 전액 환불 1건, 결제 전 취소 1건을 확인했습니다. webhook은 모두 200, API의 `ERROR`는 0건이고, 취소와 환불의 재고는 돌아왔습니다. API가 멈춘 동안의 결제, 같은 webhook의 재전송, 신규 checkout 중지는 Demo에서 확인하지 않았습니다([ADR-004](adr/ADR-004-payjp-v2-payment-provider.md), [docs/payjp-demo-activation.md](payjp-demo-activation.md), [docs/payjp-local-test-mode.md](payjp-local-test-mode.md))
- 주문 영수증 PDF([#229](https://github.com/nagi4757/ec-portfolio/issues/229)): 2026-12-25 19:45에 Demo에서 켰습니다. 한글 이름이 들어간 주문의 PDF를 Store에서 내려받아 주문 번호, 금액, 이름을 확인했습니다

### 운영 미확인

- Backend 자동 release([#235](https://github.com/nagi4757/ec-portfolio/issues/235), AWS 적용은 2026-12-25 11:04:23에 끝났고 11:04의 convergence plan은 `No changes`): 반영은 2026-12-25에 6번 확인했습니다(코드만 1번, migration V19 포함 1번, 설정만 4번. 69~102초에 끝남. 처음 3번은 밖에서도 쟀고, API가 200 이외를 반환한 시간은 최대 37~44초, 2초 간격 실측). 3번째부터는 승인 버튼도 없습니다. 실패 시 자동 복귀와, 운영 시간 밖의 Merge를 자동으로 다시 배포하는 동작은 로컬 테스트로만 확인했습니다
- runtime workflow 개선(2026-12-08 적용): 장애가 아닌 이벤트로 인한 `FAILED`와 SNS 알림, failback 중 lease 경합, prepare 중인 On-Demand host에 대한 이른 recovery를 수정. ASL replay 테스트(당시 442건)와 mutation test(당시 1,018 mutant)로 확인했으며, 운영에서의 효과는 평상시 운영에서 확인합니다
- failback에서 Spot end-to-end 확인이 실패했을 때 On-Demand host로 복귀하는 처리와, failback을 시작한 부모 workflow가 비정상 종료했을 때 On-Demand host를 정지하는 처리(ASL replay 테스트만)
- 2026-12-08 Spot 중단에서 발견된 결함 수정(#115, 2026-12-08 18:08 AWS 적용, 19:39 convergence plan `No changes`. 18:08 중단에서 중복 prepare와 prepare 중 recovery가 운영 환경에서 `SUCCEEDED`로 끝난 것을 확인. 그 밖의 경로는 운영 미확인): EIP holder를 읽는 5곳에서 연결되지 않은 EIP를 "holder 없음"으로 다시 읽음. DynamoDB transaction 취소(`TransactionConflict`)를 2회까지 재시도. 중복 prepare, prepare 중 recovery, 중단 통지 직후의 health 실패를 쓰기 없는 성공으로 종료. ASL replay 테스트(당시 488건)와 mutation test(당시 1,059 mutant)로 확인했습니다. EIP가 연결되지 않은 시간의 단축은 포함하지 않습니다
- 2026-12-09 13:21 Spot 중단에서 발견된 결함 수정([#138](https://github.com/nagi4757/ec-portfolio/issues/138), 2026-12-10 10:45 AWS 적용, 11:40 convergence plan `No changes`): 종료 중인 Spot host의 네트워크 인터페이스와 겹친 EIP 연결을 확인된 형식의 오류로 한정해 재시도. `degraded`에서의 복구에서 준비된 On-Demand host를 정지하지 않고 재사용. 재시도는 2026-12-10 12:05 중단에서 운영 환경에서 동작했습니다. 재사용 경로는 운영 미확인입니다
- DynamoDB 장바구니([#230](https://github.com/nagi4757/ec-portfolio/issues/230)): 2026-12-25 20:16에 Demo의 저장소를 Valkey에서 바꿨습니다. 상품 담기와 새로고침 뒤의 표시는 확인했습니다(`CART_UNAVAILABLE`과 5xx는 0건). 야간 정지 뒤와 On-Demand host로 전환한 뒤에 장바구니가 남는지는 아직 확인하지 않았습니다

### 진행 중

- Amazon Cognito 인증: 인증 설계 방침을 Auth0에서 Amazon Cognito로 바꾸고 착수했습니다. Terraform이 Cognito user pool을 생성·조회하기 위한 IAM 권한 설계와 Demo의 Cognito 리소스(user pool, Store / Admin App Client 등) Terraform 정의를 main에 Merge했습니다. IAM 권한은 2026-12-10에 AWS에 적용했습니다. 리소스 정의는 미적용이고 user pool은 미생성입니다. 정의는 user pool을 만들기 직전까지 Demo root에서 빼 두었습니다(`infra/terraform/demo/deferred/`). 설계는 [ADR-002](adr/ADR-002-cognito-authentication.md)에 정리했습니다. API의 Cognito access token 검증, ID 대응표(`user_identities`), 회원 등록과 이메일 주소 동기화 API와 Store / Admin의 Cognito 로그인(Authorization Code + PKCE, 토큰은 메모리에만 보관, 회원가입·로그인 ID·비밀번호 재설정 안내, 마이페이지)은 feature flag(기본 off) 뒤에 구현해 2026-12-16에 main에 Merge했습니다. 2026-12-25에 Demo에 배포했고(Flyway V14 / V15 적용), Demo에서는 계속 비활성입니다. 현재 인증은 자체 JWT입니다

### 알려진 문제

- PAY.JP의 환불 webhook은 받아서 기록만 하고 처리에는 쓰지 않습니다. 공식 가이드의 이벤트 이름은 `refund.*`이지만, 2026-12-25에 Demo로 온 이름은 `payment_refund.created`와 `payment_refund.completed`였고, API는 대상이 아닌 것(`IGNORED`)으로 기록했습니다. 환불은 환불 요청의 응답, 자동 reconciliation, 화면에서의 재확인 중 하나로 확정합니다. 같은 날의 환불은 응답으로 확정했습니다([#163](https://github.com/nagi4757/ec-portfolio/issues/163)).
- Spot host가 기동 후 한 번만 수행하는 EIP 자기 승격이 실패하면, 정상이고 readiness를 마친 Spot이 있어도 `origin-guard`는 그 Spot을 승격하지 않고 EIP가 어느 host에도 연결되지 않은 채 On-Demand 기동(prepare)을 기다립니다. 그날의 기동 횟수(3회)를 다 쓴 날은 수동 승격이나 22:00 `day-close`까지 API가 부재합니다(replay로 확인, 운영에서는 미발생). 수정(P3-c4)은 2026-12-16에 AWS에 적용했습니다(운영 미확인. [#141](https://github.com/nagi4757/ec-portfolio/issues/141)).
- Spot 중단 경고로 `od-standby`가 mode를 `failover-prep`으로 바꾼 뒤, 같은 경고를 처리하는 `origin-guard`가 lease를 기다려 중단을 기록하기까지(2026-12-21 11:46에는 약 21초), 그 사이에 시작된 `origin-guard` run은 중단 중인 Spot을 복구 대상으로 읽습니다. 2026-12-21에는 이 사이의 run 3건이 쓰기 없이 `FAILED`로 끝나 알림이 발생했습니다(failover는 완료되었고 서비스는 On-Demand host로 계속). ready가 유효하고 rebalance 기록이 없는 조건에서는 이 run이 prepare를 `spot-active`로 되돌리고 준비 중인 On-Demand host를 정지합니다(replay로 확인, 운영에서는 미발생). 수정(P3-c6)은 `od-standby`의 event run이 mode를 바꾸기 전에 같은 fence의 transaction으로 holder의 중단 경고나 terminate hook을 직접 기록하는 변경입니다. mode 전환과 기동 기록 사이(12-21에는 약 0.1초)에 시작된 run은 수정 후에도 쓰기 없이 `FAILED`가 됩니다. 2026-12-22의 적용 전 중단(10:17, 11:47)에서는 이 경합이 일어나지 않았습니다. 수정은 2026-12-22 15:41에 적용했고, 15:42의 convergence plan은 `No changes`였습니다. 적용 후 첫 중단(같은 날 16:05)에서는 `od-standby`의 기록이 mode 전환보다 먼저 성공했고, failover를 처리한 run은 `SUCCEEDED`로 끝났습니다. 다만 `origin-guard`가 먼저 기록했으므로 기존 값을 유지하는 동작만 확인했습니다. `od-standby`가 첫 기록을 남기는 순서는 운영에서 아직 일어나지 않았습니다([#203](https://github.com/nagi4757/ec-portfolio/issues/203)).
- 중단 기록이 없는 prepare(정기 refresh가 2회 연속 실패한 Spot에서의 전환(guard-health), 또는 수동)에서는, On-Demand host의 기동을 기다리는 동안 시작된 `origin-guard`의 대조가 아직 group에 있고 ready가 유효한 Spot을 복구된 것으로 읽어, mode를 `spot-active`로 되돌리고 준비 중인 On-Demand host를 정지합니다. guard-health에서는 실패 이전의 ready가 아직 유효할 수 있고, Spot이 계속 실패하면 prepare가 반복됩니다. 되돌릴 때마다 승격 횟수(30분에 2회까지)와 On-Demand host 기동 횟수(하루 3회까지)를 쓰기 때문에, 승격 상한에 도달한 경우 등 조건에 따라 failover가 완료되지 않고, mode가 `failover-prep`인 채로 EIP가 실패 중인 Spot에 남습니다. 그 경우 그 Spot이 종료되거나 22:00 `day-close`가 될 때까지 자동으로 회복되지 않습니다(replay로 확인, 운영 미확인). 위의 P3-c6은 이 동작을 바꾸지 않습니다. 수정(P3-c7)은 `origin-guard`가 `od-standby`의 prepare와 같은 "refresh 실패 2회"(`healthFailures`)를 중단 경고와 같이 holder가 떠나는 근거로 읽고, 복구된 것으로는 읽지 않는 변경입니다. prepare가 mode를 바꾼 뒤 시작을 기록하기 전까지의 사이에 mode와 day를 읽은 run과, 처음 읽은 뒤에 holder의 중단 경고가 기록된 run도, Spot으로 되돌리는 승격(promote-spot)에서는 lease를 얻은 뒤 mode와 day를 다시 읽어 쓰기 없이 prepare에 맡깁니다(On-Demand host로의 승격은 다시 읽지 않고 기존과 같습니다). 장애 없는 Spot에 대한 수동 prepare는 이 수정만으로는 Spot으로 돌아갑니다(다음의 P3-c9에서 바꾸었습니다). failback 등의 후, 성공한 refresh 전에 실패 횟수가 남아 있는 동안(다음 refresh가 예정대로 실행되어 성공한다는 전제로 약 10~40분)의 수동 prepare는 Spot으로 돌아가지 않고 On-Demand host로 전환되며 승격을 1회 더 씁니다. 30분에 2회인 상한으로 자식 승격이 거부된 prepare는 수정 후에도 자동으로 완료되지 않습니다(prepare 시작 80분 후 `degraded`). 그 뒤 자동으로 끝나는 경로는 Spot이 떠나 EIP의 holder가 없어졌을 때의 On-Demand host 채택과 22:00의 `day-close`뿐입니다. On-Demand host가 기동 중인 동안에는 `od-standby`의 prepare도 받아들여지지 않으며, 운영자에 의한 복구(정지 후 prepare)는 별도 승인이 필요한 수동 실행입니다([절차](../infra/terraform/demo/README.md#operator-recovery-of-a-failover-stopped-by-the-promotion-limit-206), replay로 확인). 수정은 2026-12-22 20:11에 적용했고, 20:12의 convergence plan은 `No changes`였습니다. guard-health의 실제 동작은 운영에서 아직 확인하지 않았습니다([#204](https://github.com/nagi4757/ec-portfolio/issues/204)).
- Spot이 정상일 때 운영자가 On-Demand host로 전환(수동 prepare)하면, Spot의 ready가 유효한 동안에는 `origin-guard`가 Spot을 복구된 것으로 읽어 `spot-active`로 되돌리고 On-Demand host를 정지합니다. 그 시점에는 On-Demand 기동 1회와 desired image SHA 쓰기가 이미 끝나 있습니다. 시작 전에 ready 만료를 확인해도, `spot-active`에서 시작해 lease를 기다리던 refresh가 mode 전환 뒤에 ready를 다시 쓰면 같은 결과가 됩니다(replay로 확인, 운영에서의 발생 여부는 미확인). 수정(P3-c9)은 `od-standby`만의 변경입니다. refresh의 smoke와 ready 쓰기를 `spot-active`일 때로 제한합니다. 운영자의 prepare는 EIP의 holder를 입력(`expectedHolder`)으로 지정한 경우에만 받아들이고, lease를 얻은 뒤 holder를 다시 읽고, mode 전환과 같은 transaction에서 그 Spot의 ready가 만료되었는지 확인합니다. 충족하지 않으면 mode, 기동 횟수, desired image SHA, On-Demand host를 바꾸지 않고 `FAILED`로 끝납니다(run 기록과 lease 취득·해제는 남습니다). 입력 형식이 정해진 것과 다른 prepare는 lease 전에 끝납니다. 중단 경고, refresh 실패, 기동 지연에 따른 자동 prepare의 동작은 바뀌지 않습니다. 중단 경고 없는 prepare와 겹친 refresh는 쓰기 전에 `FAILED`로 끝나고 알림이 1건 옵니다. 수정은 2026-12-23 08:40에 적용했고, 08:42의 convergence plan은 `No changes`였습니다. 같은 날 10:32의 refresh에서는 변경한 두 state가 `spot-active`만 허용하는 조건으로 성공했습니다. 수동 prepare와, mode 전환 뒤에 refresh가 거부되는 경로는 운영에서 아직 확인하지 않았습니다([#208](https://github.com/nagi4757/ec-portfolio/issues/208)).
- `day-open`과 `od-standby`의 다음 5가지는 수정(P3-c8)을 2026-12-23 13:40에 AWS에 적용했고, 13:42의 convergence plan은 `No changes`였습니다. 각 항목은 수정 전 동작을 먼저, 수정 후 동작을 그다음에 적었습니다. 수정 후 동작은 replay로만 확인했고, 운영에서는 아직 확인하지 않았습니다.
  - Spot이 확인에 성공한 뒤에도 이전 refresh의 실패 횟수가 남을 수 있습니다. 그러면 다음 1회의 실패만으로 On-Demand host로의 전환을 요청합니다. 수정은 아침 기동, 07:55 재확인, failback에서 Spot 확인에 성공했을 때 ready 기록과 같은 transaction에서 횟수를 0으로 되돌립니다([#205](https://github.com/nagi4757/ec-portfolio/issues/205)).
  - 같은 중단으로 시작된 두 번째 prepare가 그날의 세 번째 기동과 겹치면, 쓰기 없이 `FAILED`가 되어 알림이 발생합니다(2026-12-22 16:05 운영에서 1건. failover는 완료). 수정은 mode를 다시 읽어, 다른 prepare가 진행 중이면 정상 종료합니다. 기동 상한(하루 3회)은 바뀌지 않습니다([#214](https://github.com/nagi4757/ec-portfolio/issues/214)).
  - `day-open`이 DB 기동을 기다리는 동안 RDS 마이너 버전 업그레이드가 시작되면, 기다리지 않고 실패합니다. 수정은 기동 대기와 같은 20분을 상한으로 업그레이드가 끝나는 것도 기다립니다. `day-open` 시작 전부터 업그레이드 중이면 수정 후에도 쓰기 없이 실패합니다. 업그레이드 중에는 On-Demand host로의 failover도 시작하지 않습니다([#213](https://github.com/nagi4757/ec-portfolio/issues/213)).
  - 운영자가 `od-standby`를 수동 stop으로 실행하면 EIP의 holder를 확인하지 않아, 서비스 중인 On-Demand host도 정지합니다(replay로 확인, 운영에서는 미발생). 수정은 수동 stop에도 holder 지정(`expectedHolder`)을 필수로 하고, lease를 얻은 뒤 다시 읽어 대조합니다. On-Demand host가 holder이면 아무것도 바꾸지 않고 끝납니다. `origin-guard`가 하는 자동 stop에는 holder 조건을 넣지 않습니다([#220](https://github.com/nagi4757/ec-portfolio/issues/220)).
  - `origin-guard`가 처음 읽은 mode가 그 뒤의 읽기 지연(재시도 등, 약 4초 이상)으로 오래된 값이 되면, failover가 방금 기동한 On-Demand host를 불필요한 기동으로 보고 정지합니다. Spot 중단에 따른 failover에서는 EIP의 holder가 없는 상태로 끝날 수 있습니다(replay로 확인, 운영에서는 미발생). 수정은 `od-standby`의 stop이 lease를 얻은 뒤 mode를 다시 읽고, failover나 failback 중이면 host를 정지하지 않습니다. 이때 자동 stop은 정상 종료되고, 운영자의 stop은 `FAILED`로 끝납니다([#222](https://github.com/nagi4757/ec-portfolio/issues/222)).
- 중단 경고 없이 Spot host가 종료되면, 다음 정시 `origin-guard`(30분마다)까지 복구가 시작되지 않았습니다. 2026-12-25 14:42에 Spot host를 수동으로 종료했을 때는 15:00 실행이 On-Demand host를 켰고, API가 21분 동안 응답하지 않았습니다(실측). 수정은 host의 종료 event로도 전환을 시작하는 변경입니다. 2026-12-26 02:40에 AWS에 적용했고, 적용 후 plan은 `No changes`였습니다. 수정 후의 동작은 replay로만 확인했고 운영에서는 아직 확인하지 않았습니다([#252](https://github.com/nagi4757/ec-portfolio/issues/252)). 중단 경고가 있는 보통의 Spot 중단에서는 경고 시점에 전환을 시작합니다.
- API release 뒤에 교체된 Spot host는 실행 중인 image 이름에 digest가 붙기 때문에 readiness 확인에서 거부되었습니다(2026-12-25 16:30에 운영에서 1건. On-Demand host가 서비스를 계속했습니다). 수정은 기대하는 tag 뒤에 digest가 붙은 형태도 받아들이는 변경입니다. 2026-12-26 03:05에 AWS에 적용했고, 적용 후 plan은 `No changes`였습니다. 수정 후의 동작은 운영에서 아직 확인하지 않았습니다([#253](https://github.com/nagi4757/ec-portfolio/issues/253)).
- 아침 기동에서 Spot host가 켜져도 공개 전 확인에 합격하지 못하면, 그날은 사이트가 자동으로 열리지 않았습니다(replay로 발견. 운영에서 일어난 적이 있는지는 확인하지 않았습니다). 수정은 확인 실패와 시간 초과에서도, Spot을 확보하지 못한 아침처럼 On-Demand host로 여는 변경입니다. AWS 적용은 2026-12-27 11:08:23에 끝났고, 적용 후 plan은 `No changes`였습니다. 추가한 분기의 동작은 replay로만 확인했고 운영에서는 아직 검증하지 않았습니다([#263](https://github.com/nagi4757/ec-portfolio/issues/263)).
- Spot 용량 부족 알림은 기동 실패 1회마다가 아니라, 부족의 시작, 기동의 일시 중지, 재개와, 용량 부족이 아닌 원인의 실패로 줄였습니다(2026-12-14에는 한 번의 부족으로 14통. 2026-12-25 10:33에 AWS에 적용, 적용 후 plan은 `No changes`). 적용 후의 용량 부족은 운영에서 아직 일어나지 않았습니다([#184](https://github.com/nagi4757/ec-portfolio/issues/184)).

그 밖의 미해결 과제는 [GitHub Issues](https://github.com/nagi4757/ec-portfolio/issues)에서 관리합니다.

## 상세 기술 문서

- [Demo AWS Architecture](architecture/aws-demo.md) — Demo 환경의 현재 구성, 운영 자동화 상세, 운영 기록, 비용(영어)
- [Production AWS Architecture](architecture/aws-production.md) — 운영을 상정한 목표 구성. 미구축(영어)
- [ADR-001](adr/ADR-001-cost-optimized-demo-aws.md) — 초기 단일 EC2 구성에서 ALB / ECS / NAT Gateway를 채택하지 않은 판단(ECS는 이후 EC2 Spot 위에서 채택. 영어)
- [ADR-002](adr/ADR-002-cognito-authentication.md) — Amazon Cognito 인증 전환 설계(내부 ID 유지, 관리자 권한의 3가지 조건, 토큰 검증과 보관, 회원가입과 계정 복구, 전환과 롤백. 영어)
- [ADR-003](adr/ADR-003-cognito-account-management.md) — 이메일 주소 변경과 비밀번호 변경 방식의 비교와 권장안(제안 단계, #145. 영어)
- [ADR-004](adr/ADR-004-payjp-v2-payment-provider.md) — PAY.JP API v2의 멱등성과 status lookup 계약 확인, Payment Flow 기반 결제 설계(Demo는 test mode로 사용. 영어)
- [ADR-005](adr/ADR-005-dynamodb-cart.md) — 장바구니를 DynamoDB에 저장하는 설계(저장소 비교, 응답을 잃어도 한 번만 반영되는 쓰기, 만료, 장애 시 동작. Demo에서 사용. 영어)
- [Phase 5F-3c boot smoke](phase5f3c-boot-smoke.md) — 기동 시 자동 수렴을 실제 환경에서 확인한 기록(영어)
- [Cognito rollout](cognito-rollout.md) — Cognito PR의 Merge 순서와 실제 결과, 설정 전달, User Pool 생성 후 Demo E2E 절차(PR Merge는 2026-12-16, flag off 상태의 Demo 배포는 2026-12-25에 완료. User Pool 생성과 Demo E2E는 미실시. flag 활성화 전 조건 포함. 영어)
- [Access Terraform](../infra/terraform/access/README.md) — Terraform Plan / Apply 권한과 guardrail
- [Runtime deployment](../infra/runtime/demo/README.md) / [Terraform](../infra/terraform/demo/README.md) — 운영 절차와 인프라 구성
- [구성도 생성](diagrams/build_diagrams.py) — README의 SVG 구성도([아이콘 출처](diagrams/icons/SOURCE.md))
