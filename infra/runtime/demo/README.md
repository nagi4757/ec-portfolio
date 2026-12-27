# AWS Demo Runtime Deployment / HTTPS Origin Bundle

## 目的

このディレクトリは、Amazon Linux 2023のEC2ホストにDemo API Runtimeを構築するためのhost-side deployment bundleです。Phase 4Bで構築したAPI/Valkey runtime、Phase 4C-1のCloudFront origin向けNginx HTTPS reverse proxyに加え、Phase 4C-3ではLet's Encrypt DNS-01 certificate lifecycleを提供します。コードと運用契約だけを扱い、このPRではAWSへの接続、EC2操作、DNS変更、証明書発行、ECR push、Terraform操作を行いません。

Runtimeの構成は次のとおりです。

```text
EC2 host
├── Nginx
│   └── HTTPS :443 -> http://127.0.0.1:8080
├── API container
│   ├── SPRING_PROFILES_ACTIVE=demo
│   └── 127.0.0.1:8080 -> container:8080
└── Valkey container
    └── ec-portfolio-demo private Docker network only
```

CloudFrontからEC2 originへの通信はHTTPS `443`だけを使用します。Nginxは同一hostのloopback APIへHTTPでproxyし、Docker networkには参加しません。APIをpublic `8080`で公開せず、Valkeyもhost portを一切publishしません。TCP `80` listenerも作成しません。

## ファイル

| ファイル | 役割 |
| --- | --- |
| `bootstrap-host.sh` | Dockerのinstall/startと専用network作成 |
| `deploy-api.sh` | ECR pull、SSM secret取得、Valkey/APIの安全な起動・交換 |
| `deploy-api-from-ssm.sh` | SSM Parameter Storeからdeployment contractを解決し`deploy-api.sh`へ引き渡すhost-side wrapper（Phase 5F-2a） |
| `deploy-runtime.sh` | GitHub ActionsからSSM Run Commandで4 artifactを検証し、installerとwrapperを順に実行するCI側orchestrator（Phase 5F-2b / 5F-3b） |
| `deploy-origin-runtime.sh` | merge済みorigin/mainのorigin scripts、または起動時に使うfile一式（`RUNTIME_SET=boot`）を、SSM Run Commandでrelease別directoryへ検証付きで置くoperator用script |
| `install-api-convergence.sh` | runtime scriptsとboot convergence unitを冪等にinstall・enableするhost-side installer |
| `ec-portfolio-api-converge.service` | EC2起動時にdesired image SHAへ収束し、続けてorigin設定を承認済みbundleへ収束するsystemd oneshot unit |
| `converge-origin-runtime.sh` | On-Demand host専用。origin設定をSpotと同じ承認済みruntime bundleに合わせ、できない時は以前の設定のまま続ける（#187） |
| `refresh-api-credentials.sh` | On-Demand host専用。API 専用 role の短期 credential を取得し、API container が読む file に置く（#230） |
| `ec-portfolio-api-credentials.service` / `.timer` | 上の script を毎分起動するsystemd unit。更新は 15 分ごと |
| `ec-portfolio-api-credentials.conf` | container が mount する directory を起動のたびに作るtmpfiles.d設定 |
| `smoke-check.sh` | secret不要のcontainer、port、readiness検証 |
| `configure-origin.sh` | Nginx install、TLS origin設定、SSM origin verification設定 |
| `origin-smoke-check.sh` | HTTPS、証明書、origin verification、非公開portの検証 |
| `origin-token-rotation-check.sh` | origin verification token rotation中に、旧/新tokenの受理・拒否をhost上のrequestで検証 |
| `configure-acme.sh` | Certbot/Route 53 DNS-01によるorigin certificate発行とrenewal timer設定 |
| `renew-origin-cert.sh` | 対象certificateだけを更新し、変更時にNginxを安全にreload |
| `sync-origin-tls.sh` | Certbot durable state（package所有の`cli.ini`を除く`/etc/letsencrypt`）をS3へtar退避・復元するorigin TLS state永続化（Phase 6B） |
| `refresh-origin-tls.sh` | On-Demand host専用。`sync-origin-tls.sh`をlibraryとしてsourceし、既存stateを同じlineageのより新しいarchiveへ置き換える |
| `ec-portfolio-certbot-renew.service` | bounded certificate renewalを実行するsystemd oneshot unit |
| `ec-portfolio-certbot-renew.timer` | missed runを補完する永続systemd timer |
| `ec-portfolio-origin-tls-refresh.service` | On-Demand hostの起動時、Nginx・API convergence・renewalより前に`refresh-origin-tls.sh`を実行するsystemd oneshot unit（依存はorderingのみ） |
| `ecs-memory-probe.sh` | 別の計測用 ECS cluster の計測 task で使う非必須 sidecar。host / task のメモリ指標を読み取り専用で 1 行ずつ log へ出す（Phase 6C-5c S0。本番 task definition には含めない） |
| `ecs-measurement-load.sh` | 同じ計測 task の非必須 sidecar。同一 host の API（`127.0.0.1:8080`）へ公開 read-only GET だけを毎秒上限付きで送り、件数だけを log へ出す（Phase 6C-5c。本番 task definition・runtime bundle には含めない） |

bootstrapとdeployを分離することで、ホストの一度だけ必要な変更と、immutable image単位で繰り返すアプリケーションdeployを明確に分けます。Terraform `user_data`には接続せず、EC2 replacementを伴う構成変更も行いません。

## Host bootstrap

対象は標準のAmazon Linux 2023 x86_64 AMIです。AWS CLI v2と`curl-minimal`はAMIの標準契約として検証し、追加installはDocker packageだけに限定します。

```bash
sudo ./bootstrap-host.sh
```

scriptは再実行可能です。Docker daemonをenable/startし、`ec-portfolio-demo` bridge networkが存在しない場合だけ作成します。secret取得、ECR pull、Valkey/API起動は行いません。

参考:

