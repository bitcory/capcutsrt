#!/usr/bin/env python3
"""CapCutSRT 로그인 게이트 — tbstudy 서버 연결코드 인증.

흐름:
  1) 앱 시작 시 keyring 에 저장된 연결코드를 읽어 서버에 검증 요청.
  2) 허용(allowed) 이면 통과. 없거나 거부되면 활성화 다이얼로그를 띄워
     사용자가 연결코드(CAPS-XXXX-...)를 입력하게 한다.
  3) 검증 성공 시 코드를 keyring 에 저장하고 마지막 성공 시각을 기록.
  4) 인터넷이 끊겨도 최근 GRACE_DAYS 안에 성공한 적이 있으면 오프라인 통과.

연결코드는 tbstudy 마이페이지 → "캡컷SRT 앱 연결" 에서 발급한다.
관리자가 권한을 끄면 다음 실행에서 서버가 거부하여 즉시 차단된다.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from datetime import datetime, timezone

from PySide6.QtCore import Qt, QSettings
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

# ── 설정 ────────────────────────────────────────────────────────────────
# 서버 주소: 환경변수 CAPSRT_SERVER 로 덮어쓸 수 있음(개발 시 localhost 등).
SERVER_URL = os.environ.get("CAPSRT_SERVER", "https://tbs.aitoolb.com").rstrip("/")
VERIFY_PATH = "/api/desktop/verify"
KEYRING_SERVICE = "CapCutSRT"
KEYRING_USER = "connection_code"
GRACE_DAYS = 7          # 오프라인 허용 기간(마지막 성공 이후)
HTTP_TIMEOUT = 10       # 초

_settings = QSettings("toolb", "CapCutSRT")


# ── keyring(보안 저장소) 래퍼 — 누락/오류 시에도 죽지 않도록 ─────────────
def _load_token() -> str | None:
    try:
        import keyring
        return keyring.get_password(KEYRING_SERVICE, KEYRING_USER)
    except Exception:
        # keyring 백엔드가 없을 때의 폴백: QSettings 에 평문 저장(차선책)
        v = _settings.value("token")
        return str(v) if v else None


def _save_token(token: str) -> None:
    try:
        import keyring
        keyring.set_password(KEYRING_SERVICE, KEYRING_USER, token)
        return
    except Exception:
        pass
    _settings.setValue("token", token)


def _clear_token() -> None:
    try:
        import keyring
        keyring.delete_password(KEYRING_SERVICE, KEYRING_USER)
    except Exception:
        pass
    _settings.remove("token")


def _mark_success() -> None:
    _settings.setValue("last_ok", datetime.now(timezone.utc).isoformat())


def _within_grace() -> bool:
    raw = _settings.value("last_ok")
    if not raw:
        return False
    try:
        last = datetime.fromisoformat(str(raw))
        delta = datetime.now(timezone.utc) - last
        return delta.days < GRACE_DAYS
    except Exception:
        return False


# ── 서버 검증 ────────────────────────────────────────────────────────────
class VerifyResult:
    def __init__(self, ok: bool, reason: str = "", nickname: str = "", network_error: bool = False):
        self.ok = ok
        self.reason = reason            # "invalid" | "no_access" | ""
        self.nickname = nickname
        self.network_error = network_error


def verify_token(token: str) -> VerifyResult:
    """서버에 연결코드를 검증 요청. 네트워크 오류는 network_error=True 로 표시."""
    token = (token or "").strip()
    if not token:
        return VerifyResult(False, reason="invalid")

    data = json.dumps({"token": token}).encode("utf-8")
    req = urllib.request.Request(
        SERVER_URL + VERIFY_PATH,
        data=data,
        headers={"Content-Type": "application/json", "User-Agent": "CapCutSRT-Desktop"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        # 400 등도 본문에 reason 이 있을 수 있으나, 보수적으로 invalid 처리
        try:
            body = json.loads(e.read().decode("utf-8"))
        except Exception:
            return VerifyResult(False, reason="invalid")
    except (urllib.error.URLError, TimeoutError, OSError):
        return VerifyResult(False, network_error=True)
    except Exception:
        return VerifyResult(False, network_error=True)

    if body.get("allowed"):
        return VerifyResult(True, nickname=body.get("nickname") or "")
    return VerifyResult(False, reason=body.get("reason") or "invalid")


# ── 활성화 다이얼로그 ─────────────────────────────────────────────────────
class ActivationDialog(QDialog):
    def __init__(self, parent=None, message: str = ""):
        super().__init__(parent)
        self.setWindowTitle("CapCut SRT — 앱 연결")
        self.setModal(True)
        self.setMinimumWidth(440)
        self.token: str | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(28, 26, 28, 22)
        root.setSpacing(14)

        title = QLabel("연결코드 입력")
        title.setStyleSheet("font-size: 19px; font-weight: 800;")
        root.addWidget(title)

        desc = QLabel(
            "tbstudy 사이트 → <b>마이페이지 → 캡컷SRT 앱 연결</b> 에서 발급한\n"
            "연결코드를 붙여넣으세요.".replace("\n", "<br>")
        )
        desc.setWordWrap(True)
        desc.setStyleSheet("color: #a8a4b2; font-size: 13px;")
        root.addWidget(desc)

        self.input = QLineEdit()
        self.input.setPlaceholderText("CAPS-XXXX-XXXX-XXXX-XXXX")
        self.input.setStyleSheet(
            "padding: 12px 14px; font-size: 16px; letter-spacing: 0.04em;"
            "border-radius: 10px; border: 1px solid #34323d; background: #1f1d26; color: #f5f4f7;"
        )
        self.input.returnPressed.connect(self._on_ok)
        root.addWidget(self.input)

        self.error = QLabel(message)
        self.error.setWordWrap(True)
        self.error.setStyleSheet("color: #fb7185; font-size: 12.5px;")
        self.error.setVisible(bool(message))
        root.addWidget(self.error)

        btns = QHBoxLayout()
        btns.setSpacing(10)
        btns.addStretch(1)

        cancel = QPushButton("종료")
        cancel.setStyleSheet(
            "padding: 10px 18px; border-radius: 10px; background: #26242e;"
            "color: #a8a4b2; font-weight: 700; border: 1px solid #34323d;"
        )
        cancel.clicked.connect(self.reject)
        btns.addWidget(cancel)

        self.ok_btn = QPushButton("연결")
        self.ok_btn.setStyleSheet(
            "padding: 10px 22px; border-radius: 10px; background: #22d3ee;"
            "color: #15141a; font-weight: 800; border: none;"
        )
        self.ok_btn.setDefault(True)
        self.ok_btn.clicked.connect(self._on_ok)
        btns.addWidget(self.ok_btn)

        root.addLayout(btns)

    def _set_error(self, text: str) -> None:
        self.error.setText(text)
        self.error.setVisible(bool(text))

    def _on_ok(self) -> None:
        code = self.input.text().strip()
        if not code:
            self._set_error("연결코드를 입력하세요.")
            return
        self.ok_btn.setEnabled(False)
        self.ok_btn.setText("확인 중…")
        try:
            res = verify_token(code)
        finally:
            self.ok_btn.setEnabled(True)
            self.ok_btn.setText("연결")

        if res.ok:
            _save_token(code)
            _mark_success()
            self.token = code
            self.accept()
        elif res.network_error:
            self._set_error("서버에 연결할 수 없습니다. 인터넷 연결을 확인하세요.")
        elif res.reason == "no_access":
            self._set_error("이 계정은 캡컷SRT 앱 사용 권한이 없습니다. 관리자에게 문의하세요.")
        else:
            self._set_error("연결코드가 올바르지 않습니다. 다시 확인하세요.")


# ── 진입 함수 ────────────────────────────────────────────────────────────
def ensure_licensed(parent=None) -> bool:
    """사용 허가 여부를 보장. 통과하면 True, 사용자가 종료를 택하면 False."""
    token = _load_token()

    if token:
        res = verify_token(token)
        if res.ok:
            _mark_success()
            return True
        if res.network_error:
            # 오프라인 — 최근에 성공했으면 통과(grace), 아니면 차단
            if _within_grace():
                return True
            QMessageBox.warning(
                parent, "오프라인",
                "서버에 연결할 수 없어 사용 권한을 확인하지 못했습니다.\n"
                "인터넷에 연결한 뒤 다시 실행해 주세요.",
            )
            return False
        if res.reason == "no_access":
            # 권한이 회수됨 — 코드는 유지하되 입력 화면에서 안내
            dlg = ActivationDialog(
                parent,
                message="사용 권한이 해제되었습니다. 관리자에게 문의하거나 다른 연결코드를 입력하세요.",
            )
            return dlg.exec() == QDialog.Accepted
        # invalid → 저장된 코드 폐기 후 재입력
        _clear_token()

    dlg = ActivationDialog(parent)
    return dlg.exec() == QDialog.Accepted
