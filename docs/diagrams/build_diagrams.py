#!/usr/bin/env python3
"""Build the README diagrams (SVG) for every README language.

usage: python3 docs/diagrams/build_diagrams.py

One layout per diagram, one label table per language. The output is
deterministic and uses only the standard library. The AWS icons in icons/ are
unmodified copies from the official AWS Architecture Icons package (see
icons/SOURCE.md); they are inlined so the SVG renders on GitHub without
loading anything else.

Line styles, the same in every diagram:
  solid dark      normal request path
  dashed orange   failover path (On-Demand standby)
  dotted grey     control by the runtime automation
"""
from __future__ import annotations

import re
from html import escape
from pathlib import Path

HERE = Path(__file__).resolve().parent
ICONS = HERE / "icons"
LANGS = ("ja", "ko", "en")

FONTS = {
    "ja": "'Hiragino Sans','Hiragino Kaku Gothic ProN','Yu Gothic','Meiryo','Noto Sans JP',sans-serif",
    "ko": "'Apple SD Gothic Neo','Malgun Gothic','Noto Sans KR',sans-serif",
    "en": "'Segoe UI','Helvetica Neue',Helvetica,Arial,sans-serif",
}

INK = "#232F3E"
MUTED = "#545B64"
NORMAL = INK
FAILOVER = "#A34300"
CONTROL = "#586574"

# Group colours follow the AWS architecture diagram conventions.
GROUP = {
    "edge": ("#7D8998", "#FAFAFB", "6 4"),
    "region": ("#00A4A6", "none", "8 5"),
    "vpc": ("#8C4FFF", "none", None),
    "public": ("#7AA116", "#F3F7EA", None),
    "private": ("#00A4A6", "#E8F6F7", None),
    "spot": ("#ED7100", "#FFF6EC", "7 4"),
    "standby": ("#879196", "#F5F6F7", "7 4"),
    "control": ("#E7157B", "#FDF1F7", None),
    "shared": ("#7D8998", "#F7F8F8", None),
    "legend": ("#D5DBDB", "#FFFFFF", None),
}


def icon(name: str, x: float, y: float, size: float) -> str:
    """Inline an official icon at (x, y) scaled to size, ids removed."""
    text = (ICONS / f"{name}.svg").read_text(encoding="utf-8")
    text = re.sub(r"<\?xml[^>]*\?>\s*", "", text)
    text = re.sub(r"<title>.*?</title>\s*", "", text, flags=re.S)
    text = re.sub(r'\s+id="[^"]*"', "", text)
    text = re.sub(r'\s+xmlns:xlink="[^"]*"', "", text)
    text = re.sub(r'<svg\s+width="[^"]*"\s+height="[^"]*"',
                  f'<svg x="{x:g}" y="{y:g}" width="{size:g}" height="{size:g}"', text, count=1)
    return text.strip()