- [Amazon Linux 2023でのDocker install](https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/install-docker.html)
- [Amazon Linux 2023のAWS CLI v2](https://docs.aws.amazon.com/linux/al2023/ug/awscli2.html)

## Deployment inputs

次の値はsecretではなく、実行前に承認済みの環境情報から設定します。

| 変数 | 内容 |
| --- | --- |
| `IMAGE_REF` | Demo ECR repositoryのfull reference。tagは40文字のGit SHAのみ |
| `DB_HOST` | private RDS endpoint |
| `DB_PORT` | MariaDB port |
| `DB_NAME` | database name |
| `DB_USERNAME` | database username |
| `APP_CORS_ALLOWED_ORIGINS` | 承認済みStore/Admin origin |
| `CART_STORE` | カートの保存先。`valkey` または `dynamodb`（#230） |
| `RECEIPT_STORAGE` | 領収書の保存先。`none` または `s3`（#229） |
| `RECEIPT_BUCKET` | 領収書の bucket 名 |

`IMAGE_REF`は次の形式です。AWS account IDをrepositoryにハードコードせず、承認済みinfra handoffから`ECR_REGISTRY`を取得します。

```bash
export IMAGE_REF="${ECR_REGISTRY}/ec-portfolio-demo-api:${GIT_SHA}"
export DB_HOST="${RDS_ENDPOINT}"
export DB_PORT="3306"
export DB_NAME="ec"
export DB_USERNAME="ec_admin"
export APP_CORS_ALLOWED_ORIGINS="https://demo.example.invalid"
export CART_STORE="valkey"
export RECEIPT_STORAGE="none"
export RECEIPT_BUCKET="ec-portfolio-demo-receipts-e404b47e"

sudo --preserve-env=IMAGE_REF,DB_HOST,DB_PORT,DB_NAME,DB_USERNAME,APP_CORS_ALLOWED_ORIGINS,CART_STORE,RECEIPT_STORAGE,RECEIPT_BUCKET \
  ./deploy-api.sh
```

`IMAGE_REF`が空、`:latest`、full ECR referenceではない、または40文字のlowercase Git SHA tagではない場合、deployは開始前に失敗します。image buildやECR pushはこのbundleの責務ではありません。

### PAY.JP test mode（`payjp_demo_stage=on` の時だけ）

PAY.JP を使う時だけ、次の 3 つも渡します。`deploy-api-from-ssm.sh` は、API service が今動かしている task definition revision の`environment`から読みます。

| 変数 | 内容 |
| --- | --- |
| `PAYMENT_PROVIDER` | 空（mock provider）または `payjp` |
| `PAYJP_PUBLIC_KEY` | `pk_test_` の public key。`payjp` の時だけ必須 |
| `PAYJP_NEW_CHECKOUTS_ENABLED` | `true` または `false`（drain）。`payjp` の時だけ必須 |

- **決済、カート、領収書、Cognito の設定は、service の revision だけから取ります。** Terraform の apply は task template だけを変え、`api-release`が service に反映します。parameter に置くと、apply の後、反映の前に failover した時に、Spot と standby の決済方法が違ってしまいます。revision から取れば、反映前も、反映が rollback された後も、2 つの host は同じ設定です。
- service（`ecs:DescribeServices`）または revision（`ecs:DescribeTaskDefinition`）を読めない時は、理由を問わず deploy しません。mock とみなすと、権限を失っただけで決済方法が変わるためです（#217）。
- revision に provider がない、または `mock` の時は mock provider のまま deploy します（log: `The Demo uses the mock payment provider.`）。`mock` と `payjp` 以外の値では deploy しません。
- 値が `payjp` の時は、test mode、public key、switch が必須で、形式（`pk_test_`、`true|false`）が違えば deploy しません。live key は受け付けません。
- 収束は image と設定 digest の両方を比べます（#196）。設定だけが変わっても、standby は次の起動で API container を作り直します。digest に secret の値は含まれないので、secret の入れ替えは [Demo Terraform README](../../terraform/demo/README.md#a-new-secret-key-or-webhook-token) の手順で行います。

### カートと領収書の保存先（#230、#229）

> **現在の状態**: 領収書は S3、カートは DynamoDB を使います（[Demo Terraform README](../../terraform/demo/README.md#carts-and-receipts-on-aws-230-229)）。

`deploy-api-from-ssm.sh`は、service の revision の`APP_CART_STORE`、`APP_RECEIPT_STORAGE`、`APP_RECEIPT_S3_BUCKET`を上の 3 つの変数で渡します。Spot の task と同じ値です。

- 3 つとも揃っているか、3 つともないか（`api_storage.tf`より前の revision。カートは Valkey、領収書なし）のどちらかです。一部だけの時と、revision を読めない時は deploy しません。`valkey`とみなすと、全員のカートが空に見える standby を作り、成功と報告してしまうためです。
- **この script は、`api_storage.tf`を適用し、収束 plan が`No changes`になった後にだけ導入します。**
- 値は設定 digest に含まれます。片方の機能を切り替えると、standby は次の起動で API container を作り直します。

### Cognito と legacy sign-in（#131、#221）

`deploy-api-from-ssm.sh`は、service の revision にある`APP_AUTH_`で始まる設定をすべて、空白区切りの`NAME=value`として`APP_AUTH_SETTINGS`で渡します。Spot の task と同じ値です。どれも secret ではありません（issuer と client ID は token に入る値で、client は PKCE の public client です）。

- revision に 1 つもなければ、Cognito なしで deploy します（log: `The service has no Cognito settings`）。API は自前の sign-in だけを使います。
- revision を読めない時は deploy しません。権限を失った standby が、Cognito なし、legacy `ADMIN` の sign-in ありで起動することはありません（#221）。
- `deploy-api.sh`は変更の前に、名前が既知の 7 つのどれかであること、値の形式、Cognito の 5 項目が揃っていること、legacy の flag が`APP_AUTH_COGNITO_ENABLED=true`の時だけであることを確かめます。知らない名前があれば、黙って落とさずに止まります。
- 値は設定 digest に含まれます。段階を変えると、standby は次の起動で API container を作り直します。

API は DynamoDB と S3 を、専用 role `ec-portfolio-demo-api-task`の credential で呼びます。IMDS guard のため container は host の role を使えないので、host の root が代わりに取得します。

1. `ec-portfolio-api-credentials.timer`が毎分`refresh-api-credentials.sh`を起動します。file が 15 分より新しければ、AWS を呼ばずに終わります。
2. `sts:AssumeRole`で 1 時間の credential を取得し、`/run/ec-portfolio/api-credentials/credentials.json`（`root:10001`、`0440`）を rename で置き換えます。
3. container は directory を読み取り専用で mount します。API は file を読み直すので、更新のたびの再起動は不要です。

| 状況 | 動作 |
| --- | --- |
| 1 回失敗した | 前の credential を残し、1 分後にやり直す |
| 45 分続けて失敗した | credential が切れ、カートと領収書だけが`503`になる。ほかの API は動く |
| 起動時に失敗した、または 45 秒で終わらない | API の収束はそのまま続く（順序だけの依存）。`od-readiness`もこの unit は見ない |

## Secret boundary

secretはcommand argumentやcaller environmentでは受け取りません。EC2 instance roleを使い、hostのAWS CLIが次のSecureStringを`--with-decryption`で取得します。

- `/ec-portfolio/demo/db/master-password`
- `/ec-portfolio/demo/app/auth-jwt-secret`
- `PAYMENT_PROVIDER=payjp` の時だけ: `/ec-portfolio/demo/payjp/secret-key`（`sk_test_` 以外は拒否）と `/ec-portfolio/demo/payjp/webhook-token`（16 文字以上、空白なし、API key ではないこと）

PAY.JP の 2 つの値は env file に `APP_PAYMENT_PAYJP_SECRETKEY` と `APP_PAYMENT_PAYJP_WEBHOOKTOKEN` として書き、mode は常に `test`、`APP_PAYMENT_PAYJP_DEMOTESTENABLED=true` です。拒否の message は parameter の名前だけを示し、値を出力しません（`deploy-api-payjp.test.sh`）。

値はstdout/stderrへ出力せず、`/run`配下のroot-only一時ファイルを通じてDockerに渡し、script終了時に削除します。API containerへ渡すのは、application環境変数と、API 専用 role の短期 credential の file（読み取り専用、上記。#230）だけです。host の role の credential、`~/.aws`、Docker socket、IMDS accessは渡しません。credential の値は log、command argument、環境変数に出しません。

## Valkey contract

Valkeyはofficial image `valkey/valkey:8.1.9-alpine`に固定します。`ec-portfolio-demo` network上でalias `valkey`を持ち、APIは次の値で接続します。

```text
REDIS_HOST=valkey
REDIS_PORT=6379
```

host port、public port、volumeは使用しません。`restart=unless-stopped`を使用し、Demoではephemeral dataを許容します。

参考: [Valkey supported releases](https://valkey.io/topics/releases/)

## Deployment and rollback

`deploy-api.sh`は次の順序で動作します。

1. root、必須command、Docker daemon、専用network、入力値を検証
2. `IMAGE_REF`からECR registry/Regionを抽出してhost側でlogin
3. immutable API imageをpull
4. pinned Valkey imageを確認・起動し、health checkを待機
5. SSM SecureStringを取得し、root-only runtime environmentを作成
6. host portを持たないcandidate APIでDB/Valkeyを含むreadinessを検証
7. 既存APIを停止・rollback名へ退避し、新APIを`127.0.0.1:8080`で起動
8. 最終readinessがHTTP 200かつ`UP`であることをbounded retryで確認

candidate検証後にだけ既存APIを停止します。最終APIの起動またはreadinessが失敗した場合、失敗containerを削除し、退避した旧containerを元の名前に戻して起動します。成功後は旧containerを削除します。より古いimageへ戻す手動rollbackも、同じscriptへ承認済みの過去Git SHA `IMAGE_REF`を渡して行います。

### signal終了時のrollback（Phase 5F-3b-0）

上記の rollback は EXIT trap の中にあり、終了 status が 0 以外のときだけ実行されます。bash は trap されていない SIGTERM で終了するときも EXIT trap を実行しますが、そこで観測される status は `0` です。そのため signal handler が無いと、**rollback がちょうど必要な場面で飛ばされます**。

これを避けるため `deploy-api.sh` は次を宣言しています。

```bash
trap 'exit 143' TERM
trap 'exit 130' INT
trap cleanup EXIT
```

`128 + signal` という慣例どおりの status で明示的に終了することで、既存の rollback 条件が signal 経路でも正しく評価されます。さらに `cleanup()` の先頭で `trap '' TERM INT` を宣言し、rollback の途中に 2 発目の signal が入って処理が半分で切れることを防いでいます。宣言の順序も重要で、status を保存し、signal を ignore にし、最後に EXIT trap を解除します。EXIT trap を先に解除すると、その隙に届いた 2 発目の signal が handler を再入して `exit` を呼び、解除済みの EXIT trap を素通りして rollback なしで終了し得ます。

#### cleanup 中の child process への影響

`trap '' TERM INT` が設定する SIG_IGN の disposition は、`cleanup()` が起動する **child process にも継承されます**。つまり rollback 中の `docker rm` / `rename` / `start` / `logout` も、後続の SIGTERM では中断されません。これは rollback を半分で終わらせないための意図的な挙動です。

裏返すと、`dockerd` や docker CLI が hang した場合に SIGTERM で断ち切ることはできません。したがって Phase 5F-3b で systemd unit を追加する際は、`TimeoutStopSec` 経過後の SIGKILL が最終的な上限として機能する必要があります。ただし SIGKILL では rollback を保証できません。

#### SIGKILL は保護できません

**SIGKILL は trap できないため、rollback を保証できません。** SIGKILL で中断された場合、旧 container が `-rollback` 名のまま残り、次回の deployment は `validate_prerequisites` の「A rollback container already exists」で fail-closed になります。安全側ではありますが、復旧には手作業が必要です。

したがって、この script を終了させ得る仕組みでは、SIGTERM の後に rollback を完了できるだけの猶予が必要です。Phase 5F-3b の systemd unit は `TimeoutStartSec=20min` と `TimeoutStopSec=2min` を組み合わせ、通常の終了 signal に `SIGTERM`、最終 signal に `SIGKILL` を使用します。詳細は次節の timeout / signal contract を参照してください。

現時点で CI は remote SSM command を polling するだけで command 自体を kill しないため、この script を中断する仕組みは存在しません。

## EC2 boot convergence（Phase 5F-3b）

`ec-portfolio-api-converge.service`は`multi-user.target`にenableされる`Type=oneshot` unitです。`network-online.target`を待ち、`docker.service`を必須dependencyとしてその後に実行し、`deploy-api-from-ssm.sh`が起動時点のdesired image SHAへ収束させます。unit自身はRDSやEC2をstartせず、Docker以外の外部serviceをactivateしません。

boot callerだけが次のreadiness budgetを設定します。

```text
CONVERGED_READINESS_ATTEMPTS=36
CONVERGED_READINESS_INTERVAL_SECONDS=5
```

CIから実行するwrapperにはこの環境変数を注入しません。したがってwrapper defaultの`3回 / 2秒`は変わらず、boot時だけ`36回 / 5秒`になります。同時deploymentを待たずに失敗させる既存のnon-blocking `flock`も維持します。

### timeout / signal contract

`TimeoutStartSec=20min`は、`deploy-api.sh`のconfigured bounded waitsである666秒と同じ値ではありません。また、deployment全体の数学的なworst-caseでもありません。Docker pull、AWS API、Docker daemon operationなどscript-level timeoutを持たない処理も含め、boot convergence全体へ適用する**outer operational bound**です。

`TimeoutStartSec`を超過した場合、次の順序で終了処理が進みます。

```text
TimeoutStartSec=20min expires
  -> systemd sends SIGTERM to the control group
  -> deploy-api.sh exits with status 143
  -> EXIT cleanup runs
  -> rollback runs
  -> cleanup ignores TERM/INT
  -> child Docker CLI processes inherit SIG_IGN
  -> TimeoutStopSec=2min expires
  -> systemd sends SIGKILL to the control group
```

cleanup中は2回目以降のTERM/INTでrollbackを途中終了させません。その代わり、cleanupが起動したDocker CLIもSIG_IGNを継承するため、hangしてもSIGTERMでは停止しません。`TimeoutStopSec=2min`の経過後に送られるSIGKILLがsystemd側の最終escalationです。SIGKILLはtrapできないため、この経路ではrollback完了を保証できません。

20分のstart timeoutと2分のstop graceを合わせた22分は、**configured systemd escalation bound**です。これはOSやkernelのあらゆる状態まで含めた絶対的な終了保証ではありません。

unitは`KillMode=control-group`、`KillSignal=SIGTERM`、`SendSIGKILL=yes`、`FinalKillSignal=SIGKILL`を明示し、signal exitの130/143を成功扱いしません。`Restart=no`であり、transient failureを含めて自動retryしません。`StartLimit*`によるretryも設定しません。`UMask=0077`、`PrivateTmp=true`、`NoNewPrivileges=true`は既存runtimeの`/run`、`/var/lock`、Docker socket、AWS API利用と互換です。

### installer contract

`install-api-convergence.sh`はroot実行とAmazon Linux 2023を検証し、同じdirectoryの5 executable scriptsを`root:root` `0755`、service 3つとtimer 1つを`root:root` `0644`で、tmpfiles.dの設定を`/etc/tmpfiles.d`へinstallします。1つでも足りなければ何もinstallしません。`ec-portfolio-origin-tls-refresh.service`はfileを置くだけで、enableと、そのscriptのinstallは`configure-acme.sh`が行います。その後、次の順序だけを実行します。

1. `systemctl daemon-reload`
2. `ec-portfolio-api-converge.service`の`systemctl enable`と`is-enabled --quiet`
3. `ec-portfolio-api-credentials.timer`の`systemctl enable`と`is-enabled --quiet`

各systemd操作は30秒でtimeoutし、さらに5秒後にkillします。installerは冪等で、2回実行しても同じfileとenable状態へ収束します。`enable --now`、`start`、`restart`、`reset-failed`は使用しないため、installer実行そのものがboot convergenceを開始することはありません。自動retryも行いません。

### origin 設定の収束（#187）

> **現在の状態**: 適用済みです。承認済み bundle を示す parameter、host role の読み取り権限、`origin-smoke-check.sh`を含む bundle の AWS への適用は、2026-12-25 11:34:29 に終わりました（[Demo Terraform README](../../terraform/demo/README.md#on-demand-origin-bundle-187)）。On-Demand host には同じ日の 17:15 に導入し、17:21 に再起動後の収束を確認しました。

Spot host は起動のたびに、launch template が固定した runtime bundle から origin 設定を作ります。On-Demand host は disk に残った設定を使うため、bundle を変えた後の failover では古い設定で応答することがあります。`ec-portfolio-api-converge.service`は、API の収束が成功した後に 2 つ目の`ExecStart`として`converge-origin-runtime.sh`を実行し、この差をなくします。

1. `/ec-portfolio/demo/runtime/origin-bundle`を読みます。値は`<bucket> <version id> <SHA-256>`の 1 行で、launch template と同じ Terraform resource から書きます。
2. 最後に適用した bundle と同じで、設定 file も適用した時のままなら終わります。parameter の読み取り 1 回だけです。
3. 違えば、その version の archive を取得し、展開する前に archive 全体の SHA-256 を、展開した後に`bundle.sha256`を検証します。
4. 今の設定を保存してから、bundle の`configure-origin.sh`を`ORIGIN_SMOKE_MODE=standalone`で実行します。

| 状況 | 動作 |
| --- | --- |
| parameter を読めない、値の形式が違う、取得できない、checksum が違う、On-Demand 用の`origin-smoke-check.sh`が bundle にない | 設定に触れず、以前の設定のまま続ける |
| `configure-origin.sh`の失敗、時間切れ、SIGTERM | 保存した設定に戻し、`nginx -t`の後に reload する |
| SIGKILL や電源断で途中で止まった | 次の起動で、Nginx より前に動く`ec-portfolio-origin-tls-refresh.service`の`ExecStartPre`（`converge-origin-runtime.sh recover`）が保存した設定に戻す |

- **収束できなくても unit は成功で終わります。** origin 設定が古いことだけを理由に failover を止めないためです。Nginx が実際に正常かは、これまでどおり`od-readiness`が確認します。SIGTERM で止められた時だけ`143`で終わります。
- `ExecStartPost`は使いません。systemd の状態が`start-post`になり、`od-readiness`が失敗と判定するためです。`ExecStart`が 2 つの間は`activating` / `start`のままで、`od-readiness`は`convergence-in-progress`として再確認します。
- 全体は 90 秒以内に終わります（作業 50 秒、SIGKILL までの猶予 10 秒、復元 最大 28 秒）。残りが 25 秒未満なら変更を始めません。
- 保存した設定は token map を含むため、root だけが読める`/var/lib/ec-portfolio/origin-runtime/`に置き、変更が終わり次第消します。結果は同じ場所の`last-result`（日時、`outcome`、`reason`）と`installed`に残ります。
- token の rotation はこの対象ではありません。token だけが変わっても収束せず、下記の rotation 手順をそのまま使います。rotation の途中（origin が 2 つの token を受理している間）に bundle を変えないでください。収束は SSM の token だけの map を作ります。
- host の最初の origin 設定は、これまでどおり operator が`configure-origin.sh`で行います。

#### On-Demand host への導入（operator）

`deploy-api-from-ssm.sh`、`deploy-api.sh`、`converge-origin-runtime.sh`、`refresh-api-credentials.sh`と、それぞれの unit を一度に導入します。CI からは配送しません。

前提:

- PR が`main`に merge 済みで、`SOURCE_SHA`が`origin/main`と一致すること。
- **`api_storage.tf`を適用し、収束 plan が`No changes`であること。** 同じ installer が入れる`deploy-api-from-ssm.sh`は、service の revision を読む権限を必要とし、その権限はこの適用で host role に付きます。それより前に導入すると、すべての収束が止まり failover もできません。
- PAY.JP の段階`on`、カートまたは領収書の切り替えより前であること。古い script はどれも知らず、failover の後に mock と Valkey で動きます。
- runtime が`maintenance`で、On-Demand host を承認のうえで起動していること。
- 起動した host の public IPv4 が有効で、SSM が`Online`であること（手順 1）。応答していない On-Demand host には Elastic IP がなく、subnet も public IPv4 を割り当てないため、そのままでは SSM に接続できません。切り替えのときは`od-standby`の`EnableOdPublic`が有効にします。

手順:

1. host の public IPv4 を有効にし、SSM が`Online`になるのを待ちます。Apply の identity にはこの権限がないため、管理者が実行します。

   ```bash
   eni="$(aws ec2 describe-instances --filters Name=tag:Name,Values=ec-portfolio-demo-ec2 \
     --query 'Reservations[].Instances[?InstanceLifecycle==null][].NetworkInterfaces[0].NetworkInterfaceId' --output text)"
   aws ec2 modify-network-interface-attribute --network-interface-id "$eni" --associate-public-ip-address
   ```

   起動した後に有効にしたときは、host を 1 回再起動します。2026-12-25 の導入では、有効にしてから 3 分待っても接続されず、再起動するとすぐに`Online`になりました。

2. file 一式を release directory に置きます。この時点では何も変わりません。

   ```bash
   git fetch origin main
   export SOURCE_SHA="$(git rev-parse origin/main)" RUNTIME_SET=boot
   infra/runtime/demo/deploy-origin-runtime.sh plan
   EC2_INSTANCE_ID="<Terraform output ec2_instance_id>" infra/runtime/demo/deploy-origin-runtime.sh deploy
   ```

3. 置き換える file を残し、installer を実行します（host 上、root、1 回の`AWS-RunShellScript`）。

   ```bash
   set -euo pipefail
   umask 077
   release=/opt/ec-portfolio/runtime/demo/boot/<SOURCE_SHA>
   replaced=/opt/ec-portfolio/runtime/demo/boot/replaced-by-<SOURCE_SHA>
   mkdir "$replaced"
   cp -p /opt/ec-portfolio/runtime/demo/{deploy-api-from-ssm.sh,deploy-api.sh,install-api-convergence.sh} \
     /etc/systemd/system/{ec-portfolio-api-converge.service,ec-portfolio-origin-tls-refresh.service} "$replaced/"
   "$release/install-api-convergence.sh"
   systemctl show ec-portfolio-api-converge.service -p ExecStart
   systemctl show ec-portfolio-origin-tls-refresh.service -p ExecStartPre
   systemctl is-enabled ec-portfolio-api-credentials.timer
   ```

   installer は unit を start しません。次の起動から有効になります。

4. host を停止し、もう一度起動して確認します（read-only）。

   ```bash
   systemctl show ec-portfolio-api-converge.service -p Result -p ExecMainStatus -p ExecMainStartTimestamp -p InactiveEnterTimestamp
   journalctl -b -u ec-portfolio-api-converge.service --no-pager | grep -F '[origin-converge]'
   cat /var/lib/ec-portfolio/origin-runtime/last-result
   journalctl -b -u ec-portfolio-api-credentials.service --no-pager | grep -F '[api-credentials]' | head -3
   stat -c '%U:%g %a %y' /run/ec-portfolio/api-credentials/credentials.json
   ```

   parameter がまだない間の期待値は`Result=success`と`outcome=kept-previous reason=parameter-unreadable`です。

5. host を停止し、**`stopped`になった後、`maintenance`を消す前に、public IPv4 を無効に戻します**（管理者）。`day-open`と`day-close`は無効であること（`odPublic=false`）を条件にしているため、有効のまま残すと、次の営業日の朝に runtime が起動しません。

   ```bash
   aws ec2 modify-network-interface-attribute --network-interface-id "$eni" --no-associate-public-ip-address
   aws ec2 describe-network-interface-attribute --network-interface-id "$eni" --attribute associatePublicIpAddress \
     --query AssociatePublicIpAddress   # false
   ```

6. `false`を確認してから、`maintenance`を消します。

戻す時は、`replaced-by-<SOURCE_SHA>/`の`install-api-convergence.sh`を実行します。置き換える前の file と unit に戻り、2 つ目の`ExecStart`もなくなります。`ec-portfolio-origin-tls-refresh.service`は同じ directory から`/etc/systemd/system/`へ`install -m 0644`で戻し、`systemctl daemon-reload`します。以前の installer は credential の unit を知らないので、`systemctl disable --now ec-portfolio-api-credentials.timer`を実行します。それまでに作られた API container は directory を mount しているため、`/etc/tmpfiles.d/ec-portfolio-api-credentials.conf`は、以前の`deploy-api.sh`で container が作り直されるまで残します。

実際の host での動作（systemd の状態と順序、追加される時間、payload の受け付け）は NOT VERIFIED です。offline で確認しているのは`converge-origin-runtime.test.sh`、`install-api-convergence.test.sh`、`deploy-origin-runtime.test.sh`の範囲です。

## CI駆動deployment（Phase 5F-2b）

> **この節は、使わなくなった`deploy-runtime.sh`の契約の記録です。** どの workflow も`deploy-runtime.sh`を実行せず、CI は desired image SHA を記録しません（`deploy-runtime.test.sh`が検証します）。今の release は下の「API の release」のとおりです。`deploy-runtime.sh`が送る 4 artifact は今の installer に足りず（#187 で 6 file、#230 で 10 file になりました）、実行しても installer が何も install せずに失敗します。`deploy-runtime.sh`、`publish-api-image.sh`の`ensure-image`以外の mode、対応する grant は、自動の release が 2 回成功した後に削除します（#235）。

`main`へのpush時、GitHub Actionsの`deploy-api` jobが`deploy-runtime.sh`を実行していました。checkout済みのwrapper、deploy script、convergence installer、systemd unitの4 artifactをbase64で送り、host側で4つすべてのSHA256を検証します。検証はtemporary directoryの作成より前に行い、1つでも不一致ならinstallerもwrapperも実行せず、hostへfileを作成・installしません。

4 artifactが一致した場合だけtemporary bundleを作成してinstallerを実行し、installer成功後にinstall済みwrapperを実行します。EC2がSSM managed instanceとして`Online`でなければ従来どおりzero `SendCommand`、zero auto-startで成功終了し、installationとdeploymentは次のOnline機会までdeferします。

### desired stateの意味

このjobはcommit駆動ではなくdesired state駆動です。

- `GITHUB_SHA`は**このjobを実行してよいかどうかの判定**に使用します。remote `main` HEADと一致しない stale なqueued jobを拒否するためのものです。あわせて、runtimeを導入したreleaseとしてhostに記録します（下記「release scope と runtime 導入の順序」）。
- hostが実際にdeployするimageは、**host側wrapperが読んだ時点の**`/ec-portfolio/demo/deploy/desired-image-sha`の値です。

したがって、後続の`main` pushが既にdesired stateを更新していた場合、先行するjobは自分のcommitではなく**より新しいdesired SHAへ収束します**。これは意図した動作です。desired stateを唯一の真実として扱うことで、実行順序が前後しても最終状態が一意に定まり、古いreleaseを後から上書きしてしまう事故を防ぎます。

### 同時実行の防止

hostでの同時deploymentは`flock`による非待機lock（`/var/lock/ec-portfolio-demo-deploy.lock`）で防ぎます。lockを取得できなかった場合は待機せずfail-closedで終了します。待機しない理由は、先行runの結果を観測できないまま順番待ちしても、後続runがどの状態の上で動くか保証できないためです。

CI側は`concurrency` groupでもjobの重複を抑止しますが、hostのlockはSSM Run Commandの再送や手動実行など、CI以外の経路も含めて保護します。

### API の release（#235）

main に Merge すると、テスト、image の保存、反映、画面の配信まで 1 つの run で進みます。人の操作は Merge だけです。2026-12-25 に、2 つの Environment から承認者を外しました（main だけを受け付ける設定は残しています）。Terraform の PR も apply も要りません。

| job | Environment | role | すること |
| --- | --- | --- | --- |
| `publish-api` | なし | `ec-portfolio-demo-github-api-publish`（main だけ） | 反映するものを決め、migration があれば互換テストを行い、image を ECR に保存 |
| `deploy-api` | `demo-backend` | `ec-portfolio-demo-github-backend-deploy` | Step Functions の `api-release` を開始し、結果を待つ |
| `deploy-frontends` | `demo-frontend` | （これまでと同じ） | API の反映が不要、または成功したときだけ配信 |

`ci-api-release-plan.py` は、サービス中の image（SSM の `desired-image-sha`）と今回の commit を比べます。

| 結果 | 条件 | 反映 |
| --- | --- | --- |
| `none` | image の入力（`apps/api`、`publish-api-image.sh`）に差がない | しない |
| `start` | 差がある。migration はない、またはすべて `automatic` | 自動で始まる |
| `stop` | 人の確認が必要な migration がある。または `automatic` でも、直前の release が失敗している（`NOT_NOW` は何も変えていないため数えない） | しない |
| `superseded` | main が先に進んだ。新しい commit の run が判断する | しない |

ECR は新しい順に 30 個の image だけを残します。反映しないまま Merge を続けると、サービス中の image が消え、翌朝のサーバーが起動できなくなります。そのため `publish-api` は、保存する前にサービス中の image より新しい image を数えます。

| 新しい image の数 | 動作 | 次にすること |
| --- | --- | --- |
| 20 未満 | 保存する | なし |
| 20〜24 | push の run は保存せずに失敗する | 失敗した job を再実行する。再実行と `Run workflow` では保存できる |
| 25 以上 | 再実行でも保存しない | 反映していない image を ECR から削除し、再実行する。サービス中の image は削除しない |

サービス中の image が ECR にない場合と、ECR を読めない場合も、保存せずに失敗します。失敗している間は、画面も配信しません。

`api-release` の結果は次のとおりです。image がサービス中のとき（上の 2 つ）だけ job が成功します。

| 結果 | 意味 | 次にすること |
| --- | --- | --- |
| `RELEASED` | 新しい image がサービス中 | なし |
| `ALREADY_LIVE` | もともとその image がサービス中。何も変えていない | なし |
| `NOT_NOW` | 何も変えていない。稼働時間外、On-Demand が稼働中、または maintenance | なし。次の稼働時間に自動でやり直す（下）。`Run workflow` で始めたものは、稼働時間にもう一度始める |
| `BASE_CHANGED` | 何も変えていない。テストした相手と違う image がサービス中 | run のすべての job を再実行 |
| `SETTINGS_PENDING` | 何も変えていない。Terraform で変えた設定がまだサービス中でなく、新しい image と一緒には反映しない | 先に `Run workflow` の `settings` を反映し、その後で job を再実行 |
| `NO_IMAGE` | 何も変えていない。新しい image か戻す image が ECR にない | image を確認 |
| `NO_BACKUP` | 何も変えていない。migration の前に必要な、新しい復元ポイントがない | RDS の自動バックアップを確認 |
| `ROLLED_BACK` | 新しい image が正常でなく、前の image に戻した。DB は戻していない | 原因を直して新しい commit を Merge |
| `ROLLBACK_FAILED` | 前の image も正常でない | `origin-guard` の切り替えを確認 |

1 回の release で変わるのは、image か設定のどちらか一方だけです。`rollback` も同じです。`settings` の結果が `ROLLED_BACK` だった場合は、Terraform の設定を元に戻すまで、新しい image は `SETTINGS_PENDING` になります。`api-release` が自動で前の revision に戻す動作は、この確認の対象外です。

入れ替えの間、API は約 1〜2 分止まる見込みです（推定。未計測）。runner が途中で止まっても、`api-release` は AWS で最後まで進みます。job を再実行すると `ALREADY_LIVE` になります。

#### 稼働時間外の Merge のやり直し

`NOT_NOW` で反映できなかった main は、`release-retry.yml` が平日の 08:23、10:23、13:23、17:23（日本時間。GitHub の都合で遅れることがある）にやり直します。`ci-release-retry.py` は次をすべて満たすときだけ、その run の失敗した job を再実行します。API の反映が成功すると、待っていた画面の配信も続きます。

- main の最新の commit の push の run が終わっていて、失敗したのは `Release Demo API` だけである
- その job が残した annotation の題名が `API release: NOT_NOW` である

`ROLLED_BACK` などの失敗は、人が原因を見るまでやり直しません。古い commit もやり直しません（最新の commit の run がその変更を含みます）。この workflow は AWS の権限を持たず、サーバーも起動しません。On-Demand が稼働している間は、やり直しも `NOT_NOW` になります。

#### Run workflow

Actions の `CI` の `Run workflow` で、main から始めます。経路は push と同じです。

| `release` | 使うとき | 入力 |
| --- | --- | --- |
| `migration` | `stop` になった migration を確認した後 | `migrations`: summary に表示された version をすべて（例: `V19,V21`）。1 つでも違えば失敗 |
| `settings` | Terraform で API の設定だけを変えた後。同じ image を新しい設定で反映 | なし |
| `rollback` | 前の image に戻すとき | `rollback_sha`: サービス中の image より前の commit。間に migration があれば互換テストを行う |

`migration` の前に、SQL を確認し、RDS の snapshot を作ります。

`settings` と `rollback` の後は、GitHub の deployment の記録が main の commit を指し、サービス中の image と違います。main の判断は SSM を使うため影響しませんが、PR の migration の判定は、その記録と比べます。

### Frontend 配信の判定

CI の `Release scope` は GitHub の読み取り権限で、`demo-frontend` の直近の成功記録と今回の main の入力を比較します。両アプリ、共通 npm workspace、配信スクリプト、CI workflow、判定スクリプトが対象です。判定の結果は次の 2 種類に分かれます。

- **配信する（`required=true`）**: 対象の入力に差分がある場合に加えて、直近 30 件に成功記録がない場合、成功記録より新しい記録が実行中（`in_progress`）の場合、成功記録のコミットがこの checkout にない、または今回の main の祖先でない場合も、保守的に配信します。
- **STOP（判定ジョブの失敗）**: GitHub API の読み取りの失敗、想定外の deployment 記録・状態、Git の差分計算の失敗では `Release scope` ジョブが失敗します。Frontend 配信は開始せず、run は失敗します。原因を確認してから run を再実行します。

- 文書だけの push で保留中の差分もなければ、配信をスキップします。以前の変更がまだ反映されていれば、次の文書 push でも配信します。
- API にも差分がある場合は、API の反映が成功した後に配信します。API が `stop` のときは配信も始めません。確認した後の `Run workflow`（`migration`）が、止めていた画面も配信します。`settings` と `rollback` は画面を配信しません。
- PR では `Backend` job の `ci-migration-files.sh` が、main にある migration ファイルの変更・改名・削除を失敗にします（新しいファイルの追加は通ります）。Flyway は適用済みの migration の checksum をコメントも含めて照合するため、コメントを 1 か所変えただけでも、適用済みの DB では API が起動しません。修正は新しい migration で行います。
- migration、Flyway の設定、またはこの判定自体を変える PR では、続けて `ci-migration-gate.sh` が下の「新しい migration の判定」の 2 つを確認します。結果は run の summary に表示されます。

今は承認待ちが生じません。承認者を戻して滞留したときは、Actions の CI run と Environment を照合します。以下は読み取り専用です。

```bash
gh run list --workflow ci.yml --branch main --limit 30
gh run view "$RUN_ID" --json headSha,status,conclusion,jobs
gh api "repos/{owner}/{repo}/actions/runs/$RUN_ID/pending_deployments" --jq '.[].environment.name'
```

対象 SHA、承認待ちの Environment、必須 CI の成功、release・配信で AWS 認証以降のステップが未実行であることを確認します。対象 run のキャンセルが承認された場合に限り、その run をキャンセルします。終了後にジョブの conclusion、承認待ち 0 件、後続 run の状態を確認します。後続 run の承認は個別に判断します。

#### 新しい migration の判定（PR）

`Backend` job の `Judge new migrations` が、最後に成功した `demo-backend` の deployment の commit（main ではなく、反映済みの版）と比べます。AWS の権限は使いません。main の `publish-api` は、サービス中の image を相手に同じ判定と互換テストをもう一度行い、その結果で反映を始めるか止めるかを決めます。

| 確認 | 内容 | 満たさない場合 |
| --- | --- | --- |
| `ci-migration-rule.py` | 人の確認なしに反映してよい migration か（下の例外 1 つを除き、追加だけ） | `stop` と行番号・理由を表示。Merge はできるが、自動では反映しない |
| `ci-migration-compat.py` | 反映済みの API が、新しい schema の上でも動くか | job が失敗し、Merge できない |

`automatic` になるのは、反映済みの API に影響せず、かつ**既存の行の内容によって失敗することがない**文です（例外は表の最後の 1 つ）。判定できない文はすべて `stop` です。

| `automatic` | `stop` の例 |
| --- | --- |
| `CREATE TABLE`（制約と index を含む）、同じファイルで作った table への `ADD` | `DROP`、`RENAME`、`MODIFY`、`CHANGE`、`TRUNCATE`、`INSERT`、`UPDATE`、`DELETE` |
| 既存 table への `ADD COLUMN`（NULL 可、または定数の default がある） | default のない `NOT NULL`、計算列、関数の default |
| 同じファイルで追加した列だけを見る `CHECK` | 既存の列を見る `CHECK`、関数を呼ぶ `CHECK` |
| 同じファイルで追加した NULL の列の `FOREIGN KEY` | 既存の列、default のある列、`CASCADE` の `FOREIGN KEY` |
| `UNIQUE` でない index | 既存 table への `UNIQUE`（列が新しくても、default が同じ値になり 2 行目で失敗する） |
| 既存 table の `ALTER TABLE t CONVERT TO CHARACTER SET utf8mb4`（この形だけ。例外） | ほかの文字コード、`COLLATE` の指定、ほかの句との組み合わせ、文字コードや照合順序を自分で指定した列（`ascii_bin` など）がある table |
| | `V<番号>__<名前>.sql` でないファイル、Flyway の設定・version・Flyway を扱うコードの変更 |

`CONVERT TO CHARACTER SET utf8mb4` は追加ではなく既存の列の変更ですが、`utf8mb4` はほかの文字コードの文字をすべて含むため、値は変わりません。行の内容によって失敗するのは、`UNIQUE` の列に、新しい照合順序でだけ同じとみなされる値（`o` と `ö` など）がある場合だけです。

V1〜V19 に当てると `automatic` は V2、V5、V8、V9、V14、V16、V17、V18、V19 の 9 件です。

`ci-migration-compat.py` は rollback 後の状態を再現します。migration は戻さないため、rollback した API は新しい schema の上で動きます。

1. 反映済みの commit の統合テストを、新しい migration を加えて実行します。migration 自体を対象とするテスト（件数を数えるものなど）は `@Tag("migration")` を付けて除きます。
2. 反映済みの API で会員、商品、注文、返金などを作り、新しい API を起動して migration を適用し、反映済みの API をもう一度起動して、前のデータの表示と新しい注文を確認します。
3. 適用の前後で `information_schema` と既存の行を比べます。`automatic` なのに既存の列・制約・index・行が変わっていれば、判定の誤りとして失敗します。文字コードだけが `utf8mb4` に変わり、大文字と小文字を区別しない比較のままの列は、変わったとみなしません。DB は Demo の RDS と同じく、既定の文字コードを `latin1` にして起動します。
4. migration が変えた table には 2 行以上あることを求めます。足りない場合は失敗し、`Shop.fill` にその table の行を足します。

列の削除や改名は、通常 2 で失敗します。先にその列を使わない版を反映し、次の release で削除します。

ローカルでは Docker と Java 21 で実行できます（2 分前後）。

```bash
infra/runtime/demo/ci-migration-rule.py <反映済みの commit> HEAD
MIGRATION=automatic infra/runtime/demo/ci-migration-compat.py <反映済みの commit> HEAD
```

#### 古い承認待ちの自動キャンセル（#119）

> 2026-12-25 に承認者を外したため、今は対象になる run がなく、この job は何もキャンセルしません。以下は、承認者を置いていたときの動作です。

承認待ちの job は、承認・却下・キャンセル・30 日の timeout まで concurrency のスロット（`demo-backend-release` / `demo-frontend-deploy`）を保持し、後続の run の保護された job はその後ろで `pending` になります。main が進んだ後の古い run は、承認しても各 job の最初のステップ（stale な run の拒否）で AWS 認証の前に失敗します。また、比較の基準（API はサービス中の image、Frontend は直近の成功記録）はキャンセルした run では進まないため、古い run の差分は新しい run の判定に含まれます。

そこで CI の `Supersede waiting releases` job（`infra/runtime/demo/ci-supersede-waiting-releases.sh`）が、main への push のたびに、その run の保護された job が並ぶ直前（`release-scope`、`frontend`、`publish-api` の完了後。失敗した場合も実行）に、次の条件をすべて満たす古い run だけをキャンセルします。

- この job を実行している run の commit が、現在の remote `main` の HEAD である（自身が stale な run は何もしない）
- 対象は未完了の main の run（push、または `Run workflow`）で、その commit はこの run の commit の祖先（同じ commit、祖先でない commit、checkout にない commit は対象外）
- Environment の承認待ち（`pending_deployments`）があり、そのすべてが既知の Environment（`demo-backend` は API の release、`demo-frontend` は Frontend 配信）の承認待ちである。それ以外の Environment があれば対象外
- run の job 一覧が完全で（`total_count` と件数が一致）空でなく、承認待ちの Environment ごとに、その保護された job がちょうど 1 つ、`waiting` でステップ未開始の状態で含まれている。保護された job が見つからない、重複している、別の状態である場合は対象外
- 保護された job（API の release・Frontend 配信）が実行中でなく、ステップを 1 つも開始していない。完了済みの job はキャンセルの影響を受けません

実行中の release・配信はキャンセルしません。条件を確認できない run は残します。読み取りに失敗した場合や応答の形が想定と違う場合は、それ以上キャンセルせずに job が失敗します。キャンセルした run と残した run は理由とともに job summary に表示されます。この job は Environment、AWS 認証、release のスロットを使わず、権限は `actions: write` と `contents: read` だけです。

判定の時点: この job は run の開始時ではなく、保護された job が並ぶ直前に 1 回だけ判定します。数分前に push された古い run は、新しい run の開始時にはまだテスト中のことが多く、後から承認待ちになるためです。この時点より前にスロットを取った古い run は承認待ちになっているので対象になります。この時点より後に並んだ古い run は新しい run の job の後ろに並ぶため、新しい run を止めません。その run は次の main push の判定で対象になるか、上の手順で確認し、承認を得てキャンセルします。

### 以前の release scope と runtime 導入の順序（Phase 6C-5c M1、記録）

次の 3 つは、使わなくなった`publish-api-image.sh release-scope`と`deploy-runtime.sh`の動作です。どの workflow も実行しません（#235）。

- `build-and-push-api` job は`publish-api-image.sh release-scope`で`api_changed`、`api_converge`、`runtime_pending`、`pending_release`を判定します。`apps/api`が変わらないpushでは、imageを公開しませんでした。
- `pending-migration-image-sha`が`none`でないとき、`release-scope`は release commit の Terraform pin（`ecs_api_image_sha`）、desired、last known good がすべてその SHA の場合だけ`pending_release=complete`とし、それ以外は何も公開・記録せずに job を止めます（進行中の手動 migration release の記録を上書きしません）。`complete`のときは`api_changed`に関係なく`clear-pending`が、同じ判定を読み直し、その image が ECR にあることを確認してから記録を`none`に戻し、読み返して確認します。image pin の PR は Terraform だけを変えるため、`api_changed`は`false`になります（#197）。本番では、#193 の release の後の 2026-12-25 に、この経路で記録が`none`に戻りました。
- CI は desired image SHA を記録せず、host へ runtime を導入しません（Phase 6C-5c D3）。以前は`deploy-api`が、runtime を`deploy-runtime.sh install-runtime`で導入してから desired を記録し、失敗時は`restore-desired`で戻していました。

hostへのruntime導入（`install-runtime`、runtimeのみのrelease、deploy commandのinstaller）は、すべて上記のlockの下で行い、次の順序を守ります。

1. lockを非待機で取得します。取得できなければ何も導入せずに失敗します。
2. `/opt/ec-portfolio/runtime/demo/.runtime-release`（`<GITHUB_RUN_NUMBER> <GITHUB_SHA>`）と比べ、記録より古いrun numberのcommandは拒否します。run numberが同じでSHAが異なる場合や、記録が読めない場合は、すべての導入を拒否します。
3. 自分のreleaseを記録してから導入し、導入後のcopyがartifactと一致することを確認します。deploy commandはwrapperの直前にlockを解放します（wrapperは同じlockを自分で取得します）。

run numberは`.github/workflows/ci.yml`の`main`上の実行だけで比較します。GitHubは`GITHUB_RUN_NUMBER`を「同じworkflowの新しいrunごとに増え、re-runでは変わらない」と定義しています。re-runは同じ`GITHUB_SHA`を使います。`deploy-runtime.sh`は`GITHUB_WORKFLOW_REF`がこのworkflowでない場合、AWSを呼ぶ前に失敗します。

recordが読めない、またはrun numberとSHAが食い違ってすべての導入が拒否された場合は、運用者がhost上のrecordとruntime 4 fileを確認します。そのうえで、承認を得てrecordを削除するか、正しい`<run number> <SHA>`に書き直してください。recordがなければ、次の導入が新しく作成します。

### CI polling budget と timeout 契約

3 つの数字を区別してください。混同すると「900秒あれば必ず deployment が終わる」という誤った結論になります。

#### 1. 明示的に configured された bounded waits: 666秒

`deploy-api.sh`がコード上で明示的に設定している待ち時間の合計です。readiness の 1 回あたりのコストは interval だけでなく probe の timeout も含みます。

| 項目 | 計算 | budget |
| --- | --- | --- |
| Valkey health | `30回 × 2秒` | 60秒 |
| candidate readiness | `36回 × (3秒 + 5秒)` | 288秒 |
| API stop grace（`docker stop --time`） | | 30秒 |
| final readiness | `36回 × (3秒 + 5秒)` | 288秒 |
| **configured waits 合計** | | **666秒** |

これは各 loop が同時に上限まで使い切った場合の保守的な合計であり、**成功した deployment の実測 wall-clock ではありません**。最初の deployment を除いて既存 container の停止待ちも必ず経路に入るため、stop grace も含めています。

#### 2. CI polling observation budget: 900秒

`deploy-runtime.sh`が SSM command の終了を観測し続ける時間です（`90回 × 10秒`）。

#### 3. operational headroom: 約234秒

`900 - 666 = 234秒`。これは **script-level の上限が存在しない** 次の作業のための運用上の余裕です。

- API image の `docker pull`
- Valkey image の `docker pull`
- ECR login
- SSM Parameter Store / STS / ECR の API 呼び出し
- SSM Run Command の pickup
- 一部の Docker daemon operation

これらには timeout が設定されていないため、**「900秒以内に必ず deployment が完了する」とは言えません**。234秒は通常これらにかかる時間から見積もった余裕であって、保証ではありません。

#### 契約の順序

```
configured waits 666秒 < polling 900秒
```

`deploy-runtime.test.sh`がこの順序と最低 180秒の headroom を検証します。値は `deploy-api.sh` と `deploy-runtime.sh` の定数から読み取ります。`deploy-api` job がなくなったため（CI build-only）、以前の OIDC credential（1200秒）と job timeout（1800秒）との順序は検証対象から外しました。

`deploy-api.sh`の readiness 設定や stop grace を変更する場合は、polling budget も合わせて見直してください。

## Smoke check

deployment後、secretなしで次を実行します。

```bash
sudo ./smoke-check.sh
```

次の条件をすべて検証し、違反時はnon-zeroで終了します。

- Docker daemonが利用可能
- Valkey/API containerがrunning
- Valkeyがhost portをpublishしていない
- API bindingが正確に`127.0.0.1:8080`
- `GET /actuator/health/readiness`がHTTP 200かつ`UP`

## Let's Encrypt DNS-01 certificate lifecycle

Demo origin hostnameは`origin-demo.yoonec.dev`に固定し、Let's Encrypt production endpointとRoute 53 DNS-01 challengeだけを使用します。HTTP-01、wildcard certificate、TCP `80` listenerは使用しません。CertbotはEC2 instance profileだけでRoute 53へアクセスし、AWS access key、profile、Boto2/legacy credential path、web identity、container credential endpoint、IMDS endpoint overrideは受け付けません。

Phase 4C-2AのTerraformがapplyされ、EC2 instance roleに承認済みRoute 53 ACME permissionが付与された後、連絡可能なACME emailと、Phase 6Bのorigin TLS backup bucket名を渡して実行します。bucket名はTerraform output `origin_tls_backup_bucket_name`から取得します。

```bash
export ACME_EMAIL="operator@example.com"
export ORIGIN_TLS_BUCKET="<origin_tls_backup_bucket_name>"
sudo --preserve-env=ACME_EMAIL,ORIGIN_TLS_BUCKET ./configure-acme.sh
```

`ORIGIN_TLS_BUCKET`は必須です。backupされないまま発行すると、certificateがこのhostのdiskにしか存在しない状態になり、host置換時にLet's Encryptへ再発行を要求することになります。

scriptはAmazon Linux 2023とroot実行をfail-closedで検証し、AL2023 package repositoryから`certbot`と`python3-certbot-dns-route53`をinstallします。package installは10分、certificate発行は15分、systemd操作は30秒を上限とします。発行requestはnon-interactiveで、SANが正確に`origin-demo.yoonec.dev`だけであることを確認します。

発行後に次のstandard Certbot live pathを検証します。private keyはEC2 localのroot所有かつroot-only permissionであり、repository、environment、argument、logには保存・出力しません。

```text
/etc/letsencrypt/live/origin-demo.yoonec.dev/fullchain.pem
/etc/letsencrypt/live/origin-demo.yoonec.dev/privkey.pem
```

`ec-portfolio-certbot-renew.timer`は毎日2回のbase scheduleに最大1時間のrandom delayを加えます。`Persistent=true`のため、平日夜間や週末にEC2が停止していても次回起動後にmissed runを処理できます。managed renewalとNginx reloadの順序を一元化するため、AL2023 packageの`certbot-renew.timer`が存在する場合は停止・無効化します。renewal自体は15分でboundedされ、失敗時に既存certificateを削除しません。certificate chainが実際に変更された場合だけ、次の順序でNginxへ反映します。

1. `nginx -t`
2. `systemctl reload nginx`

NginxまたはDemo origin設定がまだ存在しない場合、certificate renewalは完了させたうえでreloadを安全にskipします。Nginx設定検証に失敗した場合はreloadせずnon-zeroで終了するため、実行中のNginxは既存の読み込み済みcertificateを継続利用します。

### origin TLS state の永続化（Phase 6B）

`sync-origin-tls.sh` が Certbot durable state を専用 S3 bucket へ退避し、別 host で復元できるようにします。bucket 名は Terraform output `origin_tls_backup_bucket_name` から取得します。

```bash
ORIGIN_TLS_BUCKET=<bucket> sudo -E ./sync-origin-tls.sh backup
ORIGIN_TLS_BUCKET=<bucket> sudo -E ./sync-origin-tls.sh restore
ORIGIN_TLS_BUCKET=<bucket>      ./sync-origin-tls.sh verify
```

#### なぜ PEM だけでは足りないのか

replacement host が毎回 certificate を新規発行すると、Let's Encrypt の **同一 domain に対する重複 certificate 週 5 件**の制限に数日で到達し、origin TLS が停止します。したがって発行ではなく復元が前提になります。

| 対象 | 必要な理由 |
| --- | --- |
| `live/` | `archive/` を指す symlink 群。Nginx の `ssl_certificate` 参照先 |
| `archive/` | 実体の certificate と private key |
| `renewal/` | plugin 設定（`dns-route53`）を含む renewal 設定 |
| `accounts/` | ACME account key。これが無いと復元後の host は account 再登録が必要 |

#### tar を使う理由

`aws s3 sync` は symlink を追跡して実体を複製し、ownership と permission を失います。その結果 `live/` が symlink ではなく通常ファイルの集合になり、**その日は serving できても renewal ができない host** が出来上がります。`tar` は symlink・所有者・permission を保持するため archive 形式を採用しています。

archive は `/etc/letsencrypt` 配下を原則として選別せず格納します。certbot が必要とするファイルは version により異なり、選別すると取りこぼす可能性があるためです。上表の directory は archive 生成後の**検証項目**として使用します。

例外は `/etc/letsencrypt/cli.ini` ただ一つで、これは archive に含めません。Amazon Linux 2023 では certbot RPM が所有する package file（`preconfigured-renewal` と `max-log-backups` のみ）であり、deployment の durable state ではありません。置換 host は `dnf install certbot` で自分自身の cli.ini を得るため、旧 host のものを復元すると package が書いた設定を上書きしてしまいます。

除外は allowlist ではありません。archive 側の contract は変更しておらず、`letsencrypt/cli.ini` を含む archive は metadata 検証と staged tree 検証の両方で従来どおり拒否されます。つまり「archive に cli.ini がある」＝「誰かが入れた」であり、fail-closed のままです。

#### 安全性の契約

upload と unpack の前に archive を検証します。entry 名の検証と、entry の**種別・link target** の検証を分けている点が重要です。

名前に対する検証:

- 空でないこと、gzip tar として読めること
- **絶対 path と親 traversal を含まないこと**
- `letsencrypt/` 以外の entry を含まないこと
- entry 名が certbot が実際に使う文字種のみであること
- `live` / `archive` / `renewal` / `accounts` が存在すること

metadata に対する検証（**展開前**に実施）:

- entry 種別が regular file / directory / symlink のみであること。hardlink・character device・block device・FIFO・socket は拒否します
- symlink target が `../../archive/<host>/<file>` の形式のみであること
- setuid / setgid bit を含まないこと

**展開後の検証では不十分です。** 名前の一覧には entry の種別も link target も現れないため、`letsencrypt/` 配下の無害な名前を持つ character device や、`/etc` を指す symlink がそのまま通過します。restore は root で `tar` を実行するので、展開後に気付いた時点では device node は既に作成され、脱出用 symlink も既に存在します。さらに復元後の検証は既知の path だけを見るため、余分な entry を列挙しません。したがって metadata 検証は展開前に行います。

展開後には、`tar` の出力文字列の解析ではなく **filesystem に直接問い合わせる** sweep も実施し、regular file / directory / symlink 以外の entry と、staging 外へ解決される symlink・絶対 symlink を拒否します。

#### ownership と permission

展開は `--no-same-owner` で行い、**archive が指定する UID/GID は破棄します**。root で `--same-owner` 展開すると、archive 側が private key の所有者を指定できてしまうためです。`uid 1000` / `mode 0600` の entry は「group/world から読めない」という検査を通過しますが、結果として local user が origin private key の所有者になります。Amazon Linux 2023 上の certbot / Nginx state はすべて root 管理であり保持すべき ownership は存在しないため、破棄が最も単純で安全な契約です。

破棄したうえで、sweep により次を検証します（flag が将来変化した場合に fail-closed とするため）。

- すべての entry が restore 実行者（`restore` が root を強制）の所有であること
- group / world writable な entry が存在しないこと
- setuid / setgid が存在しないこと
- `privkey*.pem` と `private_key.json` が group / world から読めず実行もできないこと

#### Certbot hook の拒否

certbot は `renewal-hooks/` の script と、renewal 設定内の `pre_hook` / `post_hook` / `renew_hook` / `deploy_hook` を **root で実行**します。archive は state の backup であって code の運搬手段ではないため、restore 時点で両方を拒否します。拒否しない場合、archive を書き換えられた時点で次回 renewal 時の任意 root command 実行に直結します。

本 project は `renew-origin-cert.sh` が Nginx reload を自前で行うため Certbot hook を必要とせず、全面拒否に運用上の代償はありません。certbot が自動生成する**空の `renewal-hooks/` directory は許可**します。

なお `renew-origin-cert.sh` の `validate_renewal_configuration` も同じ directive 集合を renewal 実行直前に拒否します。restore 側の検査はそれを置き換えるものではなく、hostile state が install される前に止めるための層です。

復元後の tree も検証します。

- `live/` の 4 ファイルが **symlink であり、`archive/` を指し、実体に解決されること**
- certificate と private key が parse 可能で、**公開鍵が一致すること**
- private key が group / world から読めないこと
- renewal 設定が存在すること

`restore` は staging directory で展開・検証してから設置し、`/etc/letsencrypt` が既に存在する場合は**上書きせず失敗**します。稼働中 host の certbot state を誤って置き換えないためです。

#### bucket と IAM

- Block Public Access 全 4 項目 on、public ACL / policy 禁止
- SSE-S3（AES256）を明示、versioning 有効、noncurrent version は 90 日で失効
- bucket policy は **insecure transport の拒否のみ**。「instance role 以外を全 Deny」のような広範な Deny は Terraform や管理者の正当な access まで遮断し復旧が困難になるため使用しません。access の絞り込みは identity 側で行います
- instance role には固定 object 1 件に対する `s3:GetObject` と `s3:PutObject` のみ。`s3:ListBucket` は object path が固定で探索不要なため付与しません。`s3:DeleteObject` も付与しないため、host は archive を置き換えられても履歴を破壊できません

### On-Demand host の起動時 TLS refresh

On-Demand host（以下 OD）は disk 上の certbot state を boot 間で保持します。cold standby では普段 Spot host が certificate を更新して archive へ書き戻すため、停止していた OD の certificate は古いまま残ります。`od-readiness` は served certificate の残りが 14 日以上であることを要求するため（`infra/terraform/demo/scripts/ssm/ssm-contract.md`）、古い certificate のままでは failover が止まります。`restore` は既存 tree を上書きしないため、OD では使えません。そこで OD は boot ごとに `refresh-origin-tls.sh` で archive に追いつきます。

#### refresh の契約

- `refresh-origin-tls.sh` は install 済みの helper（`/usr/local/sbin/ec-portfolio-sync-origin-tls`）を library として source し、archive の取得と検証に `restore` と同じ関数（`verify_archive`、`unpack_archive`、`verify_staged_tree_safety`、`verify_restored_tree`）を使います。helper がこれらを提供しない場合は何も読まずに失敗します。`sync-origin-tls.sh` 自体は変更しません。
- 置き換えるのは、archive が検証を通り、local と archive の両方が `origin-demo.yoonec.dev` の lineage（`live/` と `renewal/` の名前、SAN が `DNS:origin-demo.yoonec.dev` だけ）であり、archive の notAfter が local より**厳密に後**の場合だけです。同じか古い場合は何も変えずに exit 0 です。
- staging は `/etc/.ec-portfolio-origin-tls-refresh.XXXXXX`（`/etc/letsencrypt` と同じ filesystem、root 0700）に作ります。別 filesystem なら失敗します。差し替えは 2 回の rename で、旧 tree は commit まで staging 内に残します。
- 差し替え後に tree を再検証し、`nginx -t` を通してから、Nginx が active な場合だけ `systemctl reload nginx` します。boot 時は Nginx がこの unit の後に起動するため reload はしません。
- 差し替え後の失敗（再検証、`nginx -t`、reload、rename、SIGTERM/timeout）では、旧 tree を戻して non-zero で終了します。rollback は exit status ではなく disk 上の状態から判断します。rollback 自体が失敗した場合は staging を削除せず、旧 tree の場所を log に出します。
- 取得・検証・lineage・期限の判定で失敗した場合は、既存 tree に一切触れず non-zero で終了します。certbot は実行せず、archive へは書きません（S3 への呼び出しは download 1 回だけです）。
- **local tree が無い場合は helper の `restore` に fallback** します。守る state が無く、Nginx が配信する certificate も無いためです。Spot boot と同じ read-only・検証付きの経路で、SIGKILL や電源断で 2 回の rename の間に止まった場合の回復経路にもなります。
- 前回の refresh が残した staging directory は警告だけ出し、削除しません。旧 tree の唯一の copy である可能性があるためです。

#### unit と起動順序

`ec-portfolio-origin-tls-refresh.service`（`Type=oneshot`、`TimeoutStartSec=5min`）は `multi-user.target` に enable され、次の順序で動きます。

```text
network-online.target
  -> ec-portfolio-origin-tls-refresh.service   (After=/Wants= network-online.target)
       ExecStartPre=-converge-origin-runtime.sh recover   (途中で止まった origin 設定の変更を戻す。#187)
       -> nginx.service                         (Before=, ordering only)
       -> ec-portfolio-api-converge.service     (Before=, ordering only)
       -> ec-portfolio-certbot-renew.service    (Before=, ordering only)
```

- `Requires=` / `RequiredBy=` などの依存は持ちません。refresh が失敗しても Nginx は既存 certificate で起動します。certificate が十分かどうかの判定は `od-readiness`（残り 14 日以上）が fail-closed で行います。
- `ec-portfolio-api-converge.service` より前: `od-readiness` は converge がこの boot で完了したことを最初に確認するため、その時点で refresh も終わっています。待ち時間は `NOT_READY convergence-start-queued` の再確認で吸収されます。上限は `TimeoutStartSec=5min`（download は 120 秒 + 5 秒で打ち切り）で、OD boot deadline 20 分の内側です。
- `ec-portfolio-certbot-renew.service` より前: timer は `Persistent=true` のため、停止期間をまたぐと boot 後（最大 1 時間の random delay 内）に catch-up renewal が走ります。refresh より先に走ると、古い lineage を更新して不要な発行と archive の上書きが起きるため、必ず refresh の後にします。

#### install 経路

- 新しく OD を構築する場合は `configure-acme.sh` が helper・env file・renewal unit と一緒に refresh script と unit を install し、enable します（`--now` なし。発行・検証直後に refresh する意味がないため）。
- **稼働中の OD に `configure-acme.sh` を再実行してはいけません。** `certbot certonly --keep-until-expiring` は期限 30 日以内なら古い lineage を更新し、最後の `back_up_origin_tls_state` は local state を無条件に archive へ上書きします。
- CI の `deploy-api` / `deploy-runtime.sh` / `install-api-convergence.sh` には依存しません。稼働中 OD への導入は下記の一回限りの operator 手順で行います。
- `refresh-origin-tls.sh` と unit は Spot runtime bundle に含めず、Terraform の input でもありません。Spot bundle が含む `sync-origin-tls.sh` は変更しないため、Spot bundle、Launch Template、Auto Scaling group に差分は生じません。

#### 稼働中 OD への導入手順（operator、一回限り）

前提:

- PR が `main` に merge 済みで、`SOURCE_SHA` が `origin/main` と一致すること。artifact は `deploy-origin-runtime.sh` と同様に `git show "$SOURCE_SHA:infra/runtime/demo/<file>"` から作り、working tree は使いません。
- legacy schedule が OD を起動している平日 10:00-17:00 JST に行います。renewal timer（02:00 UTC = 11:00 JST、random delay 最大 1 時間）と重ならないよう 13:00-16:30 JST を推奨します。
- identity は OD instance と `AWS-RunShellScript` に対する `ssm:SendCommand`、`ssm:GetCommandInvocation`、`ssm:DescribeInstanceInformation` を持つ既存の operator identity です（`deploy-origin-runtime.sh` と同じ要件）。IAM の変更はありません。OD の instance role は既に archive の `s3:GetObject` を持ちます。
- 各 step は `AWS-RunShellScript` 1 回で、出力に certificate・key の内容は含めません。`/etc/letsencrypt` の内容は読みません。

1. 事前確認（read-only）。結果を記録します。

   ```bash
   test -s /etc/ec-portfolio/origin-tls.env && echo env-ok
   systemctl is-active ec-portfolio-certbot-renew.service || true   # inactive であること
   systemctl is-enabled ec-portfolio-certbot-renew.timer
   sha256sum /usr/local/sbin/ec-portfolio-sync-origin-tls           # SOURCE_SHA の sync-origin-tls.sh と比較
   openssl s_client -connect 127.0.0.1:443 -servername origin-demo.yoonec.dev </dev/null 2>/dev/null |
     openssl x509 -noout -enddate
   ```

2. helper の sha256 が `SOURCE_SHA` の `sync-origin-tls.sh` と異なる場合だけ、先に helper を入れ替えます（1 回の `AWS-RunShellScript`）。手順は step 3 と同じ形で、対象は `sync-origin-tls.sh` → `/usr/local/sbin/ec-portfolio-sync-origin-tls` の 1 file、事前に `cp -p` で `/usr/local/sbin/ec-portfolio-sync-origin-tls.pre-refresh` を残します。これで OD の helper は Spot bundle と同じ reviewed version になります。`renew-origin-cert.sh` の write-back もこの helper の `backup` を使います。

3. 導入（1 回の `AWS-RunShellScript`）。payload は `refresh-origin-tls.sh` と `ec-portfolio-origin-tls-refresh.service` の base64 と SHA-256 です（約 21 KB）。host は何かを書く前に両方を検証します。

   ```bash
   set -euo pipefail
   umask 077
   script_b64='<base64 of refresh-origin-tls.sh at SOURCE_SHA>'
   unit_b64='<base64 of ec-portfolio-origin-tls-refresh.service at SOURCE_SHA>'
   [ "$(printf '%s' "$script_b64" | base64 -d | sha256sum | awk '{print $1}')" = '<script sha256>' ] || { echo 'script checksum mismatch; nothing installed' >&2; exit 1; }
   [ "$(printf '%s' "$unit_b64" | base64 -d | sha256sum | awk '{print $1}')" = '<unit sha256>' ] || { echo 'unit checksum mismatch; nothing installed' >&2; exit 1; }
   [ "$(sha256sum /usr/local/sbin/ec-portfolio-sync-origin-tls | awk '{print $1}')" = '<sync-origin-tls.sh sha256 at SOURCE_SHA>' ] || { echo 'helper is not the reviewed version; run step 2 first' >&2; exit 1; }
   test -s /etc/ec-portfolio/origin-tls.env
   if systemctl is-active --quiet ec-portfolio-certbot-renew.service; then echo 'renewal is running; retry later' >&2; exit 1; fi
   staged="$(mktemp -d)"; trap 'rm -rf -- "$staged"' EXIT
   printf '%s' "$script_b64" | base64 -d >"$staged/script"
   printf '%s' "$unit_b64" | base64 -d >"$staged/unit"
   install -o root -g root -m 0755 "$staged/script" /usr/local/sbin/ec-portfolio-refresh-origin-tls
   install -o root -g root -m 0644 "$staged/unit" /etc/systemd/system/ec-portfolio-origin-tls-refresh.service
   systemctl daemon-reload
   systemctl enable ec-portfolio-origin-tls-refresh.service
   sha256sum /usr/local/sbin/ec-portfolio-refresh-origin-tls /etc/systemd/system/ec-portfolio-origin-tls-refresh.service
   ```

   `enable` は `multi-user.target.wants/` に symlink を作るだけで、`start` はしません。稼働中の Nginx を reload しうるためです。

4. 導入直後の確認（read-only）。

   ```bash
   systemctl is-enabled ec-portfolio-origin-tls-refresh.service            # enabled
   systemctl show ec-portfolio-origin-tls-refresh.service -p FragmentPath -p Before -p After -p Wants -p Requires
   systemctl show nginx.service -p Requires -p Requisite -p BindsTo        # refresh unit を含まないこと
   ```

5. 次回 OD boot 後（翌平日 10:00 JST の legacy 起動）の確認（read-only）。

   ```bash
   systemctl show ec-portfolio-origin-tls-refresh.service -p Result -p ExecMainStatus -p ExecMainStartTimestamp
   journalctl -b -u ec-portfolio-origin-tls-refresh.service --no-pager      # [origin-tls] の行だけ
   openssl s_client -connect 127.0.0.1:443 -servername origin-demo.yoonec.dev </dev/null 2>/dev/null |
     openssl x509 -noout -enddate                                           # 残り 14 日以上
   ls -d /etc/.ec-portfolio-origin-tls-refresh.* 2>/dev/null || echo no-leftover
   ```

   期待値は `Result=success` と、`already the newest` または `Origin TLS state refreshed.` の log です。稼働中に `systemctl start ec-portfolio-origin-tls-refresh.service` で即時確認する場合は、Nginx reload を伴いうるため別途承認を得てください。

#### rollback

1. `systemctl disable ec-portfolio-origin-tls-refresh.service`
2. `rm -f /etc/systemd/system/ec-portfolio-origin-tls-refresh.service /usr/local/sbin/ec-portfolio-refresh-origin-tls && systemctl daemon-reload`
3. step 2 を実行した場合だけ、`install -o root -g root -m 0755 /usr/local/sbin/ec-portfolio-sync-origin-tls.pre-refresh /usr/local/sbin/ec-portfolio-sync-origin-tls` を実行し、`sha256sum` が事前確認の値と一致することを確認します。
4. certificate state の rollback は不要です。commit された refresh は同じ lineage のより新しい certificate を入れるだけです。`/etc/.ec-portfolio-origin-tls-refresh.*` が残っている場合は、`/etc/letsencrypt` が存在し `nginx -t` が通ることを確認してから削除します。`/etc/letsencrypt` が無い場合は、その directory 内の `previous` を `/etc/letsencrypt` へ戻します。どちらも中身は表示しません。

Live host 上の動作（systemd の順序、`Persistent=true` の catch-up 時刻、payload の上限、operator identity の権限）は NOT VERIFIED です。オフラインで確認しているのは `sync-origin-tls.test.sh`（section 10-11）と `origin-tls-writeback.test.sh`（section 12b）までです。

## ECS EC2 Spot host の AMI pin（Phase 6C）

> ECS cluster / Launch Template / Auto Scaling group は Phase 6C-3 で **Terraform に定義済み** です。
> 2026-09-28 に apply 済みで、2026-09-29 の convergence plan は `No changes` です。Auto Scaling group は desired capacity 0 のため、
> Spot host は 0 台です。現在稼働している origin host は従来どおり単一の On-Demand EC2 です。

Phase 6C の ECS EC2 host は、Amazon ECS-optimized Amazon Linux 2023 x86_64 AMI を **literal な AMI ID として pin** します。

- 候補 image の discovery には AWS 管理の `/aws/service/ecs/optimized-ami/amazon-linux-2023/recommended` を使いますが、
  **Terraform からは参照しません**。これは mutable pointer であり、AWS が新しい image を公開した日に plan が
  launch template version の更新と instance refresh を引き起こすためです。既存の `demo_ami_id` を pin している理由と同じです。
- pin した値は `infra/terraform/demo/locals.tf` の `ecs_ami_id` に置きます。更新は明示的な PR で行います。
- `ecs_ami_id` は既存の `demo_ami_id` とは **別 lifecycle** です。cutover が完了するまで On-Demand origin host は稼働を続けるため、
  一方の image 更新がもう一方を巻き込んではいけません。
- pin した image の root snapshot は **30 GiB gp3** です。Launch Template の root volume は
  **snapshot より小さく設定できません**。Phase 6C-3 の下限値はこの実測値に従います。

## Spot replacement bootstrap（Phase 6C）

> このスクリプトを起動する Launch Template / Auto Scaling group / launch lifecycle hook は Phase 6C-3 で定義済みです。
> 2026-09-28 に apply 済み（convergence 済み）です。Auto Scaling group は desired capacity 0 のため、Spot host はまだ起動しません。

`bootstrap-spot-host.sh` は置換 host を「serving-ready」まで持っていく順序契約です。順序そのものが契約であり、
`bootstrap-spot-host.test.sh` が marker 順序で検証します。

Phase 6C-4a から、bootstrap は **pre / post の 2 phase** に分かれています。

ECS-optimized AMI の packaging（`amazon-linux-ami-integrated/ecs.service`）では、`ecs.service` が
`After=cloud-final.service` で順序付けされています。この場合、user data（cloud-final）の中から ECS agent を起動しても、
user data が終わるまで agent は起動しません。そのため user data の中で登録や readiness を待つ構造は、必ず timeout で終わります。
pin した AMI で実際にこの順序付けがあるかは確認していませんが、**順序付けの有無に関係なく安全な構造**に変更しました。

**pre phase**（`bootstrap-spot-host.sh pre`。loader が user data の中で実行）

1. root / Amazon Linux 2023 / 必要 command の検証（`iptables`、`setpriv` を含む）
2. **ECS agent を disable + stop**（bootstrap が行う最初の mutating action。以降のどの段階で失敗しても cluster に登録されない）
3. serving-ready marker の reset
4. 信頼済み local bundle の解決と SHA256 検証
5. `/etc/letsencrypt` の不在確認
6. **S3 からの TLS restore**（certbot install より前）
7. restore 失敗は即座に終了。**certbot 再発行への fallback は存在しない**
8. `certbot` / `python3-certbot-dns-route53` を install（package が自身の `cli.ini` を作成）
9. package-owned `cli.ini` contract の検証（RPM ownership / integrity / directive allowlist）
10. renew helper / env / service / timer を install-only で配置
11. IMDS guard（script / unit）と post-bootstrap unit・環境ファイルを配置し、`daemon-reload`
12. **IMDS guard を enable + start し、効果を実測で確認**（root は token を取得でき、UID 10001 / 999 は拒否される）
13. `/etc/ecs/ecs.config` を atomic に作成（`ECS_CLUSTER`、`ECS_ENABLE_SPOT_INSTANCE_DRAINING=true`、`ECS_ENABLE_AWSLOGS_EXECUTIONROLE_OVERRIDE=true` の 3 行。毎回ファイル全体を置き換えるため、再実行しても重複しない）
14. **ECS agent を enable のみ**（start はしない。以降の boot では guard の後に起動する）
15. **`ec-portfolio-spot-post-bootstrap.service` を `systemctl start --no-block` で queue**（ここで lifecycle action の報告責任を post に引き渡す）

pre phase は agent の起動・登録・API readiness を**一切待ちません**。失敗した場合は loader が ABANDON を報告します。

**post phase**（`bootstrap-spot-host.sh post`。`ec-portfolio-spot-post-bootstrap.service` が cloud-final 終了後に実行）

1. bundle の SHA256 再検証
2. cluster 登録の bounded wait（登録先 cluster 名の厳密一致まで確認）
3. API `127.0.0.1:8080` readiness の bounded wait
4. `configure-origin.sh` を `ORIGIN_SMOKE_MODE=ecs` で実行し、ECS HTTPS smoke を確認
5. renewal timer の有効化
6. serving-ready marker を記録
7. **lifecycle hook に CONTINUE を報告**（ここが commit point。受理されて初めて InService になる）

post phase のどの gate で失敗しても、agent を止めて cluster から外し、ABANDON を報告します。
unit の `TimeoutStartSec` による SIGTERM も、`trap 'exit 143' TERM` によって同じ ABANDON 経路に入ります。

```
cloud-final.service（user data: loader → pre phase）
    │  pre が post を --no-block で queue して終了
    ▼
ec-portfolio-imds-guard.service ──Before= / RequiredBy=──▶ ecs.service
                                                             │
                                                             ▼ After=cloud-final.service ecs.service
                                        ec-portfolio-spot-post-bootstrap.service（Wants=ecs.service）
                                             registration → readiness → origin/smoke → CONTINUE
```

### 失敗時の cleanup と ASG replacement の境界

どの gate で失敗しても、host は workload scheduler から見て fail-closed でなければなりません。
registration / readiness / HTTPS smoke は ECS agent を起動した後に走るため、EXIT trap で cleanup します。

- commit 前に失敗した場合、serving-ready marker を削除する
- ECS agent に触れた後であれば `systemctl disable --now ecs` を best-effort で実行し cluster から外す
- renewal timer に触れた後であれば `systemctl disable --now ec-portfolio-certbot-renew.timer` を best-effort で実行する
- post-bootstrap を queue した可能性があれば `systemctl stop --no-block` で取り消す（pre phase）
- post phase では最後に **ABANDON を報告**する。pre phase の失敗は loader が報告するため、pre phase 自身は報告しない
- IMDS guard は取り消さない（失敗した host をより厳しくするだけで、次の boot でも agent を止め続ける）
- cleanup の失敗が元の failure exit code を上書きしない
- 成功後は agent も timer も維持する

#### partial side effect を cleanup 対象にする

`systemctl enable --now <unit>` は **enable と start の 2 操作**です。enable が成功して start が失敗した場合、
command は non-zero を返しますが unit は **enabled のまま**残り、次の boot で自動起動します。
成功後に flag を立てる実装ではこの経路が cleanup から漏れ、bootstrap に失敗した host が reboot 後に
cluster へ再登録されたり、証明書 renewal と S3 write-back を実行したりし得ます。

そのため `ecs_agent_may_be_active` / `renew_timer_may_be_enabled` は **command 実行前**に立て、
非 zero 終了なら成功可否に関わらず disable します。「may be」なのは、caller が exit code から
知り得るのがそこまでだからです。

これは **最初の `systemctl disable --now ecs`** にも同じく適用します。ECS-optimized AMI は agent を
**enabled の状態で出荷する**ため、host は起動時点で既に「次の boot で自動起動する」状態にあります。
`disable --now` もまた 2 操作であり、部分的に失敗すれば enabled のまま非 zero を返し得ます。
flag を `start_ecs_agent` まで立てない実装では、この最初の段階で失敗した bootstrap が
「agent が enabled のまま、cleanup は何もしない」状態で終了します。
`default` cluster に登録されるだけ、EIP は付かない、といった周辺条件には依存させません。

cleanup は失敗した最初の disable を **best-effort で再試行**します。test は
「1 回目が失敗した後に 2 回目が実際に実行された」ことを試行回数と成功回数の両方で検証し、
成功経路では再試行が起きないことを positive control で確認します。

test の fake `systemctl` も「単に失敗する」のではなく、**enable の side effect を残してから失敗する**挙動を再現し、
「次の boot で自動起動し得る enabled 状態を残さない」ことを unit state として検証します。
成功経路で cleanup が走らないことは別の positive control で確認します。

> **重要**: この cleanup が保証するのは「失敗した host に work が配置されないこと」だけです。
> **失敗した host を ASG が自動で replacement することは 6C-2 の責務ではありません。**
>
> その統合は Phase 6C-3 で入りました。Auto Scaling group の launch lifecycle hook
> （`autoscaling:EC2_INSTANCE_LAUNCHING`、`default_result = ABANDON`）が instance を `Pending:Wait` に留めます。
> Phase 6C-4a からは、報告者は常に 1 つです。pre phase の失敗は loader が ABANDON を報告し、
> pre phase の成功後は post-bootstrap unit が CONTINUE / ABANDON を報告します。
> 何も報告されないまま heartbeat が尽きた場合も default の ABANDON が適用されるため、
> 「報告できなかった host が InService になる」経路はありません。
> EC2 health check は OS の健全性しか見ないため、この経路の代わりにはなりません。
>
> heartbeat は 6C-4a で **1800 秒から 3600 秒**に変更しました。
> pre phase の最悪値（certbot install の 10 分を含めて約 12 分）と、post unit の
> `TimeoutStartSec=1800s` + `TimeoutStopSec=120s` を合計すると約 44 分になり、1800 秒には収まらないためです。
> `bootstrap-spot-host.test.sh` がこの不等式を unit file と `compute_spot.tf` から読み取って検証します。

### renewal timer の有効化順序

renewal timer の unit 設置と `daemon-reload` は前半で行いますが、**有効化は最後**です。
timer は `Persistent=true` のため bootstrap 途中で起動する理由がなく、
serving していない host が証明書更新を走らせる状態を避けます。
timer の有効化に失敗した場合は serving-ready を作成しません。

### AWS 呼び出しの identity と Region

bootstrap から起動する AWS child は **EC2 instance role のみ**を使います。static key と profile を消すだけでは
不十分で、credential chain には他の入口があり、呼び出し先と信頼する証明書も環境変数で差し替え可能です。
以下の 3 系統をすべて child から取り除きます。

| 系統 | 変数 | 取り除く理由 |
| --- | --- | --- |
| static credential / profile | `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_SESSION_TOKEN`, `AWS_SECURITY_TOKEN`, `AWS_PROFILE`, `AWS_DEFAULT_PROFILE`, `AWS_CREDENTIAL_FILE`, `AWS_SHARED_CREDENTIALS_FILE`, `AWS_CONFIG_FILE` | instance role 以外の identity で動作させない |
| credential provider | `AWS_WEB_IDENTITY_TOKEN_FILE`, `AWS_ROLE_ARN`, `AWS_CONTAINER_CREDENTIALS_FULL_URI`, `AWS_CONTAINER_CREDENTIALS_RELATIVE_URI`, `AWS_EC2_METADATA_DISABLED`, `AWS_EC2_METADATA_SERVICE_ENDPOINT`, `AWS_EC2_METADATA_SERVICE_ENDPOINT_MODE` | 別 provider への切り替え、IMDS の無効化・転送を防ぐ |
| endpoint / trust | `AWS_ENDPOINT_URL`, `AWS_ENDPOINT_URL_S3`, `AWS_ENDPOINT_URL_SSM`, `AWS_ENDPOINT_URL_ROUTE53`, `AWS_CA_BUNDLE`, `REQUESTS_CA_BUNDLE`, `SSL_CERT_FILE`, `SSL_CERT_DIR`, `BOTO_CONFIG` | 呼び出し先の差し替えと、その差し替え先を信頼させる trust store の持ち込みを防ぐ |

これは `renew-origin-cert.sh` が certbot に対して既に適用している policy と同じもので、この bootstrap が使う
S3 / SSM endpoint を追加したものです。TLS restore だけでなく、`cli.ini` contract 検証、`configure-origin.sh`、
ECS smoke の SSM 呼び出しにも同じ処理を適用します。`origin-smoke-check-ecs.sh` は単体実行もできるため、
同一 policy を defence in depth として自身でも適用します。

test はこれを **child process の環境を実際に観測して**検証します。stand-in が自分の process 内から各変数を報告し、
`<unset>` であることを assert します。さらに、identity 除去を通さない child（`dnf`）が同じ変数を
**値付きで観測する**ことを positive control とし、harness が実際に hostile な値を注入していることを保証します
（注入が止まれば `<unset>` の assertion が空虚になるため）。

helper 側の test seam（`ORIGIN_TLS_PARENT_DIRECTORY`、`CERTBOT_CONFIG_PREFIX`）も同様に取り除きます。
caller の環境変数で「どこに TLS state を復元するか」「どの certbot 設定を検証するか」を選べてはいけないためです。

Region は **`ap-northeast-1` を明示的に渡します**。AWS CLI が local config や inherited profile から
偶然 Region を得ることに依存しません。caller が Region を指定した場合は形式と一致を検証し、異なれば失敗します。

### artifact 配送の境界

このスクリプトは **artifact を download しません**。runtime bundle が同じ directory に既に存在することを前提とし、
`bundle.sha256` に対する検証を通過したものだけを使用します。mutable な URL や GitHub の latest から取得して root で実行する経路は
意図的に持ちません。

`bundle.sha256` の位置づけを明確にしておきます。これは **配送の完全性**（truncate、欠落、途中で終わったコピー）を検出するためのものであり、
**真正性の検証ではありません**。この directory に書き込める者は manifest 自体も書き換えられるため、
「同じ directory にある」という理由だけで manifest が信頼されるわけではありません。

したがって真正性は bundle をそこに置いた仕組みが担保します。それは Phase 6C-3 の Launch Template / user_data の責務であり、
本 Phase 6C-2 は **既に信頼された bundle を受け取る host 側の consumer** です。

Phase 6C-3 で決定した配送方法は次のとおりです。詳細は
[`infra/terraform/demo/README.md` の Phase 6C-3 セクション](../../terraform/demo/README.md) を参照してください。

- 11 ファイル（`bootstrap-spot-host.sh` + required 9 種 + `bundle.sha256`）を 1 つの `tar.gz` にまとめ、
  専用の private / versioned S3 bucket に固定 key で置く
- Launch Template の user_data は **exact な S3 VersionId** と **archive 全体の SHA256** を pin する
- loader はその SHA256 を検証してから extract し、`bootstrap-spot-host.sh` を実行する
- `bundle.sha256` は archive の中にあるため、外側の SHA256 が manifest ごと保護する。
  これが「manifest は同じ directory にあるから信頼されるのではない」という上の記述に対する解答であり、
  信頼の起点は archive の外、すなわち reviewed な Terraform の値にある

### container からの IMDS アクセス遮断（Phase 6C-4a）

Phase 6C-4 の API / Valkey task は host network mode で動作します。Launch Template の IMDSv2 hop limit 1 は、
bridge network の container（packet が 1 hop 余分に通る）は止めますが、host network の container は hop を通らないため効きません。
対策がなければ、侵害された API process は `169.254.169.254` への 1 回の HTTP request で Spot instance role の credential を取得できます。
そうなると、origin TLS archive の書き込み、ACME TXT record、origin verify token、lifecycle action まで使えてしまいます。

`imds-guard.sh` と `ec-portfolio-imds-guard.service` がこれを塞ぎます。

| 項目 | 契約 |
| --- | --- |
| 対象 | `169.254.169.254/32` 宛ての locally generated traffic のみ（filter table の `OUTPUT`） |
| 許可 | UID 0（ECS agent、ecs-init、SSM agent、cloud-init、bootstrap、certbot renewal はすべて root） |
| 拒否 | UID 0 以外すべて。API（UID 10001）と Valkey（UID 999）を含み、後から増えた UID も既定で拒否 |
| 構造 | `OUTPUT` の先頭に `-d 169.254.169.254/32 -j EC_PORTFOLIO_IMDS` を 1 つだけ置く。専用 chain は「root なら RETURN、それ以外は REJECT」の 2 rule のみ |
| 冪等性 | 2 回目の `apply` は読み取りだけで何も変更しない。drift（順序違い、余分な rule、jump の位置）は修復する |
| 修復順序 | REJECT を先に入れてから root RETURN を上に入れ、jump も先頭に入れてから重複を削除する。修復中に non-root が通る瞬間はない |
| 再起動 | unit が `WantedBy=multi-user.target` かつ `RequiredBy=ecs.service` / `Before=ecs.service` のため、毎 boot で ECS より先に再適用される |
| fail-closed | guard の失敗時は `RequiredBy=` により `ecs.service` が起動しない。初回 boot では pre phase が `verify` で実効性を確認し、失敗すれば ABANDON |
| 変更しないもの | chain policy、`INPUT` / `FORWARD`、他の宛先、security group、IAM |

iptables は host に install されている frontend をそのまま使います（Docker / ecs-init と同じもの）。
使う操作（`-N` / `-I` / `-D` / `-C` / `-S` と owner match）は legacy と nf_tables のどちらの backend でも同じ意味を持つため、
backend は仮定しません。rule が期待どおりかどうかは listing の文字列ではなく `-C` で frontend 自身に判定させます。

UID は推測ではなく image から確認しています。

- API: `apps/api/Dockerfile` の `USER 10001:10001`
- Valkey: `valkey/valkey:8.1.9-alpine`（linux/amd64 manifest `sha256:16625369…`）は `Config.User` が空で root として起動します。
  layer に `adduser -S -G valkey -u 999 valkey` があり、`docker-entrypoint.sh` は command が `valkey-server` で root 起動のときに
  `setpriv --reuid=valkey --regid=valkey --clear-groups` で UID 999 に落とします

**Residual risk**: この方式は socket owner の UID で判定するため、**UID 0 で動く host network container は IMDS を遮断できません**。
そのため container の UID は security contract の一部であり、Phase 6C-4 の task definition では次を守ります。

- API は UID 10001 で動かす（image の既定。task definition でも `user = "10001:10001"` を明示する）
- Valkey は UID 999 で動かす。entrypoint の privilege drop（command が `valkey-server` で始まることに依存）に頼るのではなく、
  **`user = "999:1000"` を明示できるかを 6C-4 で検証する**。entrypoint の non-root 経路は chown を行わず、
  書き込めない directory に warning を出すだけなので、`--save '' --appendonly no` の構成では動作する見込みだが、初回起動で確認する
- **root で動く application container は禁止**（`privileged` も使わない）

その他、既知の影響は次のとおりです。

- Session Manager の `ssm-user` shell から instance role を使う `aws` command は、`sudo` なしでは IMDS に届かない（意図どおり）
- EC2 Instance Connect の `ec2-instance-connect` user も IMDS に届かない。この Demo は SSH ingress を持たないため影響はない
- Launch Template は IPv6 metadata endpoint を有効化していないため、IPv6 経路は対象外

### Elastic IP は bootstrap の責務ではない

serving-ready になった host は、まだ production traffic を受けていません。EIP の付け替えは別の意図的な手順
（Phase 6C-5）であり、このスクリプトに `AssociateAddress` 相当の呼び出しは存在しません。test がその不在を検証します。

### CONTINUE 後の Elastic IP promotion（Phase 6C-5c-2）

> Phase 6C-5c P3-a2 以降、production の Launch Template は `EIP_ALLOCATION_ID` を渡しません。host は自分へ EIP を移さず、自動の writer は `origin-guard` だけです。`promote-origin-eip.sh` と unit は bundle に残りますが使われません。以下は仕組みの記録です。

Phase 6C-5c-2 以降、Launch Template が `EIP_ALLOCATION_ID` を渡した host は、自分自身へ origin EIP を移します。
ただし bootstrap の中では行いません。bootstrap の契約（`AssociateAddress` を呼ばない）は変わりません。

1. post phase が `CONTINUE` を報告し、Auto Scaling がそれを受け付けた後（commit point の後）にだけ、
   `/run/ec-portfolio-demo/spot-continue-accepted` marker を書きます。
2. `EIP_ALLOCATION_ID` がある場合だけ、`ec-portfolio-spot-eip-promotion.service` を `--no-block` で queue します。
   unit は `After=ec-portfolio-spot-post-bootstrap.service` で、`spot-serving-ready` と `spot-continue-accepted` の両 marker
   （`ConditionPathExists`）がなければ起動しません。`[Install]` はなく、reboot 後は動きません。
3. `EIP_ALLOCATION_ID` がない host には unit 自体を install せず、queue もしません（Phase 6C-5a/5b の operator 手動 mode）。
4. commit 後の hand-over の失敗（marker 書き込み、queue）は warning だけで、ABANDON・agent 停止・post unit の失敗にはなりません。

`promote-origin-eip.sh` の順序は契約です。どこかで止まれば、それ以降の呼び出しは行いません。

| 順 | 内容 | 失敗時 |
| --- | --- | --- |
| 1 | 入力（`EIP_ALLOCATION_ID`、`INSTANCE_ID`、`AUTOSCALING_GROUP_NAME`、Region）と 2 つの marker | AWS 呼び出し 0 |
| 2 | IMDSv2 の instance ID が `INSTANCE_ID` と一致 | AWS 呼び出し 0 |
| 3 | `origin-smoke-check-ecs.sh` を再実行 | EIP API 呼び出し 0、retry |
| 4 | `describe-auto-scaling-groups`: desired ≥ 1 かつ自 instance が `InService` | 移動しない（final）。夜の scale-down 後に取り返さないため |
| 5 | `describe-addresses`: 既に自分が holder なら何もしない | — |
| 6 | `associate-address --dry-run`。`DryRunOperation` のときだけ次へ | `UnauthorizedOperation` は final（実 call 0） |
| 7 | `associate-address --allow-reassociation`（`--instance-id` は自分） | retry |
| 8 | `describe-addresses` で holder == 自分を確認 | retry |

- 一時的な error は最大 3 回まで retry します。権限不足、group が不要とした host、`DryRunOperation` 以外の dry-run 結果は retry しません。
- 失敗しても host は `InService` の capacity として残り、EIP は現在の holder のままです。lifecycle action の完了、terminate、
  stop、disassociate、ECS agent の停止は一切行いません（test が静的・動的に検証します）。
- 結果は `/run/ec-portfolio-demo/spot-eip-promoted`（instance ID）または `spot-eip-promotion-failed`（理由 1 語）に残ります。
  AWS CLI の error 文（account や encoded authorization message を含む）は出力しません。
- AWS child は bootstrap と同じく instance role だけを identity とし、Region を明示し、endpoint・trust store・seam の変数を消してから実行します。
- `promote-origin-eip.test.sh` が順序、retry 上限、final 条件、引数、禁止 action、identity の分離、unit の静的契約を検証します。

### ECS host 向け origin smoke

`origin-smoke-check.sh` は standalone Docker host 用で、container 名と `docker port` の binding を検証します。
host networking ではどちらも存在しないため、ECS host では `origin-smoke-check-ecs.sh` を使用します。
こちらは listener contract を直接検証します。

- `127.0.0.1:8080` と `127.0.0.1:6379` が存在すること
- `0.0.0.0` / `[::]` の 8080 / 6379 が **存在しないこと**
- Nginx active、TCP 443 あり、TCP 80 なし
- header なし / 不正 header は 403、正しい header は 200 かつ `status` が `UP`

`configure-origin.sh` はどちらを使うかを `ORIGIN_SMOKE_MODE`（`standalone` | `ecs`）で選択します。
**任意の path は受け付けません**。root で実行される script に caller 由来の実行 path を渡す seam を作らないためです。
未設定時は `standalone` で、既存の On-Demand 動作と完全に同一です。

### 計測用メモリ probe（Phase 6C-5c S0）

`ecs-memory-probe.sh` は、Spot host を `t3a.medium` と `t3a.small` のどちらにするかを host 自身の `MemAvailable` で判断するための読み取り専用 probe です。
ECS の無料 metric は container 使用量と reservation の比で、host の `MemAvailable`、PSI、OOM は分からないためです。

- **本番には組み込みません。** 本番の task definition・ECS service・Spot ASG / launch template・IAM はこの変更で一切変わりません（Demo plan は `No changes`）。runtime bundle の 13 ファイルの明示リストにも含めません。
- 使う場所は、本番と分離した計測用 ECS cluster の計測 task です。本番と同じ API・Valkey container に、非必須 container としてこの probe を加えます。
  - 計測用 cluster、service、task definition、Spot ASG / launch template、instance role は Demo root の `ecs_measurement.tf`・`iam_ecs_measurement.tf` にあり、`main` では無効（`local.measurement_stack_enabled = false`）です（Demo README の「Phase 6C-5c measurement stack」）。
  - 計測用 launch template は `EIP_ALLOCATION_ID` を空にし、instance role は `ec2:AssociateAddress` を持ちません。そのため計測 host が origin Elastic IP を取ることはありません。
- 出力: 1 行 1 sample の `key=value` を stdout に出し、awslogs が log group に送ります。既定では、task 開始から 15 分は 5 秒間隔（cold start）、その後は 30 秒間隔です。
- 読むもの:
  - `/proc/meminfo`・`/proc/vmstat`・`/proc/pressure/memory`・`/proc/stat`・`/proc/uptime`（kernel 全体の値）
  - 自身の cgroup
  - task metadata endpoint v4（`/task`・`/task/stats`、`169.254.170.2`）。IMDS ではなく、IMDS guard は UID 65534 を `169.254.169.254` で拒否します。それ以外の metadata URI は無視します。
- しないこと:
  - privileged、host PID / IPC、host bind mount・volume、port、task role を前提にしません。
  - disk への書き込みや、環境変数・metadata 文書の出力もしません。
  - 出力値はすべて `[0-9.]` または `[A-Za-z0-9_.-]` に制限するため、metadata 内の ARN（account ID）、credential、session ID は log に出ません。
- PID 1 として SIGTERM を trap し、sleep は background で待つため、ECS の停止は即時です。
- 前提: container 内の `/proc/meminfo` が host の値を示すかどうかは、ECS-optimized AMI（kernel 6.1）では計測 run まで **UNKNOWN** です。
  - start 行の `meminfo_mount=` を確認します。lxcfs なら `fuse.lxcfs` と出ます。
  - hard limit のない container の `c_<name>_limit_kB` は Docker から見た host 総量です。これを `MemTotal_kB` と照合します。
- テスト: `ecs-memory-probe.test.sh` は fixture の `/proc`・cgroup・偽 `wget` を使い、`/bin/sh` と dash の下で検証します。
  - `--image` は、`ecs_application.tf` に固定された Valkey image（BusyBox）内で計測 task と同じ制約（UID 65534、read-only、capability なし、network なし）で実行します。PID 1 としての停止と、host `/proc/meminfo` との一致も確認します（CI で実行）。

### 計測用 load driver（Phase 6C-5c）

`ecs-measurement-load.sh` は、計測 task の中から API に一定の read 負荷をかけるための非必須 container です。計測 host には DNS 名も Elastic IP もなく、security group の HTTPS は CloudFront からだけなので、外から負荷をかける経路がありません。API は host network の `127.0.0.1:8080` に bind し、origin token は API ではなく Nginx が検査するため、driver は token を持たずに API を直接呼びます。

- **対象は固定**: `http://127.0.0.1:8080` だけです。環境変数で変えることはできず、proxy 変数も起動時に unset します。
- **GET だけ**: 公開 read-only の 4 path を順に使います。login・cart・admin・書き込みは呼びません。
  - `/api/public/categories`
  - `/api/public/products?page=1&size=12`
  - `/api/public/products?sort=priceAsc&page=1&size=12`
  - `/api/public/products?sort=nameAsc&page=1&size=12`
- **量の上限**: 各 request はそれが始まった秒に数え、1 秒に `LOAD_RATE_PER_SECOND`（1–5、既定 2）件を超えて始めません。同時 1 件、timeout 5 秒、retry なしです。
  - 計測 task の設定は 2 件/秒 × 1,200 秒 = 最大 2,400 件です。
  - DB には API の Hikari pool（既定 10）が 1 つ増えるだけで、driver 自身は DB に接続しません。
- **時間軸**（driver 起動から）:
  1. API readiness（`/actuator/health/readiness`、db・redis を含む）を最大 `LOAD_READY_TIMEOUT_SECONDS`（既定 900 秒）待ちます。来なければ `event=never-ready` で終了します。
  2. `LOAD_START_DELAY_SECONDS`（既定 1,800 秒）まで idle です。cold start と idle 安定期間を負荷なしで測るためです。
  3. readiness をもう一度確認します（失敗なら `event=not-ready-at-start` で終了）。
  4. `LOAD_DURATION_SECONDS`（既定 1,200 秒）負荷をかけて `event=done` で exit 0 します。非必須なので task は残ります。
- **停止条件**: 連続 5 回の失敗（4xx・5xx・接続失敗）、または 1 報告区間で 5xx と接続失敗が 5 % を超えたら負荷を止めます（`event=aborted-...`）。
- **出力**: 区間ごと（既定 60 秒）に 1 行、`loaddriver v=1 event=report ... req= s2xx= s4xx= s5xx= err=` を stdout に出します。値は数値と固定語だけで、response body・header・環境変数は出しません。disk にも書きません。
- PID 1 として SIGTERM を trap し、待機中の停止は即時です。
- テスト: `ecs-measurement-load.test.sh` は偽 `wget` で、`/bin/sh` と dash の下で対象・path・GET・毎秒上限・停止条件・readiness・SIGTERM・出力を検証します。
  - `--image` は固定 Valkey image（BusyBox）内で計測 task と同じ制約（UID 65534、read-only、capability なし）のまま、host network 上のローカル HTTP server に実際の BusyBox `wget` で request します。200 と 503 の判定、PID 1 としての停止も確認します（CI で実行）。

## HTTPS origin configuration

`configure-origin.sh`はAmazon Linux 2023専用です。rootで実行し、Nginxが無い時だけpackageをinstallし、既存設定を退避してから管理対象設定を検証・反映します。`nginx -t`、service activation、listener検証に加え、bundle内の`origin-smoke-check.sh`によるTLS/hostname/header/readiness検証がすべて成功した場合だけ設定をcommitします。途中で失敗した場合は以前の設定とservice状態をbest-effortで復元し、元の検証failure exit codeを維持します。SIGTERM、SIGINT、SIGHUPで止められた時も同じく復元し、143、130、129で終わります（この動作とpackageの判定は、2026-12-25 11:34:29にAWSへの適用が終わったbundleに含まれます。signalで止めた時の復元はローカルのテストだけで確認、#187）。SIGKILLでは復元できません。

AWS SSM APIは30秒、systemd操作は30秒、origin smokeは120秒、Nginx package installは10分を上限とし、外部依存やpackage managerを無期限に待機しません。AWS CLI自身にもconnect 10秒/read 20秒のtimeoutを設定します。

次の値だけをnon-secret inputとして渡します。

| 変数 | 内容 |
| --- | --- |
| `ORIGIN_SERVER_NAME` | CloudFrontが接続するorigin DNS hostname |
| `ORIGIN_CERT_FILE` | OS trust storeで検証可能なorigin certificate chainの絶対path |
| `ORIGIN_KEY_FILE` | 対応するunencrypted private keyの絶対path |

private keyはroot所有かつownerだけがread可能でなければなりません。certificate/keyが存在しない、読めない、形式が不正、またはpermissionが広すぎる場合はNginx設定を変更する前に失敗します。self-signed certificateは使用しません。Phase 4C-3の`configure-acme.sh`が作成するstandard Certbot live pathは、この入力contractと互換です。

```bash
export ORIGIN_SERVER_NAME="origin-demo.yoonec.dev"
export ORIGIN_CERT_FILE="/etc/letsencrypt/live/origin-demo.yoonec.dev/fullchain.pem"
export ORIGIN_KEY_FILE="/etc/letsencrypt/live/origin-demo.yoonec.dev/privkey.pem"

sudo --preserve-env=ORIGIN_SERVER_NAME,ORIGIN_CERT_FILE,ORIGIN_KEY_FILE \
  ./configure-origin.sh
```

AWS CLIのRegionがhostで設定されていない場合のみ、non-secretの`AWS_REGION`または`AWS_DEFAULT_REGION`もsudoで引き継ぎます。AWS credentialはEC2 instance roleから取得し、caller環境やcontainerには渡しません。

生成されるNginx contractは次のとおりです。

- `listen 443 ssl`のみを使用し、TCP `80` listenerを作成しない
- TLS 1.2/1.3を許可する
- `server_name`とcertificate/key pathを明示する
- `server_tokens off`を使用する
- `Host`、`X-Forwarded-For`、`X-Forwarded-Proto`をupstreamへ渡す
- `X-Origin-Verify`自体はSpring Bootへ転送しない
- upstreamは常に`http://127.0.0.1:8080`
- viewerごとの制限（#121）: CloudFrontが付けた`X-Forwarded-For`の最後のaddressをkeyに、全API pathで10 r/s（burst 40）と同時20、`/api/public/auth/login`と`/api/public/auth/signup`はさらに共有の10 r/min（burst 5）。超過は`429`（APIのerror形式、`TOO_MANY_REQUESTS`、`Retry-After: 10`）。headerのないrequest（hostのsmoke check）は数えない。Spot hostには2026-12-22に適用したruntime bundleで反映済み（launch template version 7から起動したhost）。On-Demand hostは起動時に同じbundleへ設定を合わせる（2026-12-25に導入、#187）。本番では2026-12-23 11:10に、Spot hostが応答する公開URLで設計どおりの`200`と`429`を確認した（同時20の上限はlocalのtestだけで確認）

### origin scriptsのhostへのverified install

`deploy-runtime.sh`が配送するのはAPI convergenceの4 artifactだけで、origin scriptsは含みません。稼働中hostへorigin scriptsを置くときは`deploy-origin-runtime.sh`を使い、scp/cpで既存fileを上書きしません。

- source: `SOURCE_SHA`のgit object（working treeではない）。実行時点の`origin/main`と一致しなければ失敗します。
- 対象: `configure-origin.sh`、`origin-smoke-check.sh`、`origin-token-rotation-check.sh`。`configure-origin.sh`は同じdirectoryのsmoke checkを、rotation checkは同じdirectoryの`configure-origin.sh`を使うため、この3つで自己完結します。
- `RUNTIME_SET=boot`を付けると、代わりに起動時に使う6 fileを`/opt/ec-portfolio/runtime/demo/boot/<SOURCE_SHA>/`へ置きます。使い方は「On-Demand host への導入（operator）」を参照してください。
- 転送: gzipで圧縮したinline base64。hostはfileを1つも作る前に、展開した全artifactのSHA-256を検証します。
- 設置: `/opt/ec-portfolio/runtime/demo/origin/<SOURCE_SHA>/`（root 0700、file root 0700）。同じ親directory内のstagingへ書き込み、再検証してから1回のrenameで公開するため、release directoryは完全な状態か存在しないかのどちらかです。
- 既存releaseは変更しません。同じreleaseが既にあれば検証だけ行い、差分・余分なfile・symlinkがあれば失敗します。
- 「current」pointerは持ちません。scriptは明示したrelease directoryから実行し、rollbackは以前のrelease directory（またはこの仕組み以前から存在するfile）を使うことです。本scriptは既存releaseを削除・変更しません。
- artifactにsecretは含まれません。tokenはhost上でinstance roleにより取得されます。

```bash
git fetch origin main
export SOURCE_SHA="$(git rev-parse origin/main)"
infra/runtime/demo/deploy-origin-runtime.sh plan    # file別SHA-256、設置先、payload sizeを表示（AWS呼び出しなし）
EC2_INSTANCE_ID="<Terraform output ec2_instance_id>" \
  infra/runtime/demo/deploy-origin-runtime.sh deploy   # hostがOnlineでなければ何も送らず失敗
```

`plan`が表示するSHA-256はsourceとartifactの値で、`deploy`はhost上でinstallしたfileの`sha256sum`を出力します。両者の一致でsource、artifact、hostの3点を照合します。`AWS_PROFILE`は`ssm:SendCommand`（対象instanceと`AWS-RunShellScript`）、`ssm:GetCommandInvocation`、`ssm:DescribeInstanceInformation`を持つidentityを明示して指定します。

## Origin verification secret

CloudFront origin requestには`X-Origin-Verify` headerを設定し、NginxはSSM SecureString `/ec-portfolio/demo/origin/verify-token`と完全一致するrequestだけをproxyします。headerがない、または一致しないrequestはHTTP 403です。この制御は、Security Groupでinbound `443`のsourceをAWS-managed CloudFront origin-facing prefix listに限定するnetwork境界と組み合わせるdefense-in-depthです。

tokenは32〜128文字のURL-safe文字（`A-Z`、`a-z`、`0-9`、`_`、`-`）を使用します。command argument、caller environment、repository、stdout/stderrには渡しません。hostのAWS CLIがEC2 instance roleで`--with-decryption`取得し、root-onlyの一時ファイルと次の分離されたruntime configだけに保存します。

```text
/etc/nginx/ec-portfolio-demo/origin-secret.conf  # token照合map、root:root 0600
/etc/nginx/ec-portfolio-demo/origin-server.conf  # server/proxy設定、tokenなし
```

Nginx master configurationもroot-onlyです。`nginx -T`はsecret mapの内容まで標準出力へ展開するため、実行結果をterminal共有、ticket、CI artifact、ログ収集へ載せてはいけません。syntax確認にはscript内の`nginx -t`だけを使用します。

### Origin verification tokenの無停止rotation

CloudFrontのheader変更はedgeへ段階的に伝播するため、伝播中は旧tokenを送るedgeと新tokenを送るedgeが混在します。originが1つのtokenしか受理しない場合、この間の一部requestが403になります。rotation中だけoriginに旧/新の2 tokenを受理させ、CloudFrontが`Deployed`になってから旧tokenを外します。

新tokenがhostへ届く経路は、既存のEC2 instance role権限で読める`/ec-portfolio/demo/origin/verify-token`だけです。そのためSSM parameterを先に新tokenへ更新し、旧tokenは`configure-origin.sh`が前回installした`origin-secret.conf`から引き継ぎます。追加のSSM parameterやIAM変更は不要です。

- `ORIGIN_VERIFY_RETAIN_INSTALLED_TOKEN=true`: SSM token（新）に加え、installed mapのSSM以外のtoken（旧）も受理するmapを生成します。installed mapは本scriptが書く形式だけを受け付け、それ以外の行や3つ目のtokenがあれば失敗します。mapのtokenは最大2つです。
- 未設定または`false`: 従来どおりSSM tokenだけのmapです（出力はrotation導入前とbyte単位で同一）。

`origin-token-rotation-check.sh`は各段階をhost上のrequest（`--resolve <origin>:443:127.0.0.1`、origin-smoke-checkと同じ方式）で検証します。tokenはroot-onlyのcurl config fileで渡し、出力はHTTP statusとSHA-256先頭12文字のfingerprintだけです。

| mode | 検証内容 |
| --- | --- |
| `capture` | 2 token受理中に、SSM以外のtoken（旧）を`/run/ec-portfolio-demo-origin-rotation/`（tmpfs、root 0700/0600）へ退避 |
| `both` | header無し・不正tokenは403、SSM token（新）と旧tokenは200 |
| `new-only` | header無し・不正tokenは403、SSM token（新）は200、旧tokenは403、installed mapはSSM tokenのみ |
| `forget` | 退避した旧tokenを削除 |

順序（各stepの成功がgate）。他secretのrotation手順と混同しないよう、origin tokenのstepは`OR`で始まる名前で呼びます。

| step | 作業 |
| --- | --- |
| `OR1` | Terraform: `/ec-portfolio/demo/origin/verify-token`だけを新tokenへ更新（CloudFrontは旧tokenのまま） |
| `OR2` | `ORIGIN_VERIFY_RETAIN_INSTALLED_TOKEN=true`で`configure-origin.sh`（旧+新を受理） |
| `OR3` | `origin-token-rotation-check.sh capture`、続けて`both` |
| `OR4` | Terraform: CloudFront `X-Origin-Verify`を新tokenへ更新 |
| `OR5` | CloudFront distributionの`Status`が`Deployed`になるまで待機 |
| `OR6` | CloudFront経由のAPI readinessが200であることを確認 |
| `OR7` | 通常の`configure-origin.sh`（新tokenのみ） |
| `OR8` | `origin-token-rotation-check.sh new-only`、成功後に`forget` |

`OR2`と`OR3`のcommand:

```bash
export ORIGIN_VERIFY_RETAIN_INSTALLED_TOKEN=true
sudo --preserve-env=ORIGIN_SERVER_NAME,ORIGIN_CERT_FILE,ORIGIN_KEY_FILE,ORIGIN_VERIFY_RETAIN_INSTALLED_TOKEN \
  ./configure-origin.sh
unset ORIGIN_VERIFY_RETAIN_INSTALLED_TOKEN
sudo --preserve-env=ORIGIN_SERVER_NAME ./origin-token-rotation-check.sh capture
sudo --preserve-env=ORIGIN_SERVER_NAME ./origin-token-rotation-check.sh both
```

`OR1`の完了後、`OR7`より前に通常modeの`configure-origin.sh`を実行すると、originは新tokenだけを受理し、旧tokenを送るCloudFront edgeからのrequestが403になります。hostを再起動すると退避した旧tokenは消えますが、Nginxのmap（2 token）は維持されます。

## Phase 4C execution order and Terraform prerequisites

実環境では次の順序を変更しません。

1. Phase 4C-2A Terraform apply
2. EC2 instance roleのACME用Route 53 permission利用可能化
3. `configure-acme.sh`によるcertificate発行
4. `configure-origin.sh`によるHTTPS origin設定
5. `origin-smoke-check.sh`によるend-to-end検証
6. CloudFront Phase 4C-2B

Phase 4C-2Aには、少なくとも次のAWS resource/policyが事前に必要です。

- SSM SecureString `/ec-portfolio/demo/origin/verify-token`
- EC2 instance roleから上記parameterのexact ARNだけに許可する`ssm:GetParameter`
- `origin-demo.yoonec.dev`のDNS-01 challengeを更新・確認するために承認されたRoute 53 permission

そのため、承認済みPhase 4C-2A Terraform変更がapplyされる前に`configure-acme.sh`、`configure-origin.sh`、`origin-smoke-check.sh`を実際のAWS hostで実行することはできません。このruntime PRはTerraformを追加・変更せず、必要なruntime/IAM境界の文書化だけを行います。

## Origin smoke check

origin設定後、実際のcertificate hostname verificationとorigin contractを確認します。

```bash
export ORIGIN_SERVER_NAME="origin-demo.yoonec.dev"
sudo --preserve-env=ORIGIN_SERVER_NAME ./origin-smoke-check.sh
```

scriptは`curl --resolve`でhostnameを`127.0.0.1`へ向けますが、OS trust storeによるcertificate chain/SAN検証を迂回しません。正しいtokenはcommand argumentではなくroot-onlyの一時curl configで渡し、終了時に削除します。

検証項目:

- Nginx serviceがactiveでTCP `443` listenerが存在する
- TCP `80` listenerが存在しない
- certificate chainと`ORIGIN_SERVER_NAME`が検証できる
- headerなし/不正headerはHTTP 403
- 正しいheaderのreadinessはHTTP 200かつ`UP`
- API containerのhost bindingは正確に`127.0.0.1:8080`
- Valkey containerにhost publishがない

## Security and approval gate

- public `8080` / `6379`は禁止
- public `80`は禁止し、CloudFront originはHTTPS `443`のみ
- ACME challengeはRoute 53 DNS-01だけを使用し、HTTP-01は禁止
- privileged、host network、Docker socket mountは禁止
- `latest` tagは禁止
- AWS static credential、Route 53 token file、secret file、certificate/private key、`.env`、AWS account IDのcommitは禁止
- Terraform、`user_data`、Security Group、Docker imageは変更しない
- AWS credential/SSO、AWS CLI mutation、Terraform plan/apply/state、EC2接続、DNS変更、証明書発行、ECR pushはこのPhase 4C-3では実行しない

Phase 4Bの実環境deployment contractは維持します。Nginx設定、certificate発行、CloudFront custom header、Security Group連携を実際のAWS環境へ適用する作業は、承認済みPhase 4C順序とArchitecture/PO gateに従ってのみ実施します。
