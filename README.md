# EC Portfolio

**日本語** | [한국어](docs/README.ko.md) | [English](docs/README.en.md)

![Kotlin](https://img.shields.io/badge/Kotlin-2.0-7F52FF?logo=kotlin&logoColor=white) ![Spring Boot](https://img.shields.io/badge/Spring%20Boot-3.5-6DB33F?logo=springboot&logoColor=white) ![React](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black) ![TypeScript](https://img.shields.io/badge/TypeScript-3178C6?logo=typescript&logoColor=white) ![MariaDB](https://img.shields.io/badge/MariaDB-10.11-003545?logo=mariadb&logoColor=white) ![Docker](https://img.shields.io/badge/Docker-2496ED?logo=docker&logoColor=white) ![AWS](https://img.shields.io/badge/AWS-232F3E?logo=amazonwebservices&logoColor=white) ![Terraform](https://img.shields.io/badge/Terraform-844FBA?logo=terraform&logoColor=white) ![GitHub Actions](https://img.shields.io/badge/GitHub%20Actions-2088FF?logo=githubactions&logoColor=white)

## 目次

1. [プロジェクト概要](#プロジェクト概要)
2. [デモサイト](#デモサイト)
3. [主な機能と画面](#主な機能と画面)
4. [技術的な特徴](#技術的な特徴)
5. [システム構成](#システム構成)
6. [バックエンド設計](#バックエンド設計)
7. [インフラ運用の自動化](#インフラ運用の自動化)
8. [CI/CD とセキュリティ](#cicd-とセキュリティ)
9. [技術スタック](#技術スタック)
10. [開発環境の構築](#開発環境の構築)
11. [開発状況とロードマップ](#開発状況とロードマップ)
12. [技術ドキュメント](#技術ドキュメント)

## プロジェクト概要

Kotlin / Spring Boot と React / TypeScript で構築した EC サイトのポートフォリオです。商品・カート・注文の CRUD だけでなく、**決済と返金という「失敗しうる外部呼び出し」を含む処理をどう安全に設計するか**を主題にしています。決済 gateway の応答が失われたら、同じリクエストが二重に届いたら、DB migration を含む release を自動デプロイしてよいか — こうした判断を transaction 境界・idempotency・row lock・release guard として実装しました。

インフラは Terraform で管理し、GitHub Actions から OIDC で AWS を操作します。API の origin は **ECS on EC2 Spot** を稼働系、**停止状態の On-Demand EC2 を cold standby** とし、Step Functions と DynamoDB が平日 08:00〜22:00 JST の起動・監視・切り替え・停止を自動で行います。個人ポートフォリオとして月額コストを抑えるため、ALB と NAT Gateway は使いません。

この README では、状態を次のように区別して書きます。

| 表記 | 意味 |
|---|---|
| 本番適用済み | AWS の Demo 環境に適用し、実際の運用で動作を確認したもの |
| 未適用 | main に Merge 済みだが、AWS にはまだ適用していないもの |
| 本番では未確認 | 適用済みまたは実装済みで、オフラインテストでは確認したが、実際の運用ではまだ発生していないもの |
| 進行中・計画 | 設計中または未着手のもの |

## デモサイト

| | URL |
|---|---|
| Store | <https://demo.yoonec.dev> |
| Admin | <https://admin.yoonec.dev> |
| API | <https://api.yoonec.dev> |

- **稼働時間**: API は平日 08:00〜22:00 JST に稼働します。夜間と週末は API を停止しています。Store / Admin は S3 + CloudFront のため常時表示できますが、API の停止中はデータを読み込めません。
- **表示言語**: UI の既定は日本語で、Store / Admin ともに日本語と韓国語を切り替えられます。画面の文言はすべて ja / ko の翻訳リソースから表示し、キーの一致とハードコードの有無をテストで確認しています。金額は表示言語ではなく通貨（JPY）で書式を決めるため、韓国語でも円で表示します（例: 1,200円 / 1,200엔）。
- **ドメイン**: 3 つの CloudFront distribution に独自ドメインを設定しています。CloudFront の既定ドメイン（`*.cloudfront.net`）も有効で、frontend からの API 呼び出しと runtime の end-to-end 確認にはこちらを使います。
- **リリースの反映**: 既存のデータを変える可能性がある DB migration は人が確認してから反映するため、Demo への反映が main より遅れる場合があります。

## 主な機能と画面

main branch に実装済みの機能です。

| 領域 | Store | Admin |
|---|---|---|
| 認証 | 会員登録 / ログイン（JWT） | 管理者ログイン、`ROLE_ADMIN` によるルートガード |
| 商品 | 一覧・詳細、キーワード検索、価格帯フィルタ、並び替え、ページネーション | CRUD、在庫・公開状態の管理 |
| カテゴリ | 絞り込み | CRUD |
| カート | DynamoDB に保存（host の置き換えと夜間停止の後も残る設計。本番では未確認）。追加 / 数量変更 / 削除 / 全消去 | — |
| Checkout | カートから注文を作成し決済。金額はサーバー側でカートから算出 | — |
| 注文 | 一覧 / 詳細、領収書 PDF（日本語、韓国語）のダウンロード、未決済の legacy 注文のキャンセル | 一覧 / 詳細、サーバー側の遷移表に従う状態変更 |
| Refund | 返金申請、未確定の返金の再開（reconcile） | 顧客が開始した返金を含む処理と reconcile |

Demo の画面（2026-12-25 撮影）:

| Store（日本語） | Store（韓国語） |
|---|---|
| ![Store の商品一覧（日本語）](docs/images/demo-store-products-ja.jpg) | ![Store の商品一覧（韓国語）](docs/images/demo-store-products-ko.jpg) |

![Admin の商品管理（日本語）](docs/images/demo-admin-products-ja.jpg)

Admin の画面はヘッダーのアカウント表示をマスキングし、一覧の上から 7 件までを切り出しています。全 11 件には販売停止中の検証用商品（ID 4）が 1 件含まれ、この商品は 2026-12-08 から Store と公開 API には表示されていません（[検証用商品の運用手順](docs/demo-e2e-catalog.md)）。

## 技術的な特徴

- **Transaction 境界を分けた checkout** — 外部 gateway 呼び出しを DB transaction の外に置き、予約・結果記録・確定を独立した transaction に分離
- **返金の orchestration と復旧** — 注文行ロック下で「いま有効な refund attempt」を確認し、古い attempt の replay が新しい返金を壊さないよう保護
- **Idempotency と同時実行制御** — idempotency key、request fingerprint、`SELECT ... FOR UPDATE`、条件付き状態遷移による在庫復元の重複防止
- **Migration を判定する fail-closed release** — 追加だけの Flyway migration は自動で反映し、それ以外と判定できないものは停止して人の確認を要求
- **ECS on EC2 Spot と Valkey sidecar** — Spot host 上の ECS service で Spring Boot と Valkey を 1 つの task として実行し、ALB・NAT Gateway なしで origin を構成
- **On-Demand cold standby と自動 failover / failback** — Spot が確保できない・中断される場合は、停止中の On-Demand host を自動で起動し、Elastic IP を付け替えて origin を切り替え。健全な Spot が戻れば Spot へ戻す
- **Step Functions と DynamoDB による運用自動化** — 起動・監視・切り替え・停止を 5 つの state machine で実装。DynamoDB の lease（token・期限・fencing 付き条件書き込み）で、runtime を変更できる workflow を常に 1 つに限定
- **Merge だけで進む release** — main への Merge の後、CI が image を保存し、Step Functions が task を入れ替え、確認に失敗すれば前の image に自動で戻す。画面の配信まで 1 つの run で進む。plan gate の mutation test を 8 shard に分割して並列化し、全 mutant を実行する CI を 260.1 分から 7.9〜9.9 分に短縮（約 96〜97%、2026-12-07 に mutant 397 個で実測）

## システム構成

![システム構成（Demo 環境）](docs/diagrams/architecture.ja.svg)

実線が通常時のリクエスト経路、オレンジの破線が障害時の経路、点線が運用自動化による制御です。利用者のリクエストは CloudFront を通り、Store / Admin は S3、API は Elastic IP を持つ host に届きます。通常は ECS on EC2 Spot の host が Elastic IP を持ち、Spot が使えないときだけ停止中の On-Demand host を起動して Elastic IP を付け替えます。構成図は [`docs/diagrams/build_diagrams.py`](docs/diagrams/build_diagrams.py) から AWS 公式アイコンで生成しています。

| Component | 役割 |
|---|---|
| CloudFront | Store / Admin / API を別 distribution で配信。独自ドメインと ACM 証明書（us-east-1、DNS 検証）、TLS 終端、日本と韓国のみ許可する geo restriction。API は必要な header だけを origin へ転送し、`X-Origin-Verify` を付与 |
| S3 | Store / Admin の静的成果物（private bucket + OAC）と、origin TLS state（Let's Encrypt 証明書と ACME account、versioning 付き private bucket）、注文の領収書 PDF（private bucket、7 日で削除し、必要な時に作り直す） |
| Elastic IP / Route 53 | `demo` / `admin` / `api.yoonec.dev` は Route 53 の alias で各 distribution を指し、origin 用の `origin-demo.yoonec.dev` は固定の Elastic IP を指す。origin の切り替えは EIP の付け替えだけで行い、DNS と CloudFront は変更しない |
| ECS on EC2 Spot | Auto Scaling group（t3a.medium または t3.medium、0〜2 台）の Spot host で ECS service（DAEMON）を実行。Spring Boot API と Valkey を 1 つの task（host network、Valkey は 127.0.0.1 のみ）で動かし、host の Nginx が TLS 終端と `X-Origin-Verify` の検証を行う |
| On-Demand EC2 | cold standby（t3a.medium）。通常は停止しており、Spot が使えないときだけ workflow が起動して同じ API を Docker で提供 |
| DynamoDB | 会員のカート。1 商品 1 item、on-demand、期限切れは TTL で削除。API 専用の IAM role だけが読み書きする |
| RDS | MariaDB 10.11（db.t4g.micro、Single-AZ）、private subnet、暗号化、public access 無効。アプリは `sslMode=verify-full` で接続。夜間と週末は停止 |
| ECR / Parameter Store | API イメージを full Git SHA の immutable tag で保持。runtime 設定と DB password / JWT secret などの SecureString、release state を Parameter Store で管理 |

### この構成を選んだ理由

- **ALB と NAT Gateway を使わない** — 低トラフィックの Demo では固定費が価値を上回るため、host を public subnet に置き、Security Group は CloudFront の prefix list だけを許可します。SG だけでは経路を強制できないため、Nginx が共有 secret header を検証します。RDS は private subnet に残します。
- **Spot を稼働系、On-Demand を cold standby に** — Spot で compute コストを下げつつ、Spot が取れない・中断されるときの受け皿として、停止中は EBS 分しか課金されない On-Demand host を残します。
- **origin の切り替えは Elastic IP で** — CloudFront の origin 名と DNS は固定のまま、EIP の関連付けだけを動かします。DNS の TTL 待ちも distribution の更新も不要です。
- **運用を state machine と lease で表す** — 起動・切り替え・停止を cron script ではなく Step Functions で実装し、判断条件と失敗状態を定義として残します。複数の workflow が同時に動いても、DynamoDB の lease と fencing で書き込めるのは 1 つだけです。
- **origin TLS state の永続化** — Spot host は置き換わる前提のため、Let's Encrypt の証明書と ACME account を private S3 に保存し、起動時に復元します。起動のたびに発行すると duplicate certificate の rate limit に到達するためです。
- **immutable なリリース成果物** — image tag は full Git SHA で `latest` を禁止し、実行中のイメージとコミットが常に一対一で対応します。
- **secret を image に入れない** — 設定は runtime 環境変数として注入し、値は Parameter Store の SecureString から取得します。CI が image 内に secret がないことを検証します。

### コスト

- Spot（t3a.medium または t3.medium）を稼働系にし、On-Demand host は停止状態で待機（停止中は EBS のみ課金）
- 平日 08:00〜22:00 JST 以外は ECS・On-Demand host・RDS を停止
- ALB・NAT Gateway・WAF・Multi-AZ・ElastiCache を使わず、Valkey は sidecar
- ECS のログは CloudWatch Logs に 7 日保持
- 月額 Budget（税込 30.30 USD）で実績 70 / 90 / 100% と予測 90% を通知

実際の請求額はまだ集計していません。料金表と構成から計算した見積もりは、On-Demand host の稼働が月 6 時間の場合に税込で約 36 USD です。Step Functions の状態遷移は月約 55,000 回（約 1.3 USD）と見込んでいます。どちらも推定で、Budget の 30.30 USD を上回る見込みです。内訳と前提は [aws-demo.md](docs/architecture/aws-demo.md#cost) にあります。ALB + ECS/Fargate + Multi-AZ を含む本番想定の参照設計（未構築）は [aws-production.md](docs/architecture/aws-production.md) にあります。

## バックエンド設計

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

### Idempotency、同時実行制御、復旧

- **Idempotency key と request fingerprint** — 同じ key での再送は元の結果を再生します。同じ key で異なる内容（金額や対象の charge）が送られた場合は fail-closed で拒否します。
- **Row lock** — 顧客とオペレーターが同じ注文を同時に操作しても、同一の注文行のロックを奪い合うため、返金は一つしか開始されません。
- **古い attempt の保護** — 返金の確定処理は注文行のロック下で「いま有効な attempt」を DB に問い合わせます。拒否された過去の attempt が replay されても、新しい返金が確保した `REFUND_PENDING` を解除しません。
- **在庫復元の重複防止** — 在庫を戻すのは条件付き UPDATE が実際に状態を遷移させた transaction だけです。同じ処理を再実行しても在庫は増えません。
- **未確定の扱い** — gateway が結果を返さなかった場合、注文はキャンセルも解放もせず保留します。返金が確定していないのに在庫を戻すことも、返金済みかもしれない注文を出荷可能に戻すことも避けるためです。
- **server-side reconcile** — client が idempotency key を失っても、サーバーに保存された attempt の key で処理を再開できます。保存された key を client に返すことも、新しい key を既存 attempt に結び付けることもしません。
- **既知のトレードオフ** — checkout の最終段であるカート整理は best-effort です。決済・注文・在庫が確定した後、カート整理の前にプロセスが落ちると、購入済みの行がカートに残ることがあります。transaction 境界を意図的に分けた結果であり、再試行のたびにカートを引き直して顧客の追加分を消すよりも安全だと判断しています。

### データベースと migration の安全性

- **Flyway forward migration** — down script を持たず、前進のみで運用します。
- **不変条件を DB 制約で担保** — 注文 status の CHECK、返金済み attempt には provider の参照 ID が必須、1 注文に成功した charge は 1 件まで、といった条件をアプリケーションではなく DB 側で保証します。
- **既存データを持つ DB の upgrade を検証** — Testcontainers で実際の MariaDB に対し migration を検証します。空のテーブルでは、データを書き換える migration の順序の誤りが検出できないためです。
- **DDL は 1 statement にまとめる** — MariaDB は DDL をロールバックしないため、CHECK 制約の差し替えは `DROP` と `ADD` を分けず単一の `ALTER TABLE` で行います。途中で失敗して制約が消えた状態になるのを避けるためです。

## インフラ運用の自動化

![平日の自動運用と障害時の切り替え](docs/diagrams/operations.ja.svg)

EventBridge Scheduler と EventBridge が 5 つの Step Functions workflow を起動し、DynamoDB の制御テーブルが runtime の唯一の状態を持ちます。

| Workflow | 起動 | 役割 |
|---|---|---|
| day-open | 平日 07:15 | RDS を起動し、Spot を 1 台に scale out。Spot が間に合わなければ od-standby で On-Demand host を起動 |
| ready-check | 平日 08:00 | 開店時刻の origin と readiness を照合 |
| origin-guard | 平日 08:00〜21:30 の 30 分ごと、EventBridge の signal | Spot の中断警告・rebalance・ASG・ECS task・On-Demand host の状態変化を受けて origin を照合し、必要なら failover / failback を開始 |
| od-standby | day-open / origin-guard から | On-Demand host を起動し、end-to-end の確認後に EIP を移す（failover）。On-Demand の稼働から 1 時間後、健全な Spot が 1 台あれば Spot へ戻す（failback、1 日 2 回まで） |
| day-close | 平日 22:00 | ECS を 0 台にし、On-Demand host を停止して EIP を待機位置へ戻す。RDS は 22:30 に停止 |

- **書き込めるのは 1 つだけ** — 実行中の workflow は DynamoDB の lease（owner、token、期限）を持ち、runtime を変更する直前に条件付き書き込みで token を確認します（fencing）。lease を失った実行は何も変更できません。
- **fail-closed** — 入力や事前の状態が想定と異なる場合、workflow は何も書き込まずに止まり、途中の失敗は SNS で通知します。障害ではない通常の状態変化では失敗にしません。
- **夜間の停止保険** — workflow が失敗しても費用が流れ続けないよう、Spot を 0 台にする schedule と On-Demand host の停止 schedule を 22:15〜06:15 に毎時、独立して実行します。

状態の一覧、各 workflow の判定条件、運用記録の詳細は [aws-demo.md](docs/architecture/aws-demo.md#runtime-automation) にあります。

### 本番での実績

- **定時運用**: 2026-12-07 22:00 の day-close と 22:30 の RDS 停止、2026-12-08 07:15 の day-open と 08:00 の ready-check が、手動の操作なしで成功しました。初回（2026-12-07）の定時起動は、Scheduler 入力の escape 不具合を workflow の入力検証が拒否して何も変更せずに停止したため、修正を適用しています。
- **自動 failover / failback**: 2026-12-07 に、Spot を待てない時刻の起動で On-Demand host を自動で起動して origin とし、1 時間後の 11:00 の tick から手動の操作なしで Spot へ戻りました。
- **初めての本番 Spot 中断（2026-12-08）**: 10:01 の中断警告を受けて On-Demand host を起動し、10:05 に EIP を移して origin とし、11:30〜11:34 に新しい Spot へ戻しました。いずれも手動の操作はありません。EIP がどの host にも関連付いていない時間は、観測で 52 秒以上、推定で約 1.5 分です。利用者側への影響は計測していません。周辺の実行 5 件が `FAILED` で終了して通知し、その修正は同日 18:08 に AWS へ適用し、19:39 の convergence plan は `No changes` でした（[開発状況](#開発状況とロードマップ)）。
- **2 回目の本番 Spot 中断（2026-12-08 18:08）**: #115 の適用（18:08:22〜18:08:30）の直後、18:08:31 に中断警告を受けました。On-Demand host を起動して 18:11 に EIP を移して origin とし、19:30 の tick から 19:31〜19:32 に新しい Spot へ戻しました。手動の操作はなく、18:00 から convergence plan までの実行はすべて `SUCCEEDED` で終了しました。適用と中断の時刻は重なっていますが、因果関係は確認していません。EIP が関連付いていない時間と利用者側への影響は計測していません。
- **3 回目の本番 Spot 中断（2026-12-09）**: 09:19:12 の中断警告を受けて On-Demand host を起動し、09:21:50 に EIP を移して origin とし、10:30 の tick から 10:31:41 に新しい Spot へ戻しました（On-Demand host は 10:32:37 に停止）。手動の操作はなく、当日 12:01 までの `origin-guard` / `od-standby` の実行はすべて `SUCCEEDED` で終了しました。後継 Spot の起動は容量不足で 1 回失敗し、7 秒後の再試行で成功しました。EIP が関連付いていない時間は約 35 秒（実測）です。Spot host の draining で API の task が警告の直後に停止したため、API の不在は約 2 分 33 秒（推定）です。failback は EIP の再関連付けだけで切り替えました。外部からの HTTP probe はしておらず、利用者側の実際の停止時間は計測していません（[記録](docs/architecture/aws-demo.md#2026-12-09)）。
- **4 回目の本番 Spot 中断（2026-12-09 13:21）**: failover の EIP 関連付けが、終了中の Spot host のネットワークインターフェースと重なって 1 回失敗し、再試行されないまま `origin-guard` と `od-standby` が `FAILED` で終了して通知しました。復旧は手動の操作なしで 13:33 に完了しましたが、`degraded` からの復旧経路が readiness 済みの On-Demand host をいったん停止して再起動したため遅れました。EIP が関連付いていない時間は約 9 分（実測）、API の不在は約 12 分（推定）です。修正（確認済みの形式のエラーに限った再試行と、準備済みの On-Demand host の再利用）は 2026-12-10 に AWS へ適用しました（[#138](https://github.com/nagi4757/ec-portfolio/issues/138)、[記録](docs/architecture/aws-demo.md#2026-12-09)）。

## CI/CD とセキュリティ

![CI/CD とリリース](docs/diagrams/cicd.ja.svg)

- **Backend の自動 release** — main に Merge すると、テスト、image の保存、反映まで 1 つの run で進みます。人の操作は main への Merge だけです。API に変更がなければ反映しません。反映は Step Functions の `api-release` が行います。task を入れ替えて origin 経由で確認し、失敗すれば前の revision に自動で戻します。平日 08:05〜21:30 に Spot host が稼働しているときだけ実行します。それ以外の時刻の Merge では何も変えず、次の稼働時間に自動でやり直します。確認に失敗した release は、自動ではやり直しません。入れ替えの間、API は約 1〜2 分止まる見込みです（推定。未計測）。
- **Production image の検証** — 実行イメージに JAR 以外のビルド成果物が残っていないこと、RDS の CA bundle が正しい権限で存在すること、環境変数やレイヤー履歴に secret が含まれないことを CI が確認します。
- **Migration の判定** — 新しい Flyway migration を文ごとに判定します。追加だけで、既存の行でも失敗しないものは自動で反映します。それ以外と、判定できないものは、人が確認して `Run workflow` で反映します。どちらの場合も、稼働中の API が新しい schema で動くことを CI が確認し、復元できる時点が 15 分以内にあることを反映の直前に確認します。適用済みの migration ファイルを変更する PR は失敗します。
- **稼働中の image の記録** — 稼働中の image の SHA を Parameter Store に置きます。`api-release` が確認に成功した後に書き、CI は読むだけです。image と設定は同時に変えません。Terraform で変えた設定がまだ反映されていない間は、新しい image を拒否します。戻す image が ECR にない release も拒否します。
- **frontend / backend の順序** — 画面は、必要な API より先に配信しません。API に反映するものがないか、反映が成功した場合だけ Store / Admin の配信に進み、前回の配信から変更があるときだけ配信します。API の反映が停止、拒否、失敗した場合は配信しません。
- **Merge が release の承認** — `demo-backend` と `demo-frontend` の GitHub Environment は main だけを受け付け、承認者を置きません（2026-12-25 から）。Demo には実際の利用者がいないため、PR の CI と Merge の判断を確認の場にしています。Terraform の apply、確認が必要な migration、設定だけの反映、前の image への rollback は、人が始めます。image を保存する role は反映の権限を持ちません。
- **本番と計測で同じ container 定義** — Spot host のサイズを決めるための計測用 ECS stack は、本番と同じ Terraform の local から container 定義を生成します。
- **CI の高速化** — runtime の plan gate は mutant でテスト自体の検出力を確認しています（mutant は gate の変更とともに増えます）。mutant ごとに fork して並列に実行し、さらに 8 つの shard に分けて並列の job で実行します。全 shard の結果を集計し、すべての mutant がそれぞれ一度ずつ kill されたことを確認します。mutant を減らさず検証の強さを変えずに、全 mutation を実行する CI を 260.1 分から 7.9〜9.9 分に短縮しました（約 96〜97%、2026-12-07 に当時の 397 個で実測）。gate が読まないと確認できた変更では mutation を省略し、アプリケーションだけの変更は約 3 分です（実測）。さらに、各 mutant をまず記録済みの killer test の単独実行で判定し、それで kill されない mutant だけを suite 全体で判定する方式に変えました。mutant ごとの判定は従来と同じで、比較した 2 つの run でも一致しました。全 mutation を実行する cold standby の経路（最初の cold standby job の開始から最後の終了まで）は 36.4 分から 3.1 分、最も遅い shard は 1974 秒から 166 秒、cold standby の job の runner 使用量は 189.3 分から 17.8 分になりました（2026-12-15、同じ 650 個の mutant で main の push run と PR の run を 1 回ずつ比較した実測）。mutant を加える gate の変更では、同じ変更で記録も更新します。記録のない mutant は suite 全体で判定されるため、2026-12-19 には 827 個のうち 177 個が記録外で、cold standby の経路は 28.2 分に戻っていました（実測）。827 個すべてを記録し直した後（#201）は、cold standby の経路が PR の run で 4.2 分、main の push run で 4.1 分、最も遅い shard が 3.8 分と 3.5 分になり、827 個すべてが記録した killer の単独実行で kill されました（2026-12-21 に実測）。mutant が 1,200 個に増えた後の、全 mutation を実行する CI の全体は 6.1 分でした（2026-12-23、PR #225 の run で実測）。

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
| AWS 認証 | GitHub Actions は OIDC による短期認証情報のみで、static な access key は保存しない。運用 workflow の role は対象 resource を ARN で限定 |

## 技術スタック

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

## 開発環境の構築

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

### テスト

```zsh
cd apps/api
./gradlew test                  # unit
./gradlew integrationTest       # Testcontainers（MariaDB と Redis 7 を起動）

npm run test  --workspace=store-web
npm run lint  --workspace=store-web
npm run build --workspace=store-web
```

`integrationTest` には checkout / refund の orchestration、同時実行、DB 制約、migration upgrade の検証が含まれます。デプロイスクリプトは `infra/runtime/demo/*.test.sh` に、Step Functions の定義と Terraform の plan gate は `infra/terraform/demo/scripts` に独自の検証スイート（mutation test を含む）を持ち、CI から実行されます。

### リポジトリ構成

```
apps/api          Kotlin / Spring Boot API（domain / application / infra / presentation）
apps/store-web    Store frontend（React + TypeScript）
apps/admin-web    Admin frontend（React + TypeScript）
packages          workspace 共有パッケージ（contracts / i18n / ui / config）
infra/terraform   AWS Demo 環境（Step Functions 定義を含む）と IAM 権限の Terraform
infra/runtime     デプロイ・収束・ホスト設定スクリプトとその検証スイート
docs              アーキテクチャ設計、ADR、構成図
```

デプロイと運用手順は [infra/runtime/demo/README.md](infra/runtime/demo/README.md)、インフラ構成は [infra/terraform/demo/README.md](infra/terraform/demo/README.md) を参照してください。

## 開発状況とロードマップ

### 本番適用済み

- 認証・商品・カテゴリ・検索・カート・注文、Checkout と決済 orchestration、Refund orchestration と server-side reconcile
- AWS Demo 環境の Terraform 化、GitHub OIDC、build-only CI、migration guard と release state 管理
- ECS on EC2 Spot と Valkey sidecar、origin TLS state の S3 永続化
- On-Demand cold standby と、Step Functions / DynamoDB による runtime 制御（5 workflow）。定時運用、自動 failover / failback、本番の Spot 中断（2026-12-08〜12-23 に 22 回、うち Spot が稼働中だった 18 回で failover）からの復旧を確認（[本番での実績](#本番での実績)）
- 独自ドメイン（`demo.yoonec.dev` / `admin.yoonec.dev` / `api.yoonec.dev`）: 2026-12-07 に適用し、HTTPS、API の応答、CORS を確認
- 計測用 ECS stack の container 定義を本番と共通化（2026-12-08）
- Store / Admin の日本語・韓国語表示: 2026-12-09 に Demo へ配信し、Store と Admin の各 7 画面で表示言語と異なる文字がないことを実画面で確認（[#117](https://github.com/nagi4757/ec-portfolio/issues/117)）
- 金額と郵便番号の表示（[#133](https://github.com/nagi4757/ec-portfolio/issues/133)）: 2026-12-09 に Demo へ配信し、Store の商品一覧・詳細、注文履歴・詳細で金額が ja `円` / ko `엔`、注文詳細の郵便番号が ja `〒` / ko `우편번호` で表示されることを実画面で確認。Admin の金額表示はローカルのモック環境でのみ確認
- Spot 中断の failover の途中で、中断される Spot host の定期 refresh の失敗の記録が prepare による mode の変更（`failover-prep`）と重なった場合に、`od-standby` を `FAILED` ではなく `refresh-superseded` で終了する修正（[#152](https://github.com/nagi4757/ec-portfolio/issues/152)、2026-12-10 20:40 に AWS へ適用し、21:40 の convergence plan は `No changes`）。2026-12-14 11:05 の中断で、この経路が本番で実行され、`SUCCEEDED` で終了したことを確認しました
- 後継 Spot の launch の loop breaker（`CoolSpot`）の修正（[#154](https://github.com/nagi4757/ec-portfolio/issues/154)、P3-c3、2026-12-11 09:40 に AWS へ適用し、2026-12-14 09:11 の convergence plan は `No changes`）: 成功した launch も失敗と同じように数えて健全な Spot を終了し、60 分の cooldown が実際には 90 分になっていた不具合を直しました。最後の成功より後の失敗だけを数え、最後の失敗から 60 分後以降の最初の tick で launch を再開します。2026-12-14 11:05 の中断では、容量不足による launch の失敗 14 件の後、11:30 の tick で cooldown に入り、12:30 の tick で再開し、13:30 の tick から Spot に戻りました。次の経路は本番では未確認です: InService の後の readiness を待つ猶予（50 分）、lease 取得後の再判定での cooldown の取りやめ（`CooldownSuperseded`）、launch の失敗以外の理由による cooldown、1 日の回数の上限による再開の見送り
- failover の EIP 付け替え前の待機の短縮（[#124](https://github.com/nagi4757/ec-portfolio/issues/124)、P3-c5）: 中断警告か terminate hook が記録され、API の task が止まり、On-Demand host がこの起動で ready になっているときだけ、promote-od の 60 秒の安定化の待機を省く変更（2026-12-16 21:10 に AWS へ適用し、21:40 の convergence plan は `No changes`）。2026-12-18〜12-23 の 7 回の failover で動作し、昇格の開始から EIP の関連付けの成功までは 6.6〜6.8 秒でした（履歴を保存した 4 回の実測）。API の不在は、省略の前の 152〜157 秒（6 回）から 91〜95 秒（7 回）になりました（AWS の記録の時刻の差。一部は実行の終了時刻から計算）。EIP が関連付いていない時間は連続して観測しておらず、利用者側への影響も計測していません（[記録](docs/architecture/aws-demo.md#every-spot-interruption-2026-12-08-to-2026-12-23)）
- Spot の調達の多様化（[#155](https://github.com/nagi4757/ec-portfolio/issues/155) Stage 1）: Spot の Auto Scaling group を、同じ subnet（ap-northeast-1a）のまま `t3a.medium` と `t3.medium` の MixedInstancesPolicy（`price-capacity-optimized`、On-Demand 0%）にし、capacity 不足による後継 Spot の launch 失敗を減らします。On-Demand の cold standby は変えません。2026-12-15 23:25 に AWS へ適用し、2026-12-16 00:25 の convergence plan は `No changes`。翌朝の day-open の Spot は新しい launch template（version 6）から `t3a.medium` で起動しました。Stage 2（AZ の追加）は実施しません（2026-12-23 に決定）
- origin の Nginx での viewer ごとの制限（[#121](https://github.com/nagi4757/ec-portfolio/issues/121)）: CloudFront が付けた viewer の address ごとに、API 全体を 10 回/秒（burst 40）と同時 20 本、パスワードでのログインと会員登録をさらに 10 回/分（burst 5）に制限し、超過には API と同じ形式の `429` と `Retry-After` を返します。この設定を含む runtime bundle は 2026-12-22 09:09 に AWS へ適用し（Spot の launch template は version 7）、14:09 の convergence plan は `No changes` でした。適用後に version 7 から起動した Spot host は 2 台とも bootstrap に成功しました。適用後の定時の ready-check（2026-12-23 08:00）も成功しました。同日 11:10 に、Spot host が応答する公開 URL で、設計どおりの `200` と `429` を確認しました（同時 20 本の上限はローカルのテストだけで確認）。On-Demand host は、起動のたびに Spot と同じ bundle へ設定を合わせます。AWS への適用は 2026-12-25 11:34:29 に終わり、host へは 17:15 に導入し、17:21 に再起動後の host でこの制限が入ったことを確認しました。failover 中の公開 URL ではまだ確認していません（[#187](https://github.com/nagi4757/ec-portfolio/issues/187)）
- plan gate の mutation test の並列化と 8 shard 分割による CI の短縮（260.1 分 → 7.9〜9.9 分、約 96〜97%、2026-12-07 に mutant 397 個で実測。mutant は減らしていない）
- API の image だけを変える最初の release（Terraform の image pin、[#193](https://github.com/nagi4757/ec-portfolio/issues/193) までの Backend の変更と Flyway の V14〜V18）: image の SHA を 1 行変える PR、専用の plan gate で検査した saved plan、承認付きの apply で進めました。2026-12-24 22:47 に AWS へ適用し（`2 added / 2 changed / 2 destroyed`）、22:55 の convergence plan は `No changes`。2026-12-25 朝の day-open で Spot の task が V14〜V18 を適用し（API のログで 0.96 秒）、On-Demand の cold standby も同じ image に切り替え、Store / Admin を配信しました。この release では、Cognito と PAY.JP は無効のままにしました。前の image への rollback（`api-rollback`）は本番では実行していません
- PAY.JP test mode による決済（[#163](https://github.com/nagi4757/ec-portfolio/issues/163)）: 2026-12-25 18:56 に、Demo の決済を mock から PAY.JP API v2 の test mode に切り替えました（`payjp_demo_stage` は `on`）。実際の請求はありません。Payment Flow の status lookup に基づく 2 段階の checkout で、全額返金と結果不明の解消、Webhook と自動 reconciliation、新規 checkout の停止を含みます。同じ日に Demo で、3-D Secure を含む決済 3 件、全額返金 1 件、決済前のキャンセル 1 件を確認しました。Webhook はすべて 200、API の `ERROR` は 0 件で、キャンセルと返金の在庫は戻りました。API の停止中の決済、同じ Webhook の再送、新規 checkout の停止は Demo では確認していません（[ADR-004](docs/adr/ADR-004-payjp-v2-payment-provider.md)、[docs/payjp-demo-activation.md](docs/payjp-demo-activation.md)、[docs/payjp-local-test-mode.md](docs/payjp-local-test-mode.md)）
- 注文の領収書 PDF（[#229](https://github.com/nagi4757/ec-portfolio/issues/229)）: 2026-12-25 19:45 に Demo で有効にしました。韓国語の名前を含む注文の PDF を Store からダウンロードし、注文番号、金額、名前を確認しました

### 本番では未確認

- Backend の自動 release（[#235](https://github.com/nagi4757/ec-portfolio/issues/235)、AWS への適用は 2026-12-25 11:04:23 に終わり、11:04 の convergence plan は `No changes`）: 反映は 2026-12-25 に 6 回確認しました（コードだけ 1 回、migration V19 を含むもの 1 回、設定だけ 4 回。69〜102 秒で完了。最初の 3 回は外からも計測し、API が 200 以外を返したのは最大 37〜44 秒、2 秒間隔で実測）。3 回目からは承認ボタンもありません。失敗時の自動復帰と、稼働時間外の Merge の自動のやり直しは、ローカルのテストだけで確認しました
- runtime workflow の改善（2026-12-08 適用）: 障害ではないイベントによる `FAILED` と SNS 通知、failback 中の lease 競合、prepare 中の On-Demand host に対する早すぎる recovery を修正。ASL の replay テスト（当時 442 件）と mutation test（当時 1,018 mutant）で確認済みで、本番での効果は通常運用で確認します
- failback で Spot の end-to-end 確認が失敗した場合の On-Demand host への復帰と、failback を開始した親 workflow が異常終了した場合の On-Demand host の停止（ASL の replay テストのみ）
- 2026-12-08 の Spot 中断で見つかった不具合の修正（#115、2026-12-08 18:08 に AWS へ適用し、19:39 の convergence plan は `No changes`。18:08 の中断で、重複した prepare と prepare 中の recovery が本番で `SUCCEEDED` で終了したことを確認。そのほかの経路は本番では未確認）: EIP の holder を読む 5 箇所で、関連付いていない EIP を「holder なし」として読み直す。DynamoDB transaction の取り消し（`TransactionConflict`）を 2 回まで再試行する。重複した prepare、prepare 中の recovery、中断通知の直後の health 失敗を、書き込みなしの成功として終了する。ASL の replay テスト（当時 488 件）と mutation test（当時 1,059 mutant）で確認済みです。EIP が関連付いていない時間の短縮は含みません
- 2026-12-09 13:21 の Spot 中断で見つかった不具合の修正（[#138](https://github.com/nagi4757/ec-portfolio/issues/138)、2026-12-10 10:45 に AWS へ適用し、11:40 の convergence plan は `No changes`）: 終了中の Spot host のネットワークインターフェースと重なった EIP の関連付けを、確認済みの形式のエラーに限って再試行する。`degraded` からの復旧で、準備済みの On-Demand host を停止せずに再利用する。再試行は 2026-12-10 12:05 の中断で本番で動作しました。再利用の経路は本番では未確認です
- DynamoDB のカート（[#230](https://github.com/nagi4757/ec-portfolio/issues/230)）: 2026-12-25 20:16 に Demo の保存先を Valkey から切り替えました。商品の追加と再読み込みの後の表示は確認しました（`CART_UNAVAILABLE` と 5xx は 0 件）。夜間停止の後と、On-Demand host への切り替えの後にカートが残ることは、まだ確認していません

### 進行中

- Amazon Cognito による認証: 認証設計の方針を Auth0 から Amazon Cognito に変更し、着手しています。Terraform が Cognito user pool を作成・参照するための IAM 権限の設計と、Demo の Cognito リソース（user pool、Store / Admin の App Client など）の Terraform 定義を main に Merge しました。IAM 権限は 2026-12-10 に AWS へ適用しました。リソースの定義は未適用で、user pool は未作成です。定義は、user pool を作成する直前まで Demo root から外しています（`infra/terraform/demo/deferred/`）。設計は [ADR-002](docs/adr/ADR-002-cognito-authentication.md) にまとめています。API 側の Cognito access token の検証、ID の対応表（`user_identities`）、会員登録とメールアドレスの同期の API と、Store / Admin の Cognito ログイン（Authorization Code + PKCE、トークンはメモリだけに保持、会員登録・ログイン ID・パスワード再設定の案内、マイページ）は feature flag（既定 off）の後ろに実装し、2026-12-16 に main に Merge しました。2026-12-25 に Demo へ配布し（Flyway の V14 / V15 を適用）、Demo では無効のままです。現在の認証は自前の JWT です

### 既知の課題

- PAY.JP の返金の Webhook は、受信と記録だけで処理には使われていません。公式ガイドのイベント名は `refund.*` ですが、2026-12-25 に Demo へ届いた名前は `payment_refund.created` と `payment_refund.completed` で、API は対象外（`IGNORED`）として記録しました。返金は、返金の要求への応答、自動 reconciliation、画面からの再確認のどれかで確定します。同じ日の返金は応答で確定しました([#163](https://github.com/nagi4757/ec-portfolio/issues/163))。
- Spot host が起動後に 1 回だけ行う EIP の自己昇格が失敗すると、健全で readiness 済みの Spot があっても `origin-guard` はその Spot を昇格せず、EIP はどの host にも関連付かないまま On-Demand の起動（prepare）を待ちます。その日の起動回数（3 回）を使い切った日は、手動の昇格か 22:00 の `day-close` まで API が不在になります（replay で確認、本番では未発生）。修正（P3-c4）は 2026-12-16 に AWS に適用しました（本番では未確認。[#141](https://github.com/nagi4757/ec-portfolio/issues/141)）。
- Spot の中断警告で `od-standby` が mode を `failover-prep` に切り替えてから、同じ警告を扱う `origin-guard` が lease を待って中断を記録するまでの間（2026-12-21 11:46 は約 21 秒）、その間に始まった `origin-guard` の run は中断中の Spot を回復の対象として読みます。2026-12-21 はこの間の 3 件の run が書き込みなしで `FAILED` になり通知されました（failover は完了し、サービスは On-Demand host で継続）。ready が有効で rebalance の記録がない条件では、この run が prepare を `spot-active` に戻し、準備中の On-Demand host を停止します（replay で確認、本番では未発生）。修正（P3-c6）は、`od-standby` の event run が mode を切り替える前に、同じ fence の transaction で holder の中断警告か terminate hook を自分で記録する変更です。mode の切り替えと起動の記録の間（12-21 は約 0.1 秒）に始まった run は、修正後も書き込みなしで `FAILED` になります。2026-12-22 の適用前の中断（10:17、11:47）では、この競合は起きませんでした。修正は 2026-12-22 15:41 に適用し、15:42 の convergence plan は `No changes` でした。適用後の最初の中断（同日 16:05）では、`od-standby` の記録が mode の切り替えより先に成功し、failover を行った run は `SUCCEEDED` で終わりました。ただし `origin-guard` が先に記録していたため、確認できたのは既存の値を保つ動作だけです。`od-standby` が最初に記録する順序は、本番ではまだ起きていません（[#203](https://github.com/nagi4757/ec-portfolio/issues/203)）。
- 中断の記録がない prepare（定期 refresh が 2 回続けて失敗した Spot からの切り替え（guard-health）、または手動）では、On-Demand host の起動を待つ間に始まった `origin-guard` の照合が、まだ group にいて ready が有効な Spot を回復済みと読み、mode を `spot-active` に戻して、準備中の On-Demand host を停止します。guard-health では失敗の前の ready がまだ有効なことがあり、Spot が失敗を続けると prepare が繰り返されます。戻されるたびに昇格の回数（30 分に 2 回まで）と On-Demand host の起動回数（1 日 3 回まで）を使うため、昇格の上限に達した場合など、条件によっては failover が完了せず、mode が `failover-prep` のまま、EIP が失敗している Spot に残ります。その場合、その Spot が終了するか 22:00 の `day-close` になるまで自動では回復しません（replay で確認、本番では未確認）。上の P3-c6 はこの動作を変えません。修正（P3-c7）は、`origin-guard` が `od-standby` の prepare と同じ「refresh の失敗 2 回」（`healthFailures`）を、中断警告と同じく holder が離れる根拠として読み、回復済みとは読まない変更です。prepare が mode を切り替えてから開始を記録するまでの間に mode と day を読んだ run と、最初の読み取りの後に holder の中断警告が記録された run も、Spot に戻す昇格（promote-spot）では lease の取得後に mode と day を読み直し、書き込みなしで prepare に任せます（On-Demand host への昇格は読み直さず、従来どおりです）。障害のない Spot への手動の prepare は、この修正だけでは Spot に戻ります（次の P3-c9 で変更しました）。failback などの後、成功した refresh の前に失敗の回数が残っている間（次の refresh が予定どおり実行されて成功する前提で約 10〜40 分）の手動の prepare は、Spot に戻らず On-Demand host に切り替わり、昇格を 1 回多く使います。30 分に 2 回の上限で子の昇格が拒否された prepare は、修正後も自動では完了しません（prepare の開始から 80 分で `degraded`）。その後に自動で終わるのは、Spot が離れて EIP の holder がいなくなったときの On-Demand host の採用と、22:00 の `day-close` だけです。On-Demand host が起動している間は `od-standby` の prepare も受け付けられず、運用者による復旧（停止の後の prepare）は別の承認が必要な手動の実行です（[手順](infra/terraform/demo/README.md#operator-recovery-of-a-failover-stopped-by-the-promotion-limit-206)、replay で確認）。修正は 2026-12-22 20:11 に適用し、20:12 の convergence plan は `No changes` でした。guard-health の実際の動作は、本番ではまだ確認していません（[#204](https://github.com/nagi4757/ec-portfolio/issues/204)）。
- Spot が正常なときに運用者が On-Demand host への切り替え（手動の prepare）を行うと、Spot の ready が有効な間は `origin-guard` が Spot を回復済みと読んで `spot-active` に戻し、On-Demand host を停止します。その時点で On-Demand の起動 1 回と desired image SHA の書き込みは済んでいます。開始前に ready の期限切れを確認しても、`spot-active` で始まって lease を待っていた refresh が、mode の切り替えの後に ready を書き直すと同じ結果になります（replay で確認、本番での発生有無は未確認）。修正（P3-c9）は `od-standby` だけの変更です。refresh の smoke と ready の書き込みを `spot-active` のときだけに限ります。運用者の prepare は、EIP の holder を入力（`expectedHolder`）で指定した場合だけ受け付け、lease の取得後に holder を読み直し、mode の切り替えと同じ transaction で、その Spot の ready が期限切れであることを確かめます。満たさない場合は、mode、起動回数、desired image SHA、On-Demand host を変えずに `FAILED` で終わります（run の記録と lease の取得・解放は残ります）。入力の形が決められたものと違う prepare は、lease の前に終わります。中断警告、refresh の失敗、起動の遅れによる自動の prepare の動作は変わりません。中断警告のない prepare と重なった refresh は、書き込みの前に `FAILED` で終わり、通知が 1 件届きます。修正は 2026-12-23 08:40 に適用し、08:42 の convergence plan は `No changes` でした。同日 10:32 の refresh では、変更した 2 つの state が `spot-active` だけの条件で成功しました。手動の prepare と、mode の切り替えの後に refresh が拒否される経路は、本番ではまだ確認していません（[#208](https://github.com/nagi4757/ec-portfolio/issues/208)）。
- `day-open` と `od-standby` の次の 5 点は、修正（P3-c8）を 2026-12-23 13:40 に AWS へ適用し、13:42 の convergence plan は `No changes` でした。各項目では、修正前の動作を先に、修正後の動作をその後に書いています。修正後の動作は replay だけで確認し、本番ではまだ確認していません。
  - Spot が確認に成功した後も、前の refresh の失敗回数が残ることがあります。その場合、次の 1 回の失敗だけで On-Demand host への切り替えを要求します。修正は、朝の起動、07:55 の再確認、failback で Spot の確認に成功したとき、ready の記録と同じ transaction で回数を 0 に戻します（[#205](https://github.com/nagi4757/ec-portfolio/issues/205)）。
  - 同じ中断で始まった 2 つ目の prepare が、その日の 3 回目の起動と重なると、書き込みなしで `FAILED` になり通知されます（2026-12-22 16:05 に本番で 1 件。failover は完了）。修正は mode を読み直し、ほかの prepare が進行中なら正常に終わります。起動の上限（1 日 3 回）は変わりません（[#214](https://github.com/nagi4757/ec-portfolio/issues/214)）。
  - `day-open` が DB の起動を待つ間に RDS のマイナーバージョンアップグレードが始まると、待たずに失敗します。修正は、起動待ちと同じ 20 分を上限に、アップグレードの終了も待ちます。`day-open` の開始前からアップグレード中の場合は、修正後も書き込みなしで失敗します。アップグレード中は On-Demand host への failover も開始しません（[#213](https://github.com/nagi4757/ec-portfolio/issues/213)）。
  - 運用者が `od-standby` を手動の stop で実行すると、EIP の holder を確認しないため、サービス中の On-Demand host も停止します（replay で確認、本番では未発生）。修正は、手動の stop にも holder の指定（`expectedHolder`）を必須にし、lease の取得後に読み直して照合します。On-Demand host が holder なら、何も変えずに終わります。`origin-guard` が行う自動の stop には、holder の条件を加えません（[#220](https://github.com/nagi4757/ec-portfolio/issues/220)）。
  - `origin-guard` が最初に読んだ mode が、その後の読み取りの遅れ（再試行など、約 4 秒以上）で古くなると、failover が起動したばかりの On-Demand host を不要な起動と判断して停止します。Spot の中断による failover では、EIP の holder がないまま終わることがあります（replay で確認、本番では未発生）。修正は、`od-standby` の stop が lease の取得後に mode を読み直し、failover か failback の途中なら host を止めません。その場合、自動の stop は正常に終わり、運用者の stop は `FAILED` で終わります（[#222](https://github.com/nagi4757/ec-portfolio/issues/222)）。
- 中断の警告なしに Spot host が終了すると、次の定時の `origin-guard`（30 分ごと）まで復旧が始まりませんでした。2026-12-25 14:42 に Spot host を手動で終了したときは、15:00 の実行が On-Demand host を起動し、API は 21 分間応答しませんでした（実測）。修正は、host の終了の event でも切り替えを始める変更です。2026-12-26 02:40 に AWS へ適用し、適用後の plan は `No changes` でした。修正後の動作は replay だけで確認し、本番ではまだ確認していません（[#252](https://github.com/nagi4757/ec-portfolio/issues/252)）。中断の警告がある通常の Spot 中断では、警告の時点で切り替えを始めます。
- API の release の後に入れ替わった Spot host は、実行中の image の名前に digest が付くため、readiness の確認で拒否されていました（2026-12-25 16:30 に本番で 1 件。On-Demand host がサービスを続けました）。修正は、期待する tag の後ろに digest が付いた形も受け入れる変更です。2026-12-26 03:05 に AWS へ適用し、適用後の plan は `No changes` でした。修正後の動作は、本番ではまだ確認していません（[#253](https://github.com/nagi4757/ec-portfolio/issues/253)）。
- 朝の起動で Spot host は起動しても、公開前の確認に合格しないと、その日はサイトが自動では開きませんでした（replay で発見。本番で起きたことがあるかは確認していません）。修正は、確認の失敗と時間切れでも、Spot を確保できない朝と同じく On-Demand host で開く変更です。AWS への適用は 2026-12-27 11:08:23 に終わり、適用後の plan は `No changes` でした。追加した分岐の動作は replay だけで確認し、本番ではまだ検証していません（[#263](https://github.com/nagi4757/ec-portfolio/issues/263)）。
- Spot の空き容量不足の通知は、起動の失敗 1 回ごとではなく、不足の始まり、起動の一時停止、再開と、容量不足以外の原因の失敗だけに絞りました（2026-12-14 は 1 回の不足で 14 通。2026-12-25 10:33 に AWS へ適用、適用後の plan は `No changes`）。適用後の容量不足は、本番ではまだ起きていません（[#184](https://github.com/nagi4757/ec-portfolio/issues/184)）。

そのほかの未解決の課題は [GitHub Issues](https://github.com/nagi4757/ec-portfolio/issues) で管理しています。

## 技術ドキュメント

- [Demo AWS Architecture](docs/architecture/aws-demo.md) — Demo 環境の現在の構成、運用自動化の詳細、運用記録、コスト（英語）
- [Production AWS Architecture](docs/architecture/aws-production.md) — 本番を想定した目標構成。未構築（英語）
- [ADR-001](docs/adr/ADR-001-cost-optimized-demo-aws.md) — 当初の単一 EC2 構成で ALB / ECS / NAT Gateway を採用しなかった判断（ECS は後に EC2 Spot 上で採用。英語）
- [ADR-002](docs/adr/ADR-002-cognito-authentication.md) — Amazon Cognito による認証への移行の設計（内部 ID の維持、管理者権限の 3 条件、トークンの検証と保管、会員登録とアカウント復旧、移行とロールバック。英語）
- [ADR-003](docs/adr/ADR-003-cognito-account-management.md) — メールアドレス変更とパスワード変更の方式の比較と推奨案（提案中、#145。英語）
- [ADR-004](docs/adr/ADR-004-payjp-v2-payment-provider.md) — PAY.JP API v2 の冪等性と status lookup の契約の確認、Payment Flow による決済の設計（Demo は test mode で使用。英語）
- [ADR-005](docs/adr/ADR-005-dynamodb-cart.md) — カートを DynamoDB に保存する設計（保存先の比較、応答が失われても 1 回だけ数える書き込み、期限、障害時の動作。Demo で使用。英語）
- [Phase 5F-3c boot smoke](docs/phase5f3c-boot-smoke.md) — 起動時の自動収束を実環境で確認した記録（英語）
- [Cognito rollout](docs/cognito-rollout.md) — Cognito の PR の Merge 順序と実際の結果、設定の受け渡し、User Pool 作成後の Demo E2E の手順（PR の Merge は 2026-12-16、flag off での Demo への配布は 2026-12-25 に完了。User Pool の作成と Demo E2E は未実施。flag を有効にする前の条件を含みます。英語）
- [Access Terraform](infra/terraform/access/README.md) — Terraform の Plan / Apply 権限と guardrail
- [Runtime deployment](infra/runtime/demo/README.md) / [Terraform](infra/terraform/demo/README.md) — 運用手順とインフラ構成
- [構成図の生成](docs/diagrams/build_diagrams.py) — README の SVG 構成図（[アイコンの出典](docs/diagrams/icons/SOURCE.md)）