class Canvas:
    def __init__(self, width: int, height: int, lang: str, title: str):
        self.width, self.height, self.lang = width, height, lang
        self.parts: list[str] = []
        self.title = title

    def add(self, svg: str) -> None:
        self.parts.append(svg)

    def text(self, x, y, value, size=13, weight="normal", fill=INK, anchor="start"):
        self.add(f'<text x="{x:g}" y="{y:g}" font-size="{size}" font-weight="{weight}" '
                 f'fill="{fill}" text-anchor="{anchor}">{escape(value)}</text>')

    def lines(self, x, y, values, size=12, fill=MUTED, anchor="middle", step=None, weight="normal"):
        step = step or size + 4
        for i, value in enumerate(values):
            self.text(x, y + i * step, value, size=size, fill=fill, anchor=anchor, weight=weight)

    def box(self, kind, x, y, w, h, radius=8, width=1.6):
        stroke, fill, dash = GROUP[kind]
        dash_attr = f' stroke-dasharray="{dash}"' if dash else ""
        self.add(f'<rect x="{x:g}" y="{y:g}" width="{w:g}" height="{h:g}" rx="{radius}" '
                 f'fill="{fill}" stroke="{stroke}" stroke-width="{width}"{dash_attr}/>')

    def group(self, kind, x, y, w, h, title, group_icon=None, size=14):
        self.box(kind, x, y, w, h)
        tx = x + 12
        if group_icon:
            self.add(icon(group_icon, x, y, 26))
            tx = x + 34
        self.text(tx, y + 18, title, size=size, weight="bold", fill=INK)

    def chip(self, x, y, w, label, standby=False):
        fill, stroke, colour = ("#FFFFFF", "#879196", MUTED) if standby else ("#FFFFFF", "#ED7100", INK)
        self.add(f'<rect x="{x:g}" y="{y:g}" width="{w:g}" height="30" rx="6" fill="{fill}" stroke="{stroke}" stroke-width="1.2"/>')
        self.text(x + w / 2, y + 20, label, size=12, fill=colour, anchor="middle")

    def path(self, points, style="normal", label=None, label_at=None, label_anchor="middle"):
        colour, dash, width, marker = {
            "normal": (NORMAL, None, 2, "arrow-normal"),
            "failover": (FAILOVER, "8 5", 2.2, "arrow-failover"),
            "control": (CONTROL, "2 4", 1.8, "arrow-control"),
        }[style]
        d = "M " + " L ".join(f"{px:g} {py:g}" for px, py in points)
        dash_attr = f' stroke-dasharray="{dash}"' if dash else ""
        self.add(f'<path d="{d}" fill="none" stroke="{colour}" stroke-width="{width}"{dash_attr} '
                 f'stroke-linejoin="round" marker-end="url(#{marker})"/>')
        if label:
            lx, ly = label_at
            self.text(lx, ly, label, size=12, fill=colour if style != "normal" else MUTED, anchor=label_anchor)

    def node(self, name, cx, cy, size, labels, label_gap=8, bold_first=True):
        self.add(icon(name, cx - size / 2, cy - size / 2, size))
        y = cy + size / 2 + label_gap + 12
        for i, value in enumerate(labels):
            self.text(cx, y + i * 16, value, size=13 if i == 0 and bold_first else 12,
                      weight="bold" if i == 0 and bold_first else "normal",
                      fill=INK if i == 0 else MUTED, anchor="middle")

    def render(self) -> str:
        markers = "".join(
            f'<marker id="{mid}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" '
            f'orient="auto-start-reverse"><path d="M 0 0 L 10 5 L 0 10 z" fill="{colour}"/></marker>'
            for mid, colour in (("arrow-normal", NORMAL), ("arrow-failover", FAILOVER), ("arrow-control", CONTROL)))
        head = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.width}" height="{self.height}" '
                f'viewBox="0 0 {self.width} {self.height}" xml:lang="{self.lang}" role="img" aria-label="{escape(self.title)}" '
                f'font-family="{escape(FONTS[self.lang])}">')
        body = [head, f"<title>{escape(self.title)}</title>", f"<defs>{markers}</defs>",
                f'<rect x="0.5" y="0.5" width="{self.width - 1}" height="{self.height - 1}" rx="12" '
                f'fill="#FFFFFF" stroke="#D5DBDB"/>']
        return "\n".join(body + self.parts + ["</svg>", ""])


def legend(c: Canvas, x, y, w, t, rows=("normal", "failover", "control", "standby")):
    c.box("legend", x, y, w, 30 + 24 * len(rows))
    c.text(x + 14, y + 20, t["legend"], size=13, weight="bold")
    for i, kind in enumerate(rows):
        ly = y + 44 + i * 24
        if kind == "standby":
            c.add(f'<rect x="{x + 14}" y="{ly - 10}" width="44" height="16" rx="3" fill="{GROUP["standby"][1]}" '
                  f'stroke="{GROUP["standby"][0]}" stroke-dasharray="5 3"/>')
        else:
            c.path([(x + 14, ly - 2), (x + 56, ly - 2)], kind)
        c.text(x + 68, ly + 2, t[f"legend_{kind}"], size=12, fill=MUTED)


# --- labels -------------------------------------------------------------------------------------

