# EC Portfolio

**日本語** | [한국어](docs/README.ko.md) | [English](docs/README.en.md)

![Kotlin](https://img.shields.io/badge/Kotlin-2.0-7F52FF?logo=kotlin&logoColor=white) ![Spring Boot](https://img.shields.io/badge/Spring%20Boot-3.5-6DB33F?logo=springboot&logoColor=white) ![React](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black) ![TypeScript](https://img.shields.io/badge/TypeScript-3178C6?logo=typescript&logoColor=white) ![MariaDB](https://img.shields.io/badge/MariaDB-10.11-003545?logo=mariadb&logoColor=white) ![Docker](https://img.shields.io/badge/Docker-2496ED?logo=docker&logoColor=white) ![AWS](https://img.shields.io/badge/AWS-232F3E?logo=amazonwebservices&logoColor=white) ![Terraform](https://img.shields.io/badge/Terraform-844FBA?logo=terraform&logoColor=white) ![GitHub Actions](https://img.shields.io/badge/GitHub%20Actions-2088FF?logo=githubactions&logoColor=white)

Kotlin / Spring Boot と React / TypeScript で構築した EC サイトのポートフォリオです。商品・カート・注文の CRUD だけでなく、**決済と返金という「失敗しうる外部呼び出し」を含む処理をどう安全に設計するか**を主題にしています。決済 gateway の応答が失われたら、同じリクエストが二重に届いたら、DB migration を含む release を自動デプロイしてよいか — こうした判断を transaction 境界・idempotency・row lock・release guard として実装しました。

インフラは Terraform で管理し、GitHub Actions から OIDC で AWS を操作します。API の origin は **ECS on EC2 Spot** を主系、**停止状態の On-Demand EC2 を cold standby** とし、Step Functions と DynamoDB が平日 08:00〜22:00 JST の起動・監視・切り替え・停止を自動で行います。個人ポートフォリオとして月額コストを抑えるため、ALB と NAT Gateway は使いません。

## Highlights

- **Transaction 境界を分けた checkout** — 外部 gateway 呼び出しを DB transaction の外に置き、予約・結果記録・確定を独立した transaction に分離
- **返金の orchestration と復旧** — 注文行ロック下で「いま有効な refund attempt」を確認し、古い attempt の replay が新しい返金を壊さないよう保護
- **Idempotency と同時実行制御** — idempotency key、request fingerprint、`SELECT ... FOR UPDATE`、条件付き状態遷移による在庫復元の重複防止
- **Migration guard による fail-closed release** — Flyway migration を含む変更は自動 release を停止し、手動 release を要求
- **ECS on EC2 Spot と Valkey sidecar** — Spot host 上の ECS service で Spring Boot と Valkey を 1 つの task として実行し、ALB・NAT Gateway なしで origin を構成
- **On-Demand cold standby と自動 failover / failback** — Spot が確保できない・中断される場合は、停止中の On-Demand host を自動で起動し、Elastic IP を付け替えて origin を切り替え。健全な Spot が戻れば Spot へ戻す
- **Step Functions と DynamoDB による運用自動化** — 起動・監視・切り替え・停止を 5 つの state machine で実装。DynamoDB の lease（token・期限・fencing 付き条件書き込み）で、runtime を変更できる workflow を常に 1 つに限定
- **build-only CI と Terraform による release** — CI は immutable image の publish まで。API の release は Terraform の image SHA pin で行う。plan gate の mutation test（397 mutant）を並列化して 8 shard に分割し、CI を 260.1 分から 7.9〜9.9 分に短縮（約 96〜97%、実測）

## Demo

| | URL |
|---|---|
| Store | <https://demo.yoonec.dev> |
| Admin | <https://admin.yoonec.dev> |
| API | <https://api.yoonec.dev> |

> **ドメイン**: 3 つの CloudFront distribution に独自ドメインを設定しています。CloudFront の既定ドメイン（`*.cloudfront.net`）も引き続き有効で、frontend からの API 呼び出しと runtime の end-to-end 確認はこちらを使います。
>
> **稼働時間**: API は平日 08:00〜22:00 JST に稼働します。07:15 に day-open が RDS と Spot host を起動し、22:00 に day-close が runtime を停止、22:30 に RDS を停止します（`infra/terraform/demo/runtime_orchestration.tf`、`scheduler.tf`）。夜間と週末は API を停止しています。Store / Admin は S3 + CloudFront のため常時参照できます。
>
> **リリース反映**: DB migration を含む release は安全確認のため手動 release の対象となり、Demo への反映が main より遅れる場合があります。

UI の既定表示は日本語で、Store / Admin ともに画面上で日本語と韓国語を切り替えられます。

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

| Component | 役割 |
|---|---|
| CloudFront | Store / Admin / API を別 distribution で配信し、それぞれに独自ドメインと ACM 証明書（us-east-1、DNS 検証）を設定。TLS 終端、JP/KR geo restriction。API は必要な header だけを origin へ転送し、`X-Origin-Verify` を付与 |
| S3 | Store / Admin の静的成果物（private bucket + OAC）と、origin TLS state（Let's Encrypt 証明書と ACME account の tar、versioning 付き private bucket） |
| Elastic IP / Route 53 | `demo` / `admin` / `api.yoonec.dev` は Route 53 の alias（A / AAAA）で各 distribution を指す。origin 用の `origin-demo.yoonec.dev` は固定の Elastic IP を指す。origin の切り替えは EIP の付け替えだけで行い、DNS と CloudFront は変更しない |
| ECS on EC2 Spot | Auto Scaling group（t3a.medium、0〜2 台）の Spot host で ECS service（DAEMON）を実行。Spring Boot API と Valkey を 1 つの task（host network、Valkey は 127.0.0.1 のみ）で動かし、host の Nginx が TLS 終端と `X-Origin-Verify` の検証を行う |
| On-Demand EC2 | cold standby。通常は停止しており、Spot が使えないときだけ workflow が起動して同じ API を提供 |
| RDS | MariaDB 10.11、private subnet、暗号化、public access 無効。アプリは `sslMode=verify-full` で接続。夜間と週末は停止 |
| ECR | API イメージを full Git SHA の immutable tag で保持。稼働する image は Terraform の `ecs_api_image_sha` で固定 |
| Parameter Store | runtime 設定と DB password / JWT secret などの SecureString |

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

| Workflow | 起動 | 役割 |
|---|---|---|
| day-open | 平日 07:15 | RDS を起動し、Spot を 1 台に scale out。Spot が間に合わなければ od-standby で On-Demand host を起動 |
| ready-check | 平日 08:00 | 開店時刻の origin と readiness を照合 |
| origin-guard | 平日 08:00〜21:30 の 30 分ごと、EventBridge の signal | Spot の中断警告・rebalance・ASG・ECS task・On-Demand host の状態変化を受けて origin を照合し、必要なら failover / failback を開始 |
| od-standby | day-open / origin-guard から | On-Demand host を起動し、end-to-end の確認後に EIP を移す（failover）。OD 稼働から 1 時間後、健全な Spot が 1 台あれば Spot へ戻す（failback、1 日 2 回まで） |
| day-close | 平日 22:00 | ECS を 0 台にし、On-Demand host を停止して EIP を待機位置へ戻す。RDS は 22:30 に停止 |

DynamoDB の制御テーブルが runtime の唯一の状態です。

- **`mode`** — production / rehearsal の scope と状態（`off`、`spot-active`、`failover-prep`、`od-active`、`failback`、`degraded` など）。本番での実行は承認参照付きの arming を必要とします。
- **`lock#runtime`** — 実行中の workflow が持つ lease（owner、token、期限）。runtime を変更する操作の直前に `Fence*` の条件付き書き込みで token を確認するため、lease を失った実行は何も変更できません。
- **`ready#<instance>`** — host ごとの readiness の証明（instance、image SHA、task definition、有効期限）。failover / failback は有効な証明を持つ host にだけ行います。
- **`day#<date>`** — 1 日の起動・failback 回数などの上限。

入力・arming・事前の snapshot が想定と異なる場合、workflow は何も書き込まずに `Failed` で終わります。途中で失敗した場合も推測で処理を続けずに止まり、SNS で通知します（fail-closed）。workflow が失敗しても夜間に費用が流れ続けないよう、Spot ASG を 0 台にする schedule と On-Demand host の停止 schedule を、22:15〜06:15 に毎時、独立して実行します。

障害ではない事象では workflow を失敗させません。Spot・ECS task・On-Demand host の通常の状態変化や、day-close の scale-in 中に届く Spot 通知を受けた workflow は、lease を取らず何も書き込まずに終了し、SNS 通知も出しません。failback 中の On-Demand host には、その host を停止するか復帰先として使う親 workflow の書き込み期限（`failbackUntil`）まで、他の workflow は触れません。prepare が起動中の On-Demand host も、今回の起動の readiness が証明されるか prepare の書き込み期間が終わるまで、recovery の対象にしません。

### Why this architecture

- **ALB と NAT Gateway を使わない** — 低トラフィックの Demo では固定費が価値を上回るため、host を public subnet に置き、Security Group は CloudFront の prefix list だけを許可します。SG だけでは経路を強制できないため、Nginx が共有 secret header を検証します。RDS は private subnet に残します。
- **Spot を主系、On-Demand を cold standby に** — Spot で compute コストを下げつつ、Spot が取れない・中断されるときの受け皿として、停止中は EBS 分しか課金されない On-Demand host を残します。
- **origin の切り替えは Elastic IP で** — CloudFront の origin 名と DNS は固定のまま、EIP の関連付けだけを動かします。DNS の TTL 待ちも distribution の更新も不要です。
- **運用を state machine と lease で表す** — 起動・切り替え・停止を cron script ではなく Step Functions で実装し、判断条件と失敗状態を定義として残します。複数の workflow が同時に動いても、DynamoDB の lease と fencing で書き込めるのは 1 つだけです。
- **origin TLS state の永続化** — Spot host は置き換わる前提のため、Let's Encrypt の証明書と ACME account を private S3 に保存し、起動時に復元します。起動のたびに発行すると duplicate certificate の rate limit に到達するためです。
- **immutable なリリース成果物** — image tag は full Git SHA で `latest` を禁止し、実行中のイメージとコミットが常に一対一で対応します。
- **secret を image に入れない** — 設定は runtime 環境変数として注入し、値は Parameter Store の SecureString から取得します。CI が image 内に secret がないことを検証します。

### Cost Optimization

- Spot（t3a.medium）を主系にし、On-Demand host は停止状態で待機
- 平日 08:00〜22:00 JST 以外は ECS・On-Demand host・RDS を停止
- ALB・NAT Gateway・WAF・Multi-AZ・ElastiCache を使わず、Valkey は sidecar
- ECS のログは CloudWatch Logs に 7 日保持
- 月額 Budget（税込 30.30 USD）で 70 / 90 / 100% を通知

ALB + ECS/Fargate + Multi-AZ を含む本番想定の参照設計は [aws-production.md](docs/architecture/aws-production.md) にあります。

## Core Features

main branch に実装済みの機能です。

| 領域 | Store | Admin |
|---|---|---|
| 認証 | 会員登録 / ログイン（JWT） | 管理者ログイン、`ROLE_ADMIN` によるルートガード |
| 商品 | 一覧・詳細、キーワード検索、価格帯フィルタ、並び替え、ページネーション | CRUD、在庫・公開状態の管理 |
| カテゴリ | 絞り込み | CRUD |
| カート | Valkey 上で保持。追加 / 数量変更 / 削除 / 全消去 | — |
| Checkout | カートから注文を作成し決済。金額はサーバー側でカートから算出 | — |
| 注文 | 一覧 / 詳細、未決済の legacy 注文のキャンセル | 一覧 / 詳細、サーバー側の遷移表に従う状態変更 |
| Refund | 返金申請、未確定の返金の再開（reconcile） | 顧客が開始した返金を含む処理と reconcile |

## Backend Design Highlights

### Checkout と Refund の orchestration

決済 gateway の呼び出しを DB transaction の内側に置くと、ネットワーク待ちの間ロックを保持し続けます。そのため外部呼び出しを transaction の外に出し、その前後を独立した transaction に分割しています。後続の失敗が、先に確定した事実を巻き戻さないようにするためです。各段階は個別の Spring bean として実装しています。同一クラス内の呼び出しでは proxy を経由せず `@Transactional` の境界が失われるためです。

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

### Idempotency, 同時実行制御, 復旧

- **Idempotency key と request fingerprint** — 同じ key での再送は元の結果を再生します。同じ key で異なる内容（金額や対象の charge）が送られた場合は fail-closed で拒否します。
- **Row lock** — 顧客とオペレーターが同じ注文を同時に操作しても、同一の注文行のロックを奪い合うため、返金は一つしか開始されません。
- **古い attempt の保護** — 返金の確定処理は注文行のロック下で「いま有効な attempt」を DB に問い合わせます。拒否された過去の attempt が replay されても、新しい返金が確保した `REFUND_PENDING` を解除しません。
- **在庫復元の重複防止** — 在庫を戻すのは条件付き UPDATE が実際に状態を遷移させた transaction だけです。同じ処理を再実行しても在庫は増えません。
- **未確定の扱い** — gateway が結果を返さなかった場合、注文はキャンセルも解放もせず保留します。返金が確定していないのに在庫を戻すことも、返金済みかもしれない注文を出荷可能に戻すことも避けるためです。
- **server-side reconcile** — client が idempotency key を失っても、サーバーに保存された attempt の key で処理を再開できます。保存された key を client に返すことも、新しい key を既存 attempt に結び付けることもしません。
- **既知のトレードオフ** — checkout の最終段であるカート整理は best-effort です。決済・注文・在庫が確定した後、カート整理の前にプロセスが落ちると、購入済みの行がカートに残ることがあります。transaction 境界を意図的に分けた結果であり、再試行のたびにカートを引き直して顧客の追加分を消すよりも安全だと判断しています。

## Database & Migration Safety

- **Flyway forward migration** — down script を持たず、前進のみで運用します。
- **不変条件を DB 制約で担保** — 注文 status の CHECK、返金済み attempt には provider の参照 ID が必須、1 注文に成功した charge は 1 件まで、といった条件をアプリケーションではなく DB 側で保証します。
- **既存データを持つ DB の upgrade を検証** — Testcontainers で実際の MariaDB に対し migration を検証します。空のテーブルでは、データを書き換える migration の順序の誤りが検出できないためです。
- **DDL は 1 statement にまとめる** — MariaDB は DDL をロールバックしないため、CHECK 制約の差し替えは `DROP` と `ADD` を分けず単一の `ALTER TABLE` で行います。途中で失敗して制約が消えた状態になるのを避けるためです。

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

- **Production image の検証** — 実行イメージに JAR 以外のビルド成果物が残っていないこと、RDS の CA bundle が正しい権限で存在すること、環境変数やレイヤー履歴に secret が含まれないことを CI が確認します。
- **Migration guard** — 最後に正常稼働した release と今回の commit の間に Flyway の migration ファイルまたは設定の差分があれば、publish job を fail-closed で止めます。対象 SHA は「保留中の migration release」として Parameter Store に記録され、手動 release の入力になります。
- **3 つの release state** — 「デプロイすべき SHA」「最後に正常稼働した SHA」「migration 待ちの SHA」を Parameter Store で管理します。ロールバック先が存在しない release は publish 時点で拒否します。
- **build-only CI** — CI は API image を publish するだけで、desired SHA の記録や host へのデプロイは行いません（Phase 6C-5c D3）。API の release は Terraform の `ecs_api_image_sha` を pin する PR と、承認済みの plan / apply で行います。
- **本番と計測で同じ container 定義** — Spot host のサイズを決めるための計測用 ECS stack は、本番と同じ Terraform の local から container 定義を生成します。本番の task definition を provider が読み戻した値に依存しないため、本番の task definition を置き換える apply でも計測側の plan が apply 中に変わらず、image や CORS などの設定は常に本番と一致します。
- **CI の高速化** — runtime の plan gate は 397 個の mutant でテスト自体の検出力を確認しています。mutant ごとに fork して並列に実行し、最初の assertion failure で打ち切ります。さらに mutant を 8 つの shard に分けて並列の job で実行し、全 shard の結果を集計して 397 個がそれぞれ一度ずつ kill されたことを確認します。mutant の数と検証の強さは変えずに、全 mutation を実行する CI を 260.1 分から 7.9〜9.9 分に短縮しました（約 96〜97%、実測）。gate が読まないと確認できた変更では mutation を省略し、アプリケーションだけの変更は約 3 分（実測）、cold standby と無関係な Terraform の変更も約 3 分の見込みです（推定）。
- **frontend / backend の順序** — frontend のデプロイは API image の publish 成功を前提とします。migration guard で止まった release で frontend だけが先行すると、稼働中の backend に存在しない endpoint を呼び出すためです。CI は API をデプロイしないため、新しい endpoint を必要とする frontend は、対応する `ecs_api_image_sha` の apply 後に `demo-frontend` の承認を行います。
- **short-lived credential** — GitHub Actions は OIDC で AWS role を assume します。static な access key は保存していません。

## Security

| 領域 | 実装 |
|---|---|
| 認証 / 認可 | JWT。`/api/admin/**` は `ROLE_ADMIN`、ユーザーは自分の注文のみ操作可能 |
| 情報漏洩の抑止 | 他人の注文への操作は「権限なし」ではなく「存在しない」として応答し、ID の実在を推測させない |
| DB 接続 | `sslMode=verify-full` と RDS Tokyo CA bundle。system trust store への fallback を無効化 |
| Cache 接続 | Demo では Valkey を外部に公開せず、Spring Boot と同じ host の中からのみ到達させます（ECS host では 127.0.0.1 に bind、On-Demand host では private Docker network）。この構成では TLS と認証を使わない Demo 限定の明示的な例外としています。production profile では Valkey の TLS と username / password を必須にします |
| Secret | image に含めず、Parameter Store の SecureString から取得 |
| IMDS | host network の container から instance role の認証情報を取得できないよう、ECS host では root 以外のプロセスから IMDS への通信を遮断 |
| Container | multi-stage build、non-root 実行 |
| API ドキュメント | OpenAPI UI は production profile で既定無効 |
| ネットワーク | RDS は private。host への直接アクセスは SG で遮断し、Nginx が origin header を検証 |
| AWS 認証 | GitHub OIDC による短期認証情報のみ。運用 workflow の role は対象 resource を ARN で限定 |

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
apps/api          Kotlin / Spring Boot API（domain / application / infra / presentation）
apps/store-web    Store frontend（React + TypeScript）
apps/admin-web    Admin frontend（React + TypeScript）
packages          workspace 共有パッケージ（contracts / i18n / ui / config）
infra/terraform   AWS Demo 環境（Step Functions 定義を含む）と IAM 権限の Terraform
infra/runtime     デプロイ・収束・ホスト設定スクリプトとその検証スイート
docs              アーキテクチャ設計と ADR
```

## Local Development

Docker Desktop と Node.js 22 が必要です。backend をローカルで直接起動する場合のみ Java 21 を使います。

```zsh
git clone git@github.com:nagi4757/ec-portfolio.git
cd ec-portfolio
npm install
cp .env.example .env            # DB / JWT などのローカル値を設定

docker compose up -d            # API + MariaDB + Valkey
npm run dev:store               # Store
npm run dev:admin               # Admin
```

Flyway の migration は起動時に自動適用されます。Java 21 で backend を直接起動する場合は次のとおりです。

```zsh
cd apps/api
set -a && source ../../.env && set +a
./gradlew bootRun
```

デプロイと運用手順は [infra/runtime/demo/README.md](infra/runtime/demo/README.md)、インフラ構成は [infra/terraform/demo/README.md](infra/terraform/demo/README.md) を参照してください。

## Testing

```zsh
cd apps/api
./gradlew test                  # unit
./gradlew integrationTest       # Testcontainers（MariaDB と Redis 7 を起動）

npm run test  --workspace=store-web
npm run lint  --workspace=store-web
npm run build --workspace=store-web
```

`integrationTest` には checkout / refund の orchestration、同時実行、DB 制約、migration upgrade の検証が含まれます。デプロイスクリプトは `infra/runtime/demo/*.test.sh` に、Step Functions の定義と Terraform の plan gate は `infra/terraform/demo/scripts` に独自の検証スイート（mutation test を含む）を持ち、CI から実行されます。

## Status & Roadmap

**Completed**

- 認証・商品・カテゴリ・検索・カート・注文、Checkout と決済 orchestration、Refund orchestration と server-side reconcile
- AWS Demo 環境の Terraform 化、GitHub OIDC、build-only CI、migration guard と release state 管理
- ECS on EC2 Spot と Valkey sidecar、origin TLS state の S3 永続化
- On-Demand cold standby と、Step Functions / DynamoDB による runtime 制御（5 workflow）の本番適用
- 定時運用（本番）: 2026-12-07 22:00 の day-close（22:30 に完了）と 22:30 の RDS 停止、2026-12-08 07:15 の day-open（Spot を origin として 07:55 に完了）と 08:00 の ready-check が、手動の操作なしで成功。初回（2026-12-07）の定時起動は、Scheduler 入力の escape 不具合を workflow の入力検証が拒否し、何も変更せずに停止したため、修正を適用しています
- 自動 failover: リハーサルで Spot から On-Demand への切り替えを確認。2026-12-07 の本番では、Spot を待てない時刻の起動で od-standby が On-Demand host を自動で起動して origin とし、API の応答（HTTP 200）を確認
- 自動 failback: 2026-12-07 の本番で、On-Demand host の稼働から 1 時間後の 11:00 の origin-guard tick を起点に、手動の操作なしで Spot へ戻ることを確認（mode `spot-active`、EIP holder が Spot、On-Demand host 停止、ECS task 1/1、API HTTP 200、runtime lock 解放）。ただし、failback を開始した親 workflow は、子の停止処理が先に lease を取得したため lease を再取得できず `FAILED` で終了しました（状態は正しい）。この競合は 2026-12-08 に修正を適用しています（下記のとおり本番では未確認）
- 本番での Spot 中断（2026-12-08 10:01 JST、初回）: 中断警告を受けて od-standby が On-Demand host を起動し、10:05 に EIP を移して origin とし、11:30〜11:34 に新しい Spot へ failback。いずれも手動の操作なし。EIP がどの host にも関連付いていない時間は、観測で 52 秒以上、推定で約 1.5 分です（利用者側への影響は未計測）。周辺の実行 5 件が `FAILED` で終了して通知しました。1 件は failover を行った od-standby 自身の不具合（関連付いていない EIP の読み取り）で、その実行の On-Demand host の end-to-end 確認は行われていません。残りは同じ警告による transaction の競合（1 件）、中断中の host の health 失敗（1 件）、prepare 中の不要な recovery（2 件）です。修正は下記のとおり未適用です
- 独自ドメイン（`demo.yoonec.dev` / `admin.yoonec.dev` / `api.yoonec.dev`）: 2026-12-07 に適用し、HTTPS、API の応答、CORS を確認
- 計測用 ECS stack の container 定義を本番と共通化（2026-12-08）
- plan gate の mutation test の並列化と 8 shard 分割による CI の短縮（260.1 分 → 7.9〜9.9 分、約 96〜97%、実測。mutant 397 個は維持）

**オフラインテストで確認済み・本番では未確認**

- runtime workflow の改善（2026-12-08 適用）: 障害ではないイベントによる `FAILED` と SNS 通知、failback 中の lease 競合、prepare 中の On-Demand host に対する早すぎる recovery を修正。ASL の replay テスト（442 件）と mutation test（1,018 mutant）で確認済みで、本番での効果は 2026-12-08 以降の通常運用で確認します
- 2026-12-08 の Spot 中断で見つかった不具合の修正（未適用）: EIP の holder を読む 5 箇所で、関連付いていない EIP を「holder なし」として読み直す。DynamoDB transaction の取り消し（`TransactionConflict`）を 2 回まで再試行する。重複した prepare、prepare 中の recovery、中断通知の直後の health 失敗を、書き込みなしの成功として終了する。ASL の replay テスト（488 件）と mutation test（1,059 mutant）で確認済みです。EIP が関連付いていない時間の短縮は含みません
- failback で Spot の end-to-end 確認が失敗した場合の On-Demand host への復帰と、failback を開始した親 workflow が異常終了した場合の On-Demand host の停止（ASL の replay テストのみ）

**In Progress**

- Amazon Cognito による認証: 認証設計の方針を Auth0 から Amazon Cognito に変更し、次の開発項目として着手

**Planned**

- 実決済 provider adapter の導入。現在は mock gateway であり、同一 idempotency key の replay 保証または provider の status lookup のいずれかを導入前に確認する必要があります
- Valkey の永続化方針の見直し。現在の sidecar は永続化しないため、host の置き換えと夜間停止でカートの内容は失われます（Demo として許容している制約）

## Documentation

- [Demo AWS Architecture](docs/architecture/aws-demo.md) — Demo 環境の設計意図、ネットワーク境界、コスト試算
- [Production AWS Architecture](docs/architecture/aws-production.md) — 本番想定の参照設計
- [ADR-001](docs/adr/ADR-001-cost-optimized-demo-aws.md) — 当初の単一 EC2 構成で ALB / ECS / NAT Gateway を採用しなかった判断（ECS は後に EC2 Spot 上で採用）
- [Access Terraform](infra/terraform/access/README.md) — Terraform の Plan / Apply 権限と guardrail
- [Runtime deployment](infra/runtime/demo/README.md) / [Terraform](infra/terraform/demo/README.md) — 運用手順とインフラ構成
