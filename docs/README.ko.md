# EC Portfolio

[日本語](../README.md) | **한국어** | [English](README.en.md)

![Kotlin](https://img.shields.io/badge/Kotlin-2.0-7F52FF?logo=kotlin&logoColor=white) ![Spring Boot](https://img.shields.io/badge/Spring%20Boot-3.5-6DB33F?logo=springboot&logoColor=white) ![React](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black) ![TypeScript](https://img.shields.io/badge/TypeScript-3178C6?logo=typescript&logoColor=white) ![MariaDB](https://img.shields.io/badge/MariaDB-10.11-003545?logo=mariadb&logoColor=white) ![Docker](https://img.shields.io/badge/Docker-2496ED?logo=docker&logoColor=white) ![AWS](https://img.shields.io/badge/AWS-232F3E?logo=amazonwebservices&logoColor=white) ![Terraform](https://img.shields.io/badge/Terraform-844FBA?logo=terraform&logoColor=white) ![GitHub Actions](https://img.shields.io/badge/GitHub%20Actions-2088FF?logo=githubactions&logoColor=white)

Kotlin / Spring Boot 와 React / TypeScript 로 만든 이커머스 포트폴리오입니다. 상품·장바구니·주문 CRUD 를 넘어, **결제와 환불처럼 실패할 수 있는 외부 호출을 어떻게 안전하게 설계하는가**를 주제로 삼았습니다. 결제 gateway 의 응답이 유실되면, 같은 요청이 두 번 도착하면, DB migration 이 포함된 릴리스를 자동 배포해도 되는가 — 이런 판단을 transaction 경계, idempotency, row lock, release guard 로 구현했습니다.

인프라는 Terraform 으로 관리하고 GitHub Actions 에서 OIDC 로 AWS 를 조작합니다. API origin 은 **ECS on EC2 Spot** 을 주 계통, **정지 상태의 On-Demand EC2 를 cold standby** 로 두고, Step Functions 와 DynamoDB 가 평일 08:00~22:00 JST 의 기동·감시·전환·정지를 자동으로 수행합니다. 개인 포트폴리오인 만큼 월 비용을 억제하기 위해 ALB 와 NAT Gateway 는 쓰지 않습니다.

## Highlights

- **Transaction 경계를 분리한 checkout** — 외부 gateway 호출을 DB transaction 밖에 두고, 예약·결과 기록·확정을 독립된 transaction 으로 분리
- **환불 orchestration 과 복구** — 주문 행 lock 아래에서 "지금 유효한 refund attempt" 를 확인해, 오래된 attempt 의 replay 가 새 환불을 망가뜨리지 않도록 보호
- **Idempotency 와 동시성 제어** — idempotency key, request fingerprint, `SELECT ... FOR UPDATE`, 조건부 상태 전이로 재고 복원 중복 방지
- **Migration guard 기반 fail-closed 릴리스** — Flyway migration 이 포함된 변경은 자동 릴리스를 멈추고 수동 릴리스를 요구
- **ECS on EC2 Spot 과 Valkey sidecar** — Spot host 위의 ECS service 에서 Spring Boot 와 Valkey 를 하나의 task 로 실행하고, ALB·NAT Gateway 없이 origin 을 구성
- **On-Demand cold standby 와 자동 failover / failback** — Spot 을 확보하지 못하거나 중단되면 정지 중인 On-Demand host 를 자동으로 기동하고, Elastic IP 를 옮겨 origin 을 전환. 건강한 Spot 이 돌아오면 Spot 으로 복귀
- **Step Functions 와 DynamoDB 기반 운영 자동화** — 기동·감시·전환·정지를 5 개의 state machine 으로 구현. DynamoDB lease(token·만료·fencing 조건부 쓰기)로 runtime 을 바꿀 수 있는 workflow 를 항상 하나로 제한
- **build-only CI 와 Terraform 기반 릴리스** — CI 는 immutable image publish 까지. API 릴리스는 Terraform 의 image SHA pin 으로 수행. plan gate mutation test(397 mutant)를 병렬화하고 8 shard 로 나눠 CI 를 260.1 분에서 7.9~9.9 분으로 단축(약 96~97%, 실측)

## Demo

| | URL |
|---|---|
| Store | <https://demo.yoonec.dev> |
| Admin | <https://admin.yoonec.dev> |
| API | <https://api.yoonec.dev> |

> **도메인**: 세 CloudFront distribution 에 사용자 도메인을 설정했습니다. CloudFront 기본 도메인(`*.cloudfront.net`)도 계속 유효하며, frontend 의 API 호출과 runtime 의 end-to-end 확인은 이 도메인을 사용합니다.
>
> **운영 시간**: API 는 평일 08:00~22:00 JST 에 가동합니다. 07:15 에 day-open 이 RDS 와 Spot host 를 기동하고, 22:00 에 day-close 가 runtime 을 정지, 22:30 에 RDS 를 정지합니다(`infra/terraform/demo/runtime_orchestration.tf`, `scheduler.tf`). 야간과 주말에는 API 가 정지되어 있습니다. Store / Admin 은 S3 + CloudFront 이므로 상시 조회할 수 있습니다.
>
> **릴리스 반영**: DB migration 이 포함된 릴리스는 안전 확인을 위해 수동 릴리스 대상이 되며, Demo 반영이 main 보다 늦어질 수 있습니다.

UI 기본 언어는 일본어이며, Store / Admin 모두 화면에서 일본어와 한국어를 전환할 수 있습니다.

## Architecture

### Current Demo Architecture

```mermaid
flowchart TD
    U[Browser<br/>JP / KR only]
    U --> SCF[CloudFront<br/>Store<br/>demo.yoonec.dev]
    U --> ACF[CloudFront<br/>Admin<br/>admin.yoonec.dev]
    U --> ACF2[CloudFront<br/>API<br/>api.yoonec.dev]
    SCF -->|OAC| SS3[(S3 private<br/>Store)]
    ACF -->|OAC| AS3[(S3 private<br/>Admin)]
    ACF2 -->|HTTPS + X-Origin-Verify<br/>origin-demo.yoonec.dev| EIP((Elastic IP))
    EIP -->|primary| NG1
    EIP -.->|failover| NG2
    subgraph SPOT [ECS on EC2 Spot / t3a.medium / Auto Scaling 0-2]
        NG1[Nginx<br/>TLS / origin verify] --> T1[ECS task<br/>Spring Boot]
        T1 --> V1[(Valkey sidecar)]
    end
    subgraph OD [On-Demand EC2 / cold standby / normally stopped]
        NG2[Nginx<br/>TLS / origin verify] --> A2[Spring Boot<br/>Docker]
        A2 --> V2[(Valkey<br/>Docker)]
    end
    T1 --> RDS[(RDS MariaDB<br/>private subnet)]
    A2 --> RDS
    TLS[(S3 private<br/>origin TLS state)] -.->|restore at boot| NG1
    ECR[ECR<br/>immutable image] -.-> T1
    ECR -.-> A2
```

| Component | 역할 |
|---|---|
| CloudFront | Store / Admin / API 를 별도 distribution 으로 배포하고, 각각 사용자 도메인과 ACM 인증서(us-east-1, DNS 검증)를 설정. TLS 종단, JP/KR geo restriction. API 는 필요한 header 만 origin 으로 전달하고 `X-Origin-Verify` 를 부여 |
| S3 | Store / Admin 정적 산출물(private bucket + OAC)과 origin TLS state(Let's Encrypt 인증서와 ACME account 의 tar, versioning 이 켜진 private bucket) |
| Elastic IP / Route 53 | `demo` / `admin` / `api.yoonec.dev` 는 Route 53 alias(A / AAAA)로 각 distribution 을 가리킴. origin 용 `origin-demo.yoonec.dev` 는 고정 Elastic IP 를 가리킴. origin 전환은 EIP 연결만 바꿔서 수행하고 DNS 와 CloudFront 는 바꾸지 않음 |
| ECS on EC2 Spot | Auto Scaling group(t3a.medium, 0~2 대)의 Spot host 에서 ECS service(DAEMON)를 실행. Spring Boot API 와 Valkey 를 하나의 task(host network, Valkey 는 127.0.0.1 만)로 돌리고, host 의 Nginx 가 TLS 종단과 `X-Origin-Verify` 검증을 담당 |
| On-Demand EC2 | cold standby. 평소에는 정지해 있고, Spot 을 쓸 수 없을 때만 workflow 가 기동해 같은 API 를 제공 |
| RDS | MariaDB 10.11, private subnet, 암호화, public access 비활성. 앱은 `sslMode=verify-full` 로 접속. 야간과 주말에는 정지 |
| ECR | API 이미지를 full Git SHA 의 immutable tag 로 보관. 가동하는 image 는 Terraform 의 `ecs_api_image_sha` 로 고정 |
| Parameter Store | runtime 설정과 DB password / JWT secret 등의 SecureString |

### Runtime Orchestration

```mermaid
flowchart LR
    SCH[EventBridge Scheduler<br/>weekdays JST] --> DO[day-open<br/>07:15]
    SCH --> RC[ready-check<br/>08:00]
    SCH --> OG[origin-guard<br/>every 30 min 08:00-21:30]
    SCH --> DC[day-close<br/>22:00]
    EV[EventBridge rules<br/>Spot interruption / rebalance<br/>ASG / ECS task / OD state] --> OG
    DO --> ODS[od-standby]
    OG --> ODS
    DDB[(DynamoDB<br/>mode / lease / readiness)]
    DO <--> DDB
    RC <--> DDB
    OG <--> DDB
    DC <--> DDB
    ODS <--> DDB
    OG -->|EIP association| EIP((Elastic IP))
    DO -. failure .-> SNS[SNS alert]
    OG -. failure .-> SNS
    BK[Backstop schedules<br/>22:15-06:15 hourly] -.->|Spot ASG 0 / OD stop| CAP[Spot / On-Demand]
```

| Workflow | 기동 | 역할 |
|---|---|---|
| day-open | 평일 07:15 | RDS 를 기동하고 Spot 을 1 대로 scale out. Spot 이 늦으면 od-standby 로 On-Demand host 를 기동 |
| ready-check | 평일 08:00 | 개점 시각의 origin 과 readiness 를 대조 |
| origin-guard | 평일 08:00~21:30 30 분마다, EventBridge signal | Spot 중단 경고·rebalance·ASG·ECS task·On-Demand host 상태 변화를 받아 origin 을 대조하고, 필요하면 failover / failback 을 시작 |
| od-standby | day-open / origin-guard 에서 | On-Demand host 를 기동하고 end-to-end 확인 후 EIP 를 옮김(failover). OD 가동 1 시간 후 건강한 Spot 이 1 대 있으면 Spot 으로 복귀(failback, 하루 2 회까지) |
| day-close | 평일 22:00 | ECS 를 0 대로 줄이고 On-Demand host 를 정지한 뒤 EIP 를 대기 위치로 되돌림. RDS 는 22:30 에 정지 |

DynamoDB 제어 테이블이 runtime 의 유일한 상태입니다.

- **`mode`** — production / rehearsal scope 와 상태(`off`, `spot-active`, `failover-prep`, `od-active`, `failback`, `degraded` 등). 운영 실행에는 승인 참조가 붙은 arming 이 필요합니다.
- **`lock#runtime`** — 실행 중인 workflow 가 가진 lease(owner, token, 만료). runtime 을 바꾸는 조작 직전에 `Fence*` 조건부 쓰기로 token 을 확인하므로, lease 를 잃은 실행은 아무것도 바꿀 수 없습니다.
- **`ready#<instance>`** — host 별 readiness 증명(instance, image SHA, task definition, 유효 기한). failover / failback 은 유효한 증명이 있는 host 로만 수행합니다.
- **`day#<date>`** — 하루 기동·failback 횟수 등의 상한.

입력·arming·사전 snapshot 이 예상과 다르면 workflow 는 아무것도 쓰지 않고 `Failed` 로 끝납니다. 도중에 실패해도 추측으로 처리를 이어가지 않고 멈추며 SNS 로 알립니다(fail-closed). workflow 가 실패해도 야간에 비용이 계속 나가지 않도록, Spot ASG 를 0 대로 만드는 schedule 과 On-Demand host 정지 schedule 을 22:15~06:15 에 매시 독립적으로 실행합니다.

장애가 아닌 사건으로는 workflow 를 실패시키지 않습니다. Spot·ECS task·On-Demand host 의 일반적인 상태 변화나 day-close 의 scale-in 중에 도착하는 Spot 알림을 받은 workflow 는 lease 를 잡지 않고 아무것도 쓰지 않은 채 끝나며, SNS 알림도 보내지 않습니다. failback 중인 On-Demand host 는 그 host 를 정지하거나 복귀 대상으로 쓰는 부모 workflow 의 쓰기 기한(`failbackUntil`)까지 다른 workflow 가 건드리지 않습니다. prepare 가 기동 중인 On-Demand host 도 이번 기동의 readiness 가 증명되거나 prepare 의 쓰기 기간이 끝날 때까지 recovery 대상으로 삼지 않습니다.

### Why this architecture

- **ALB 와 NAT Gateway 를 쓰지 않음** — 트래픽이 적은 Demo 에서는 고정비가 가치를 넘기 때문에 host 를 public subnet 에 두고, Security Group 은 CloudFront prefix list 만 허용합니다. SG 만으로는 경로를 강제할 수 없으므로 Nginx 가 공유 secret header 를 검증합니다. RDS 는 private subnet 에 둡니다.
- **Spot 을 주 계통, On-Demand 를 cold standby 로** — Spot 으로 compute 비용을 낮추면서, Spot 을 못 구하거나 중단될 때의 대비로 정지 중에는 EBS 비용만 드는 On-Demand host 를 남깁니다.
- **origin 전환은 Elastic IP 로** — CloudFront origin 이름과 DNS 는 고정한 채 EIP 연결만 움직입니다. DNS TTL 대기도 distribution 갱신도 필요 없습니다.
- **운영을 state machine 과 lease 로 표현** — 기동·전환·정지를 cron script 가 아니라 Step Functions 로 구현해, 판단 조건과 실패 상태를 정의로 남깁니다. 여러 workflow 가 동시에 돌아도 DynamoDB lease 와 fencing 으로 쓸 수 있는 것은 하나뿐입니다.
- **origin TLS state 영속화** — Spot host 는 교체되는 것이 전제이므로 Let's Encrypt 인증서와 ACME account 를 private S3 에 저장하고 기동 시 복원합니다. 기동할 때마다 발급하면 duplicate certificate rate limit 에 걸리기 때문입니다.
- **immutable 한 릴리스 산출물** — image tag 는 full Git SHA 이고 `latest` 를 금지해, 실행 중인 이미지와 커밋이 항상 일대일로 대응합니다.
- **secret 을 image 에 넣지 않음** — 설정은 runtime 환경 변수로 주입하고 값은 Parameter Store 의 SecureString 에서 가져옵니다. CI 가 image 안에 secret 이 없음을 검증합니다.

### Cost Optimization

- Spot(t3a.medium)을 주 계통으로 하고 On-Demand host 는 정지 상태로 대기
- 평일 08:00~22:00 JST 외에는 ECS·On-Demand host·RDS 를 정지
- ALB·NAT Gateway·WAF·Multi-AZ·ElastiCache 를 쓰지 않고 Valkey 는 sidecar
- ECS 로그는 CloudWatch Logs 에 7 일 보관
- 월 Budget(세금 포함 30.30 USD)으로 70 / 90 / 100% 알림

ALB + ECS/Fargate + Multi-AZ 를 포함한 프로덕션 상정 참조 설계는 [aws-production.md](architecture/aws-production.md) 에 있습니다.

## Core Features

main branch 에 구현된 기능입니다.

| 영역 | Store | Admin |
|---|---|---|
| 인증 | 회원가입 / 로그인(JWT) | 관리자 로그인, `ROLE_ADMIN` 라우트 가드 |
| 상품 | 목록·상세, 키워드 검색, 가격대 필터, 정렬, 페이지네이션 | CRUD, 재고·공개 상태 관리 |
| 카테고리 | 필터링 | CRUD |
| 장바구니 | Valkey 에 보관. 추가 / 수량 변경 / 삭제 / 비우기 | — |
| Checkout | 장바구니에서 주문 생성 후 결제. 금액은 서버가 장바구니에서 산출 | — |
| 주문 | 목록 / 상세, 미결제 legacy 주문 취소 | 목록 / 상세, 서버 측 전이표에 따른 상태 변경 |
| Refund | 환불 요청, 미확정 환불의 재개(reconcile) | 고객이 시작한 환불을 포함한 처리와 reconcile |

## Backend Design Highlights

### Checkout 과 Refund 의 orchestration

결제 gateway 호출을 DB transaction 안에 두면 네트워크 대기 동안 lock 을 계속 붙잡게 됩니다. 그래서 외부 호출을 transaction 밖으로 빼고, 그 앞뒤를 독립된 transaction 으로 분할했습니다. 뒤에서 실패해도 앞에서 확정된 사실이 되돌려지지 않게 하기 위함입니다. 각 단계는 개별 Spring bean 으로 구현했습니다. 같은 클래스 안에서 호출하면 proxy 를 거치지 않아 `@Transactional` 경계가 사라지기 때문입니다.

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

- **Idempotency key 와 request fingerprint** — 같은 key 로 재전송하면 원래 결과를 재생합니다. 같은 key 로 다른 내용(금액이나 대상 charge)이 오면 fail-closed 로 거부합니다.
- **Row lock** — 고객과 운영자가 같은 주문을 동시에 조작해도 동일한 주문 행의 lock 을 두고 경합하므로 환불은 하나만 시작됩니다.
- **오래된 attempt 보호** — 환불 확정 단계는 주문 행 lock 아래에서 "지금 유효한 attempt" 를 DB 에 묻습니다. 거부된 과거 attempt 가 replay 돼도 새 환불이 확보한 `REFUND_PENDING` 을 해제하지 않습니다.
- **재고 복원 중복 방지** — 재고를 되돌리는 것은 조건부 UPDATE 가 실제로 상태를 전이시킨 transaction 뿐입니다. 같은 처리를 재실행해도 재고가 늘지 않습니다.
- **미확정 처리** — gateway 가 결과를 돌려주지 않으면 주문을 취소하지도 해제하지도 않고 보류합니다. 환불이 확정되지 않았는데 재고를 되돌리는 것도, 이미 환불됐을 수 있는 주문을 다시 출하 가능 상태로 만드는 것도 피하기 위함입니다.
- **server-side reconcile** — client 가 idempotency key 를 잃어도 서버에 저장된 attempt 의 key 로 처리를 재개할 수 있습니다. 저장된 key 를 client 에 돌려주지도, 새 key 를 기존 attempt 에 묶지도 않습니다.
- **알려진 trade-off** — checkout 의 마지막 단계인 장바구니 정리는 best-effort 입니다. 결제·주문·재고가 확정된 뒤 장바구니 정리 전에 프로세스가 죽으면 이미 구매한 행이 장바구니에 남을 수 있습니다. transaction 경계를 의도적으로 나눈 결과이며, 재시도마다 장바구니를 다시 차감해 고객이 나중에 담은 항목까지 지우는 것보다 안전하다고 판단했습니다.

## Database & Migration Safety

- **Flyway forward migration** — down script 를 두지 않고 전진만으로 운영합니다.
- **불변 조건을 DB 제약으로 보장** — 주문 status 의 CHECK, 환불 완료 attempt 에는 provider 참조 ID 필수, 한 주문에 성공한 charge 는 한 건까지 같은 조건을 애플리케이션이 아니라 DB 에서 보장합니다.
- **기존 데이터가 있는 DB 의 upgrade 를 검증** — Testcontainers 로 실제 MariaDB 에 대해 migration 을 검증합니다. 빈 테이블에서는 데이터를 바꾸는 migration 의 순서 오류가 드러나지 않기 때문입니다.
- **DDL 은 1 statement 로 묶기** — MariaDB 는 DDL 을 롤백하지 않으므로, CHECK 제약 교체는 `DROP` 과 `ADD` 를 나누지 않고 단일 `ALTER TABLE` 로 수행합니다. 중간에 실패해 제약이 사라진 상태가 되는 것을 피하기 위함입니다.

## CI/CD & Release Safety

```mermaid
flowchart TD
    PUSH[push to main] --> BE[Backend<br/>build / unit / integration]
    PUSH --> FE[Frontend<br/>lint / build]
    PUSH --> DK[Production Docker image<br/>contents / no secrets]
    BE --> PUB[Publish API image]
    DK --> PUB
    PUB --> GUARD{Flyway migration<br/>changed?}
    GUARD -->|yes| STOP[fail-closed<br/>record pending SHA<br/>manual release required]
    GUARD -->|no| IMG[immutable image in ECR<br/>build-only]
    IMG --> DFE[Deploy Store / Admin]
    BE --> DFE
    FE --> DFE
    DK --> DFE
    STOP -.-> SKIP[Frontend deploy skipped]
    IMG -.-> PIN[API release:<br/>Terraform ecs_api_image_sha pin]
```

- **Production image 검증** — 실행 이미지에 JAR 외의 빌드 산출물이 남지 않았는지, RDS CA bundle 이 올바른 권한으로 존재하는지, 환경 변수나 레이어 이력에 secret 이 없는지를 CI 가 확인합니다.
- **Migration guard** — 마지막으로 정상 가동한 릴리스와 이번 commit 사이에 Flyway migration 파일이나 설정 차이가 있으면 publish job 을 fail-closed 로 멈춥니다. 해당 SHA 는 "대기 중인 migration 릴리스" 로 Parameter Store 에 기록되어 수동 릴리스의 입력이 됩니다.
- **3 개의 release state** — "배포해야 할 SHA", "마지막으로 정상 가동한 SHA", "migration 대기 SHA" 를 Parameter Store 로 관리합니다. 롤백할 이미지가 없는 릴리스는 publish 시점에 거부합니다.
- **build-only CI** — CI 는 API image 를 publish 할 뿐, desired SHA 기록이나 host 배포는 하지 않습니다(Phase 6C-5c D3). API 릴리스는 Terraform 의 `ecs_api_image_sha` 를 pin 하는 PR 과 승인된 plan / apply 로 수행합니다.
- **운영과 측정에 같은 container 정의** — Spot host 크기를 정하기 위한 측정용 ECS stack 은 운영과 같은 Terraform local 에서 container 정의를 생성합니다. 운영 task definition 을 provider 가 읽어 온 값에 의존하지 않으므로, 운영 task definition 을 교체하는 apply 에서도 측정 쪽 plan 이 apply 도중에 바뀌지 않고, image 와 CORS 등의 설정은 항상 운영과 일치합니다.
- **CI 고속화** — runtime plan gate 는 397 개의 mutant 로 테스트 자체의 검출력을 확인합니다. mutant 마다 fork 해 병렬로 실행하고 첫 assertion failure 에서 중단합니다. 여기에 mutant 를 8 개 shard 로 나눠 병렬 job 으로 실행하고, 모든 shard 결과를 집계해 397 개가 각각 한 번씩 kill 됐는지 확인합니다. mutant 수와 검증 강도는 그대로 두고 전체 mutation 을 실행하는 CI 를 260.1 분에서 7.9~9.9 분으로 단축했습니다(약 96~97%, 실측). gate 가 읽지 않는다고 확인된 변경에서는 mutation 을 생략하며, 애플리케이션만 바뀐 변경은 약 3 분(실측), cold standby 와 무관한 Terraform 변경도 약 3 분으로 예상합니다(추정).
- **frontend / backend 순서** — frontend 배포는 API image publish 성공을 전제로 합니다. migration guard 로 멈춘 릴리스에서 frontend 만 앞서 나가면 가동 중인 backend 에 없는 endpoint 를 호출하기 때문입니다. CI 는 API 를 배포하지 않으므로, 새 endpoint 가 필요한 frontend 는 해당 `ecs_api_image_sha` 를 apply 한 뒤에 `demo-frontend` 승인을 합니다.
- **short-lived credential** — GitHub Actions 는 OIDC 로 AWS role 을 assume 합니다. static access key 는 저장하지 않습니다.

## Security

| 영역 | 구현 |
|---|---|
| 인증 / 인가 | JWT. `/api/admin/**` 는 `ROLE_ADMIN`, 사용자는 자기 주문만 조작 가능 |
| 정보 노출 억제 | 타인 주문에 대한 조작은 "권한 없음" 이 아니라 "존재하지 않음" 으로 응답해 ID 실재를 추측하지 못하게 함 |
| DB 접속 | `sslMode=verify-full` 과 RDS Tokyo CA bundle. system trust store fallback 비활성 |
| Cache 접속 | Demo 에서는 Valkey 를 외부에 노출하지 않고 Spring Boot 와 같은 host 안에서만 접근합니다(ECS host 에서는 127.0.0.1 에 bind, On-Demand host 에서는 private Docker network). 이 구성에서는 TLS 와 인증을 쓰지 않는 Demo 한정의 명시적 예외를 둡니다. production profile 에서는 Valkey TLS 와 username / password 를 강제합니다 |
| Secret | image 에 넣지 않고 Parameter Store 의 SecureString 에서 취득 |
| IMDS | host network container 가 instance role 자격증명을 가져가지 못하도록, ECS host 에서는 root 외 프로세스의 IMDS 통신을 차단 |
| Container | multi-stage build, non-root 실행 |
| API 문서 | OpenAPI UI 는 production profile 에서 기본 비활성 |
| 네트워크 | RDS 는 private. host 직접 접근은 SG 로 차단하고 Nginx 가 origin header 검증 |
| AWS 인증 | GitHub OIDC 기반 단기 자격증명만 사용. 운영 workflow 의 role 은 대상 resource 를 ARN 으로 한정 |

## Tech Stack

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

## Repository Structure

```
apps/api          Kotlin / Spring Boot API(domain / application / infra / presentation)
apps/store-web    Store frontend(React + TypeScript)
apps/admin-web    Admin frontend(React + TypeScript)
packages          workspace 공유 패키지(contracts / i18n / ui / config)
infra/terraform   AWS Demo 환경(Step Functions 정의 포함)과 IAM 권한의 Terraform
infra/runtime     배포·수렴·호스트 설정 스크립트와 검증 스위트
docs              아키텍처 설계와 ADR
```

## Local Development

Docker Desktop 과 Node.js 22 가 필요합니다. backend 를 로컬에서 직접 기동할 때만 Java 21 을 사용합니다.

```zsh
git clone git@github.com:nagi4757/ec-portfolio.git
cd ec-portfolio
npm install
cp .env.example .env            # DB / JWT 등 로컬 값 설정

docker compose up -d            # API + MariaDB + Valkey
npm run dev:store               # Store
npm run dev:admin               # Admin
```

Flyway migration 은 기동 시 자동 적용됩니다. Java 21 로 backend 를 직접 기동하는 경우는 다음과 같습니다.

```zsh
cd apps/api
set -a && source ../../.env && set +a
./gradlew bootRun
```

배포와 운영 절차는 [infra/runtime/demo/README.md](../infra/runtime/demo/README.md), 인프라 구성은 [infra/terraform/demo/README.md](../infra/terraform/demo/README.md) 를 참고하세요.

## Testing

```zsh
cd apps/api
./gradlew test                  # unit
./gradlew integrationTest       # Testcontainers(MariaDB 와 Redis 7 기동)

npm run test  --workspace=store-web
npm run lint  --workspace=store-web
npm run build --workspace=store-web
```

`integrationTest` 에는 checkout / refund orchestration, 동시성, DB 제약, migration upgrade 검증이 포함됩니다. 배포 스크립트는 `infra/runtime/demo/*.test.sh` 에, Step Functions 정의와 Terraform plan gate 는 `infra/terraform/demo/scripts` 에 자체 검증 스위트(mutation test 포함)를 갖고 있으며 CI 에서 실행됩니다.

## Status & Roadmap

**Completed**

- 인증·상품·카테고리·검색·장바구니·주문, Checkout 과 결제 orchestration, Refund orchestration 과 server-side reconcile
- AWS Demo 환경의 Terraform 화, GitHub OIDC, build-only CI, migration guard 와 release state 관리
- ECS on EC2 Spot 과 Valkey sidecar, origin TLS state 의 S3 영속화
- On-Demand cold standby 와 Step Functions / DynamoDB 기반 runtime 제어(5 workflow)의 운영 적용
- 정시 운영(운영 환경): 2026-12-07 22:00 day-close(22:30 완료)와 22:30 RDS 정지, 2026-12-08 07:15 day-open(Spot 을 origin 으로 07:55 완료)과 08:00 ready-check 가 수동 조작 없이 성공. 첫 정시 기동(2026-12-07)은 Scheduler 입력의 escape 결함을 workflow 입력 검증이 거부해 아무것도 바꾸지 않고 멈췄기 때문에 수정을 적용했습니다
- 자동 failover: 리허설에서 Spot 에서 On-Demand 로의 전환을 확인. 2026-12-07 운영에서는 Spot 을 기다릴 수 없는 시각의 기동에서 od-standby 가 On-Demand host 를 자동으로 기동해 origin 으로 삼고 API 응답(HTTP 200)을 확인
- 자동 failback: 2026-12-07 운영에서, On-Demand host 가동 1 시간 후인 11:00 origin-guard tick 을 기점으로 수동 조작 없이 Spot 으로 복귀함을 확인(mode `spot-active`, EIP holder 가 Spot, On-Demand host 정지, ECS task 1/1, API HTTP 200, runtime lock 해제). 다만 failback 을 시작한 부모 workflow 는 자식의 정지 처리가 먼저 lease 를 잡아 lease 를 다시 얻지 못하고 `FAILED` 로 끝났습니다(상태는 정상). 이 경합은 2026-12-08 에 수정을 적용했습니다(아래와 같이 운영 환경에서는 미확인)
- 운영 환경의 Spot 중단(2026-12-08 10:01 JST, 최초): 중단 경고를 받아 od-standby 가 On-Demand host 를 기동하고 10:05 에 EIP 를 옮겨 origin 으로 삼았으며, 11:30~11:34 에 새 Spot 으로 failback. 모두 수동 조작 없음. EIP 가 어느 host 에도 연결되지 않은 시간은 관측 52 초 이상, 추정 약 1.5 분입니다(사용자 측 영향은 미측정). 주변 실행 5 건이 `FAILED` 로 끝나 알림을 보냈습니다. 1 건은 failover 를 수행한 od-standby 자신의 결함(연결되지 않은 EIP 읽기)으로, 그 실행의 On-Demand host end-to-end 확인은 실행되지 않았습니다. 나머지는 같은 경고로 인한 transaction 경합(1 건), 중단 중인 host 의 health 실패(1 건), prepare 중의 불필요한 recovery(2 건)입니다. 수정은 아래와 같이 미적용입니다
- 사용자 도메인(`demo.yoonec.dev` / `admin.yoonec.dev` / `api.yoonec.dev`): 2026-12-07 적용 후 HTTPS, API 응답, CORS 확인
- 측정용 ECS stack 의 container 정의를 운영과 공통화(2026-12-08)
- plan gate mutation test 병렬화와 8 shard 분할로 CI 단축(260.1 분 → 7.9~9.9 분, 약 96~97%, 실측. mutant 397 개 유지)

**오프라인 테스트로 확인, 운영 환경에서는 미확인**

- runtime workflow 개선(2026-12-08 적용): 장애가 아닌 이벤트로 인한 `FAILED` 와 SNS 알림, failback 중 lease 경합, prepare 중인 On-Demand host 에 대한 이른 recovery 를 수정. ASL replay 테스트(442 건)와 mutation test(1,018 mutant)로 확인했으며, 운영 환경에서의 효과는 2026-12-08 이후 일상 운영에서 확인합니다
- 2026-12-08 Spot 중단에서 발견된 결함 수정(미적용): EIP holder 를 읽는 5 곳에서 연결되지 않은 EIP 를 'holder 없음'으로 다시 읽기. DynamoDB transaction 취소(`TransactionConflict`)를 최대 2 회 재시도. 중복 prepare, prepare 중의 recovery, 중단 알림 직후의 health 실패를 쓰기 없는 성공으로 종료. ASL replay 테스트(488 건)와 mutation test(1,059 mutant)로 확인했습니다. EIP 미연결 시간 단축은 포함하지 않습니다
- failback 에서 Spot end-to-end 확인이 실패했을 때 On-Demand host 로의 복귀와, failback 을 시작한 부모 workflow 가 비정상 종료했을 때의 On-Demand host 정지(ASL replay 테스트만)

**In Progress**

- Amazon Cognito 기반 인증: 인증 설계 방침을 Auth0 에서 Amazon Cognito 로 변경하고, 다음 개발 항목으로 착수

**Planned**

- 실제 결제 provider adapter 도입. 현재는 mock gateway 이며, 동일 idempotency key replay 보장 또는 provider status lookup 중 하나를 도입 전에 확인해야 합니다
- Valkey 영속화 방침 재검토. 현재 sidecar 는 영속화하지 않으므로 host 교체와 야간 정지 시 장바구니 내용이 사라집니다(Demo 로서 허용한 제약)

## Documentation

- [Demo AWS Architecture](architecture/aws-demo.md) — Demo 환경의 설계 의도, 네트워크 경계, 비용 산정
- [Production AWS Architecture](architecture/aws-production.md) — 프로덕션 상정 참조 설계
- [ADR-001](adr/ADR-001-cost-optimized-demo-aws.md) — 초기 단일 EC2 구성에서 ALB / ECS / NAT Gateway 를 채택하지 않은 판단(ECS 는 이후 EC2 Spot 위에서 채택)
- [Access Terraform](../infra/terraform/access/README.md) — Terraform Plan / Apply 권한과 guardrail
- [Runtime deployment](../infra/runtime/demo/README.md) / [Terraform](../infra/terraform/demo/README.md) — 운영 절차와 인프라 구성