TEXT = {
    "ja": {
        "arch_title": "システム構成（Demo 環境）",
        "arch_sub": "東京リージョン・API は平日 08:00〜22:00 JST に提供",
        "users": ["利用者・管理者", "（日本・韓国）"],
        "edge": "エッジ（グローバル）",
        "r53": ["Route 53", "独自ドメイン（alias）"],
        "cf_store": ["CloudFront", "demo.yoonec.dev"],
        "cf_api": ["CloudFront", "api.yoonec.dev"],
        "cf_admin": ["CloudFront", "admin.yoonec.dev"],
        "edge_note": "TLS（ACM）・日本と韓国のみ許可",
        "region": "東京リージョン（ap-northeast-1）",
        "s3_store": ["S3", "Store の静的ファイル"],
        "s3_admin": ["S3", "Admin の静的ファイル"],
        "oac": "OAC",
        "api_path": "HTTPS + 検証ヘッダー",
        "vpc": "VPC",
        "public": "パブリックサブネット",
        "private": ["プライベート", "サブネット"],
        "eip": ["Elastic IP", "origin 用"],
        "normal": "通常時",
        "failover": "障害時",
        "spot_title": "ECS on EC2 Spot",
        "spot_sub": "稼働系・Auto Scaling 0〜2 台",
        "od_title": "On-Demand EC2",
        "od_sub": "待機系・通常は停止",
        "nginx": "Nginx（TLS・ヘッダー検証）",
        "api_ecs": "API（Spring Boot・ECS task）",
        "valkey_ecs": "Valkey（sidecar）",
        "api_docker": "API（Spring Boot・Docker）",
        "valkey_docker": "Valkey（Docker）",
        "rds": ["RDS", "MariaDB 10.11", "Single-AZ", "夜間・週末は停止"],
        "control": "運用の自動化",
        "control_items": [("eventbridge", "EventBridge"), ("step-functions", "Step\nFunctions"), ("dynamodb", "DynamoDB"), ("sns", "SNS")],
        "control_to": "起動・停止・EIP 付け替え",
        "shared": "共通サービス",
        "shared_items": [("ecr", "ECR"), ("parameter-store", "Parameter\nStore"), ("s3", "S3\n(TLS 状態)"), ("cloudwatch", "CloudWatch")],
        "legend": "凡例",
        "legend_normal": "通常のリクエスト経路",
        "legend_failover": "障害時の経路（On-Demand へ切り替え）",
        "legend_control": "運用自動化による制御",
        "legend_standby": "通常は停止している待機系",
        "ops_title": "平日の自動運用と障害時の切り替え",
        "ops_sub": "EventBridge Scheduler・EventBridge・Step Functions・DynamoDB（時刻は JST）",
        "ops_a": "① 平日のスケジュール",
        "ops_b": "② 障害時の自動切り替え（failover / failback）",
        "row_rds": "RDS",
        "row_spot": "Spot ホスト",
        "row_guard": "origin-guard",
        "row_backstop": "夜間の停止保険",
        "band": "API の提供時間 08:00〜22:00",
        "bar_rds": "07:15 起動 → 22:30 停止",
        "bar_spot": "07:15 起動 → 22:00 停止",
        "guard_note": "30 分ごとに origin を照合",
        "backstop_note": "22:15〜06:15 に毎時、Spot 0 台と On-Demand 停止",
        "events": [("07:15", "day-open"), ("08:00", "ready-check"), ("22:00", "day-close"), ("22:30", "RDS 停止")],
        "states": [("Spot で稼働", "spot-active"), ("On-Demand を起動・確認", "failover-prep"),
                   ("On-Demand で稼働", "od-active"), ("Spot へ戻す", "failback")],
        "transitions": ["中断警告・障害を検知", "確認後に EIP を付け替え", "1 時間後・健全な Spot が 1 台"],
        "return": "Spot の確認後に EIP を戻す",
        "example": "実例（2026-12-08）: 10:01 Spot 中断警告 → 10:05 On-Demand へ切り替え → 11:30〜11:34 Spot へ復帰。手動の操作なし",
        "notes": [("step-functions", "5 つの workflow: day-open・ready-check・origin-guard・od-standby・day-close"),
                  ("dynamodb", "DynamoDB の lease と fencing で、runtime を変更できる workflow は常に 1 つ"),
                  ("sns", "事前条件の不一致で処理を停止。実行中のエラーは SNS で通知")],
        "ci_title": "CI/CD とリリース",
        "ci_sub": "API イメージの公開、フロントエンドの配信、稼働 API の更新にはそれぞれ条件がある",
        "ci_trigger": ["Pull Request", "main への push"],
        "ci_box": "CI（GitHub Actions）",
        "ci_items": ["Backend: unit / integration test", "Frontend: lint / build", "本番用イメージの内容検査",
                     "runtime・Terraform 検査、条件付き mutation"],
        "pub": ["API 入力の変更時に公開", "migration・rollback 検査"],
        "pub_gate": "承認: demo-backend",
        "ecr": ["ECR", "Git SHA の immutable tag"],
        "fe": ["Frontend の配信", "前回の配信から変更あり"],
        "fe_gate": "承認: demo-frontend",
        "fe_dest": ["S3 + CloudFront", "Store / Admin"],
        "release": "API のリリース",
        "rel_steps": [("Terraform PR", "image SHA を固定"), ("plan", "差分をレビュー"), ("apply", "承認済み Plan を適用")],
        "ecs": ["ECS", "task definition 更新"],
        "main_only": "main のみ",
        "ci_notes": ["Frontend の配信には API ジョブの成功も必要。", "CI の AWS 認証には GitHub OIDC を使用。"],
        "gate": "承認ゲート",
        "legend_auto": "自動で実行",
        "legend_gate": "GitHub Environment の承認",
    },
    "ko": {
        "arch_title": "시스템 구성 (Demo 환경)",
        "arch_sub": "도쿄 리전 · API는 평일 08:00~22:00 JST에 제공",
        "users": ["사용자 · 관리자", "(일본 · 한국)"],
        "edge": "엣지 (글로벌)",
        "r53": ["Route 53", "사용자 지정 도메인 (alias)"],
        "cf_store": ["CloudFront", "demo.yoonec.dev"],
        "cf_api": ["CloudFront", "api.yoonec.dev"],
        "cf_admin": ["CloudFront", "admin.yoonec.dev"],
        "edge_note": "TLS (ACM) · 일본과 한국만 허용",
        "region": "도쿄 리전 (ap-northeast-1)",
        "s3_store": ["S3", "Store 정적 파일"],
        "s3_admin": ["S3", "Admin 정적 파일"],
        "oac": "OAC",
        "api_path": "HTTPS + 검증 헤더",
        "vpc": "VPC",
        "public": "퍼블릭 서브넷",
        "private": ["프라이빗", "서브넷"],
        "eip": ["Elastic IP", "origin용"],
        "normal": "평상시",
        "failover": "장애 시",
        "spot_title": "ECS on EC2 Spot",
        "spot_sub": "운영계 · Auto Scaling 0~2대",
        "od_title": "On-Demand EC2",
        "od_sub": "대기계 · 평소에는 정지",
        "nginx": "Nginx (TLS · 헤더 검증)",
        "api_ecs": "API (Spring Boot · ECS task)",
        "valkey_ecs": "Valkey (sidecar)",
        "api_docker": "API (Spring Boot · Docker)",
        "valkey_docker": "Valkey (Docker)",
        "rds": ["RDS", "MariaDB 10.11", "Single-AZ", "야간 · 주말 정지"],
        "control": "운영 자동화",
        "control_items": [("eventbridge", "EventBridge"), ("step-functions", "Step\nFunctions"), ("dynamodb", "DynamoDB"), ("sns", "SNS")],
        "control_to": "기동 · 정지 · EIP 전환",
        "shared": "공통 서비스",
        "shared_items": [("ecr", "ECR"), ("parameter-store", "Parameter\nStore"), ("s3", "S3\n(TLS 상태)"), ("cloudwatch", "CloudWatch")],
        "legend": "범례",
        "legend_normal": "평상시 요청 경로",
        "legend_failover": "장애 시 경로 (On-Demand로 전환)",
        "legend_control": "운영 자동화에 의한 제어",
        "legend_standby": "평소에는 정지된 대기계",
        "ops_title": "평일 자동 운영과 장애 시 전환",
        "ops_sub": "EventBridge Scheduler · EventBridge · Step Functions · DynamoDB (시각은 JST)",
        "ops_a": "① 평일 스케줄",
        "ops_b": "② 장애 시 자동 전환 (failover / failback)",
        "row_rds": "RDS",
        "row_spot": "Spot 호스트",
        "row_guard": "origin-guard",
        "row_backstop": "야간 정지 안전장치",
        "band": "API 제공 시간 08:00~22:00",
        "bar_rds": "07:15 기동 → 22:30 정지",
        "bar_spot": "07:15 기동 → 22:00 정지",
        "guard_note": "30분마다 origin 점검",
        "backstop_note": "22:15~06:15 매시, Spot 0대 · On-Demand 정지",
        "events": [("07:15", "day-open"), ("08:00", "ready-check"), ("22:00", "day-close"), ("22:30", "RDS 정지")],
        "states": [("Spot으로 운영", "spot-active"), ("On-Demand 기동 · 확인", "failover-prep"),
                   ("On-Demand로 운영", "od-active"), ("Spot으로 복귀", "failback")],
        "transitions": ["중단 경고 · 장애 감지", "확인 후 EIP 전환", "1시간 후 · 정상 Spot 1대"],
        "return": "Spot 확인 후 EIP 복귀",
        "example": "실제 사례 (2026-12-08): 10:01 Spot 중단 경고 → 10:05 On-Demand로 전환 → 11:30~11:34 Spot으로 복귀. 수동 조작 없음",
        "notes": [("step-functions", "workflow 5개: day-open · ready-check · origin-guard · od-standby · day-close"),
                  ("dynamodb", "DynamoDB의 lease와 fencing으로 runtime을 변경하는 workflow는 항상 1개"),
                  ("sns", "사전 조건이 맞지 않으면 중단하고, 실행 중 실패는 SNS로 알림")],
        "ci_title": "CI/CD와 릴리스",
        "ci_sub": "API 이미지 게시, 프론트엔드 배포, 실행 중인 API 갱신에는 각각 다른 조건이 적용됩니다.",
        "ci_trigger": ["Pull Request", "main push"],
        "ci_box": "CI (GitHub Actions)",
        "ci_items": ["Backend: unit / integration test", "Frontend: lint / build", "배포용 이미지 내용 검사",
                     "runtime · Terraform 검사, 조건부 mutation"],
        "pub": ["API 입력 변경 시 게시", "migration · rollback 검사"],
        "pub_gate": "승인: demo-backend",
        "ecr": ["ECR", "Git SHA immutable tag"],
        "fe": ["프론트엔드 배포", "직전 배포 이후 변경 시"],
        "fe_gate": "승인: demo-frontend",
        "fe_dest": ["S3 + CloudFront", "Store / Admin"],
        "release": "API 릴리스",
        "rel_steps": [("Terraform PR", "image SHA 고정"), ("plan", "차이 검토"), ("apply", "승인된 Plan 적용")],
        "ecs": ["ECS", "task definition 갱신"],
        "main_only": "main만",
        "ci_notes": ["프론트엔드 배포에는 API 작업의 성공도 필요합니다.", "CI는 GitHub OIDC로 AWS에 인증합니다."],
        "gate": "승인 게이트",
        "legend_auto": "자동 실행",
        "legend_gate": "GitHub Environment 승인",
    },
    "en": {
        "arch_title": "System architecture (Demo environment)",
        "arch_sub": "Tokyo Region · the API serves weekdays 08:00–22:00 JST",
        "users": ["Customers", "and admins", "(Japan, Korea)"],
        "edge": "Edge (global)",
        "r53": ["Route 53", "custom domains (alias)"],
        "cf_store": ["CloudFront", "demo.yoonec.dev"],
        "cf_api": ["CloudFront", "api.yoonec.dev"],
        "cf_admin": ["CloudFront", "admin.yoonec.dev"],
        "edge_note": "TLS (ACM) · Japan and Korea only",
        "region": "Tokyo Region (ap-northeast-1)",
        "s3_store": ["S3", "Store static files"],
        "s3_admin": ["S3", "Admin static files"],
        "oac": "OAC",
        "api_path": "HTTPS + origin header",
        "vpc": "VPC",
        "public": "Public subnet",
        "private": ["Private", "subnet"],
        "eip": ["Elastic IP", "origin address"],
        "normal": "normal",
        "failover": "failover",
        "spot_title": "ECS on EC2 Spot",
        "spot_sub": "active · Auto Scaling 0–2",
        "od_title": "On-Demand EC2",
        "od_sub": "standby · normally stopped",
        "nginx": "Nginx (TLS, header check)",
        "api_ecs": "API (Spring Boot, ECS task)",
        "valkey_ecs": "Valkey (sidecar)",
        "api_docker": "API (Spring Boot, Docker)",
        "valkey_docker": "Valkey (Docker)",
        "rds": ["RDS", "MariaDB 10.11", "Single-AZ", "stopped at night", "and on weekends"],
        "control": "Runtime automation",
        "control_items": [("eventbridge", "EventBridge"), ("step-functions", "Step\nFunctions"), ("dynamodb", "DynamoDB"), ("sns", "SNS")],
        "control_to": "start · stop · move EIP",
        "shared": "Shared services",
        "shared_items": [("ecr", "ECR"), ("parameter-store", "Parameter\nStore"), ("s3", "S3\n(TLS state)"), ("cloudwatch", "CloudWatch")],
        "legend": "Legend",
        "legend_normal": "normal request path",
        "legend_failover": "failover path (to On-Demand)",
        "legend_control": "control by the runtime automation",
        "legend_standby": "standby, normally stopped",
        "ops_title": "Weekday automation and failover",
        "ops_sub": "EventBridge Scheduler · EventBridge · Step Functions · DynamoDB (times in JST)",
        "ops_a": "1. Weekday schedule",
        "ops_b": "2. Automatic failover and failback",
        "row_rds": "RDS",
        "row_spot": "Spot host",
        "row_guard": "origin-guard",
        "row_backstop": "night backstop",
        "band": "API hours 08:00–22:00",
        "bar_rds": "07:15 start → 22:30 stop",
        "bar_spot": "07:15 start → 22:00 stop",
        "guard_note": "checks the origin every 30 min",
        "backstop_note": "hourly 22:15–06:15: Spot to 0, On-Demand stopped",
        "events": [("07:15", "day-open"), ("08:00", "ready-check"), ("22:00", "day-close"), ("22:30", "RDS stop")],
        "states": [("Serving on Spot", "spot-active"), ("Start and verify On-Demand", "failover-prep"),
                   ("Serving on On-Demand", "od-active"), ("Return to Spot", "failback")],
        "transitions": ["interruption or failure", "move the EIP once verified", "after 1 h, one healthy Spot"],
        "return": "move the EIP back once Spot is verified",
        "example": "Real case (2026-12-08): 10:01 Spot interruption warning → 10:05 switched to On-Demand → 11:30–11:34 back on Spot, no manual step",
        "notes": [("step-functions", "Five workflows: day-open, ready-check, origin-guard, od-standby, day-close"),
                  ("dynamodb", "A DynamoDB lease with fencing lets only one workflow change the runtime at a time"),
                  ("sns", "Preconditions guard runtime changes. Workflow failures raise an SNS alert.")],
        "ci_title": "CI/CD and release",
        "ci_sub": "Publishing an image, deploying a frontend and releasing the running API have separate conditions.",
        "ci_trigger": ["Pull request", "push to main"],
        "ci_box": "CI (GitHub Actions)",
        "ci_items": ["Backend: unit / integration tests", "Frontend: lint / build", "Production image contents",
                     "Runtime / Terraform checks, scoped mutations"],
        "pub": ["Publish if API inputs changed", "Migration and rollback checks"],
        "pub_gate": "approval: demo-backend",
        "ecr": ["ECR", "immutable Git SHA tag"],
        "fe": ["Deploy changed frontends", "Since last successful deployment"],
        "fe_gate": "approval: demo-frontend",
        "fe_dest": ["S3 + CloudFront", "Store / Admin"],
        "release": "API release",
        "rel_steps": [("Terraform PR", "pins the image SHA"), ("plan", "reviewed diff"), ("apply", "Approved saved plan")],
        "ecs": ["ECS", "new task definition"],
        "main_only": "main only",
        "ci_notes": ["Frontend deployment also requires a successful API job.", "CI uses GitHub OIDC for short-lived AWS credentials."],
        "gate": "approval gate",
        "legend_auto": "runs automatically",
        "legend_gate": "GitHub Environment approval",
    },
}


# --- diagrams -----------------------------------------------------------------------------------

def architecture(lang: str) -> str:
    t = TEXT[lang]
    c = Canvas(1080, 790, lang, t["arch_title"])
    c.text(32, 44, t["arch_title"], size=21, weight="bold")
    c.text(32, 68, t["arch_sub"], size=13, fill=MUTED)

    # Users and the edge.
    c.node("users", 68, 334, 52, t["users"])
    c.group("edge", 146, 104, 246, 476, t["edge"])
    c.add(icon("route53", 162, 136, 30))
    c.text(200, 148, t["r53"][0], size=13, weight="bold")
    c.text(200, 164, t["r53"][1], size=11, fill=MUTED)
    for key, cy in (("cf_store", 214), ("cf_api", 334), ("cf_admin", 454)):
        c.node("cloudfront", 210, cy, 48, t[key])
    c.text(162, 566, t["edge_note"], size=11, fill=MUTED)
    c.path([(98, 334), (124, 334), (124, 214), (184, 214)])
    c.path([(98, 334), (184, 334)])
    c.path([(98, 334), (124, 334), (124, 454), (184, 454)])

    # Region.
    c.group("region", 412, 80, 648, 694, t["region"])
    c.node("s3", 476, 214, 48, t["s3_store"])
    c.node("s3", 476, 454, 48, t["s3_admin"])
    c.path([(236, 214), (450, 214)], label=t["oac"], label_at=(343, 206))
    c.path([(236, 454), (450, 454)], label=t["oac"], label_at=(343, 446))

    # VPC, subnets and hosts.
    c.group("vpc", 552, 120, 496, 476, t["vpc"], group_icon="vpc")
    c.group("public", 566, 160, 318, 424, t["public"], group_icon="public-subnet", size=13)
    c.path([(236, 334), (582, 334)], label=t["api_path"], label_at=(400, 326))
    c.node("elastic-ip", 608, 334, 44, t["eip"], label_gap=6)
    c.path([(632, 328), (640, 328), (640, 289), (650, 289)])
    c.text(612, 282, t["normal"], size=12, fill=MUTED, anchor="middle")
    c.path([(632, 340), (640, 340), (640, 491), (650, 491)], "failover")
    c.text(612, 484, t["failover"], size=12, fill=FAILOVER, anchor="middle")

    c.box("spot", 652, 196, 218, 186)
    c.add(icon("ec2-spot-instance", 662, 204, 36))
    c.text(704, 218, t["spot_title"], size=13, weight="bold")
    c.text(704, 235, t["spot_sub"], size=11, fill=MUTED)
    for i, key in enumerate(("nginx", "api_ecs", "valkey_ecs")):
        c.chip(664, 252 + i * 40, 194, t[key])

    c.box("standby", 652, 398, 218, 172)
    c.add(icon("ec2-instance", 662, 406, 36))
    c.text(704, 420, t["od_title"], size=13, weight="bold", fill=MUTED)
    c.text(704, 437, t["od_sub"], size=11, fill=MUTED)
    for i, key in enumerate(("nginx", "api_docker", "valkey_docker")):
        c.chip(664, 454 + i * 40, 194, t[key], standby=True)

    c.group("private", 896, 160, 138, 424, t["private"][0], group_icon="private-subnet", size=12)
    c.text(930, 194, t["private"][1], size=12, weight="bold", fill=INK)
    c.node("rds", 965, 380, 48, t["rds"])
    c.path([(870, 289), (888, 289), (888, 368), (939, 368)])
    c.path([(870, 491), (888, 491), (888, 392), (939, 392)], "failover")

    # Runtime automation and shared services.
    c.group("control", 426, 626, 318, 134, t["control"])
    for i, (name, label) in enumerate(t["control_items"]):
        c.node(name, 470 + i * 76, 680, 36, label.split("\n"), label_gap=4, bold_first=False)
    c.path([(584, 626), (584, 606), (600, 606), (600, 394)], "control")
    c.text(606, 618, t["control_to"], size=11, fill=CONTROL)
    c.group("shared", 756, 626, 290, 134, t["shared"])
    for i, (name, label) in enumerate(t["shared_items"]):
        c.node(name, 791 + i * 72, 680, 36, label.split("\n"), label_gap=4, bold_first=False)

    legend(c, 30, 604, 370, t)
    return c.render()


def operations(lang: str) -> str:
    t = TEXT[lang]
    c = Canvas(1080, 700, lang, t["ops_title"])
    c.text(32, 44, t["ops_title"], size=21, weight="bold")
    c.text(32, 68, t["ops_sub"], size=13, fill=MUTED)

    # Part 1: the weekday timeline, 07:00 to 23:30.
    c.text(32, 108, t["ops_a"], size=15, weight="bold")
    x0, x1, h0, h1 = 190, 1040, 7.0, 23.5
    def hx(hour: float) -> float:
        return x0 + (hour - h0) * (x1 - x0) / (h1 - h0)
    top, bottom = 140, 304
    c.add(f'<rect x="{hx(8):g}" y="{top - 14}" width="{hx(22) - hx(8):g}" height="{bottom - top + 14}" '
          f'fill="#EEF6E6" stroke="#7AA116" stroke-width="1" rx="6"/>')
    c.text((hx(8) + hx(22)) / 2, top - 1, t["band"], size=12, weight="bold", fill="#4D6A0E", anchor="middle")
    for hour in range(7, 24):
        x = hx(hour)
        c.add(f'<line x1="{x:g}" y1="{bottom}" x2="{x:g}" y2="{bottom + 6}" stroke="{CONTROL}"/>')
        c.text(x, bottom + 20, f"{hour:02d}", size=11, fill=MUTED, anchor="middle")
    rows = [("row_rds", 156), ("row_spot", 196), ("row_guard", 236), ("row_backstop", 276)]
    for key, y in rows:
        c.text(32, y + 15, t[key], size=13, weight="bold")
    def bar(y, start, end, fill, stroke, label):
        c.add(f'<rect x="{hx(start):g}" y="{y}" width="{hx(end) - hx(start):g}" height="22" rx="5" '
              f'fill="{fill}" stroke="{stroke}"/>')
        c.text(hx(start) + 10, y + 15, label, size=12, fill=INK)
    bar(156, 7.25, 22.5, "#F6E3F8", "#C925D1", t["bar_rds"])
    bar(196, 7.25, 22.0, "#FFE9D2", "#ED7100", t["bar_spot"])
    for i in range(28):
        x = hx(8 + i * 0.5)
        c.add(f'<rect x="{x - 3:g}" y="{241}" width="6" height="12" rx="1.5" fill="#E7157B"/>')
    c.text(hx(15), 232, t["guard_note"], size=11, fill=MUTED, anchor="middle")
    c.add(f'<rect x="{hx(22.25) - 3:g}" y="281" width="6" height="12" rx="1.5" fill="{CONTROL}"/>')
    c.add(f'<rect x="{hx(23.25) - 3:g}" y="281" width="6" height="12" rx="1.5" fill="{CONTROL}"/>')
    c.text(hx(22.25) - 10, 292, t["backstop_note"], size=11, fill=MUTED, anchor="end")
    for i, (clock, name) in enumerate(t["events"]):
        hh, mm = clock.split(":")
        x = hx(int(hh) + int(mm) / 60)
        c.add(f'<line x1="{x:g}" y1="{top - 14}" x2="{x:g}" y2="{bottom + 40 + (i % 2) * 18}" '
              f'stroke="{INK}" stroke-width="1" stroke-dasharray="3 3"/>')
        anchor = "start" if i < 2 else "end"
        c.text(x + (5 if anchor == "start" else -5), bottom + 46 + (i % 2) * 18, f"{clock} {name}",
               size=12, weight="bold", fill=INK, anchor=anchor)

    # Part 2: failover and failback.
    c.text(32, 418, t["ops_b"], size=15, weight="bold")
    c.text(32, 442, t["example"], size=12, fill=MUTED)
    styles = [("#FFF6EC", "#ED7100"), ("#FFF3D6", "#A34300"), ("#F5F6F7", "#545B64"), ("#F3F7EA", "#7AA116")]
    xs = [40, 300, 560, 820]
    for (title, mode), x, (fill, stroke) in zip(t["states"], xs, styles):
        c.add(f'<rect x="{x}" y="462" width="220" height="74" rx="10" fill="{fill}" stroke="{stroke}" stroke-width="1.8"/>')
        c.text(x + 110, 494, title, size=14, weight="bold", anchor="middle")
        c.text(x + 110, 518, f"mode: {mode}", size=12, fill=MUTED, anchor="middle")
    for i, label in enumerate(t["transitions"]):
        x = xs[i] + 220
        style = "failover" if i < 2 else "normal"
        c.path([(x + 2, 499), (x + 38, 499)], style)
        c.text(x + 20, 556, label, size=11, fill=FAILOVER if style == "failover" else MUTED, anchor="middle")
    c.path([(930, 536), (930, 578), (150, 578), (150, 540)], "normal")
    c.text(540, 594, t["return"], size=11, fill=MUTED, anchor="middle")
    for i, (name, note) in enumerate(t["notes"]):
        y = 616 + i * 26
        c.add(icon(name, 40, y - 14, 20))
        c.text(68, y + 1, note, size=12, fill=INK)
    return c.render()


def cicd(lang: str) -> str:
    t = TEXT[lang]
    c = Canvas(1080, 518, lang, t["ci_title"])
    c.text(32, 44, t["ci_title"], size=21, weight="bold")
    c.text(32, 68, t["ci_sub"], size=13, fill=MUTED)

    def card(x, y, w, h, lines, kind="shared", bold=True):
        c.box(kind, x, y, w, h)
        for i, value in enumerate(lines):
            c.text(x + w / 2, y + 26 + i * 18, value, size=13 if i == 0 and bold else 12,
                   weight="bold" if i == 0 and bold else "normal", fill=INK if i == 0 else MUTED, anchor="middle")

    def gate(x, y, label):
        c.add(f'<rect x="{x}" y="{y}" width="150" height="22" rx="11" fill="#FFF3D6" stroke="#A34300"/>')
        c.text(x + 75, y + 15, label, size=11, fill="#8A3B00", anchor="middle")

    card(24, 126, 132, 66, t["ci_trigger"])
    c.box("shared", 185, 101, 294, 158)
    c.text(332, 128, t["ci_box"], size=14, weight="bold", anchor="middle")
    for i, item in enumerate(t["ci_items"]):
        c.text(200, 155 + i * 24, "• " + item, size=12)
    c.path([(156, 158), (183, 158)])

    card(569, 120, 245, 65, t["pub"])
    gate(616, 93, t["pub_gate"])
    c.path([(479, 156), (567, 156)])
    c.text(523, 146, t["main_only"], size=11, fill=MUTED, anchor="middle")
    c.node("ecr", 944, 140, 40, t["ecr"], label_gap=2)
    c.path([(814, 146), (921, 146)])

    card(569, 244, 245, 65, t["fe"])
    gate(616, 218, t["fe_gate"])
    c.path([(479, 232), (503, 232), (503, 273), (567, 273)])
    c.text(531, 263, t["main_only"], size=11, fill=MUTED, anchor="middle")
    c.path([(814, 273), (897, 273)])
    c.add(icon("s3", 903, 254, 34))
    c.add(icon("cloudfront", 951, 254, 34))
    c.text(944, 308, t["fe_dest"][0], size=13, weight="bold", anchor="middle")
    c.text(944, 325, t["fe_dest"][1], size=12, fill=MUTED, anchor="middle")
    for i, note in enumerate(t["ci_notes"]):
        c.text(34, 302 + i * 19, note, size=12, fill=MUTED)

    c.text(32, 384, t["release"], size=15, weight="bold")
    xs = [64, 299, 534]
    for i, ((title, sub), x) in enumerate(zip(t["rel_steps"], xs)):
        card(x, 406, 190, 60, [title, sub])
        if i:
            c.path([(xs[i - 1] + 190, 436), (x - 2, 436)])
    c.node("ecs", 944, 428, 40, t["ecs"], label_gap=2)
    c.path([(724, 436), (920, 436)])
    return c.render()


DIAGRAMS = {"architecture": architecture, "operations": operations, "cicd": cicd}


def main() -> None:
    for name, build in DIAGRAMS.items():
        for lang in LANGS:
            (HERE / f"{name}.{lang}.svg").write_text(build(lang), encoding="utf-8")


if __name__ == "__main__":
    main()
