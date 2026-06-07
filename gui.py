#!/usr/bin/env python3
"""CapCut SRT — 오디오/비디오 → SRT 자막 추출기 (PySide6 다크 테마)."""
from __future__ import annotations

import multiprocessing
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QDragEnterEvent, QDropEvent, QFont, QIcon, QImage, QPainter, QPixmap

try:
    import qtawesome as _qta
except ImportError:
    _qta = None


def lucide(name: str, color: str = "#0f172a", size: int = 18) -> QIcon:
    """Phosphor outline 아이콘(=Lucide 유사 세트). qtawesome 누락 시 빈 QIcon."""
    if _qta is None:
        return QIcon()
    try:
        return _qta.icon(f"ph.{name}", color=color)
    except Exception:
        return QIcon()
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from faster_whisper import WhisperModel

import capcut_project
import font_utils
import video_render


def resource_path(name: str) -> Path:
    """PyInstaller 번들(sys._MEIPASS) 및 개발 모드 둘 다 지원하는 리소스 경로."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / name


SUPPORTED_EXTS = {
    ".mp3", ".wav", ".m4a", ".flac", ".ogg", ".opus", ".aac", ".wma",
    ".mp4", ".mkv", ".mov", ".avi", ".webm", ".flv",
}

# Whisper가 침묵·BGM 구간에서 만들어내는 한국어/영어 환각 패턴.
# 정확 일치가 아닌 부분 포함(lowercase) 매칭. 짧고 강한 패턴만 등록해 false positive 최소화.
HALLUCINATION_PATTERNS = [
    "다음 영상에서 만나",
    "다음 시간에 만나",
    "구독과 좋아요",
    "구독 좋아요",
    "구독 부탁",
    "좋아요 부탁",
    "시청해주셔서 감사",
    "시청해 주셔서 감사",
    "끝까지 시청해",
    "이 영상이 도움이 되",
    "mbc 뉴스",
    "kbs 뉴스",
    "thanks for watching",
    "thank you for watching",
    "subscribe to",
    "don't forget to subscribe",
    "like and subscribe",
]


# 자막 한 줄이 이 시간(초)보다 길면 분리 시도. Whisper가 여러 phrase를 합치는 케이스 보정.
MAX_PHRASE_DURATION_S = 8.0
# 자막 한 줄의 최소 길이. 분리 시 양쪽이 모두 이만큼은 되어야 분리하고,
# 최종 결과에서 이보다 짧은 자막은 가까운 이웃과 병합한다 → 한 단어 단편 방지.
MIN_PHRASE_DURATION_S = 1.5
# 분리 시 사용할 최소 침묵(초). 이보다 작은 gap에서는 분리 안 함 (mid-word 컷 방지).
PHRASE_SPLIT_GAP_S = 0.5


def split_long_words(ws: list) -> list[list]:
    """긴 phrase를 단어 사이 큰 침묵에서 분리하되, 양쪽이 MIN_PHRASE_DURATION_S 이상 되는 위치만 후보로."""
    if not ws or ws[-1].end - ws[0].start <= MAX_PHRASE_DURATION_S:
        return [ws]
    best_gap = 0.0
    best_idx = -1
    for i in range(1, len(ws)):
        first_dur = ws[i - 1].end - ws[0].start
        second_dur = ws[-1].end - ws[i].start
        # "참" 같은 0.7s 단편 생성 방지 — 양쪽 모두 충분히 길어야 분리 후보
        if first_dur < MIN_PHRASE_DURATION_S or second_dur < MIN_PHRASE_DURATION_S:
            continue
        gap = ws[i].start - ws[i - 1].end
        if gap > best_gap:
            best_gap = gap
            best_idx = i
    if best_idx <= 0 or best_gap < PHRASE_SPLIT_GAP_S:
        return [ws]
    return split_long_words(ws[:best_idx]) + split_long_words(ws[best_idx:])


# 자막 한 줄의 최소 표시 길이(초). 정렬 보간 시 두 앵커가 충돌(같은 시각)하면
# 0초 자막이 나오는데, 이를 방지하기 위해 다음 자막 시작 시각을 살짝 밀어 최소 표시 시간을 확보한다.
MIN_VISIBLE_SUBTITLE_S = 0.5
# 너무 짧은 자막을 이웃과 병합할 때 허용할 최대 무음 간격.
# 노래 인트로/간주처럼 긴 공백을 건너뛰어 합치면 싱크가 크게 틀어진다.
MAX_TINY_MERGE_GAP_S = 1.0


def enforce_min_visible(items: list[tuple[float, float, str]]) -> list[tuple[float, float, str]]:
    """0초/너무 짧은 자막을 다음 자막 시작 시각을 미세하게 밀어 최소 길이 확보."""
    if not items:
        return items
    items = list(items)
    for i in range(len(items)):
        s, e, txt = items[i]
        if e - s >= MIN_VISIBLE_SUBTITLE_S:
            continue
        target_end = s + MIN_VISIBLE_SUBTITLE_S
        if i + 1 < len(items):
            next_s, next_e, next_txt = items[i + 1]
            # 다음 자막의 끝까지는 침범 안 하게 클램프
            new_end = min(target_end, next_e)
            items[i] = (s, new_end, txt)
            if new_end > next_s:
                items[i + 1] = (new_end, next_e, next_txt)
        else:
            items[i] = (s, target_end, txt)
    return items


def merge_tiny_phrases(items: list[tuple[float, float, str]]) -> list[tuple[float, float, str]]:
    """MIN_PHRASE_DURATION_S 미만 자막을 가까운 이웃에 병합하되 긴 무음은 넘지 않는다."""
    if len(items) <= 1:
        return items
    items = list(items)
    i = 0
    while i < len(items):
        if len(items) <= 1:
            break
        s, e, txt = items[i]
        if e - s >= MIN_PHRASE_DURATION_S:
            i += 1
            continue
        prev_gap = (s - items[i - 1][1]) if i > 0 else float("inf")
        next_gap = (items[i + 1][0] - e) if i + 1 < len(items) else float("inf")
        if min(prev_gap, next_gap) > MAX_TINY_MERGE_GAP_S:
            i += 1
            continue
        if prev_gap <= next_gap and i > 0:
            ps, _, ptxt = items[i - 1]
            items[i - 1] = (ps, e, (ptxt + " " + txt).strip())
            items.pop(i)
            # 병합된 이전 항목을 다시 검사 (체인 병합 가능)
            i = max(0, i - 1)
        elif i + 1 < len(items):
            _, ne, ntxt = items[i + 1]
            items[i + 1] = (s, ne, (txt + " " + ntxt).strip())
            items.pop(i)
            # 합쳐진 다음 항목 위치를 다시 검사
        else:
            i += 1
    return items


def is_hallucination(text: str) -> bool:
    t = text.strip().lower()
    if not t:
        return True
    return any(p in t for p in HALLUCINATION_PATTERNS)


MODELS = ["turbo", "large-v3"]
CONTENT_MODES = [
    ("음성", "speech"),
    ("음악", "music"),
]
LANGUAGES = [
    ("자동 감지", None),
    ("한국어", "ko"),
    ("English", "en"),
    ("日本語", "ja"),
    ("中文", "zh"),
    ("Español", "es"),
]


def format_timestamp(seconds: float) -> str:
    ms = int(round(seconds * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def format_elapsed(seconds: float) -> str:
    s = int(seconds)
    h, s = divmod(s, 3600)
    m, s = divmod(s, 60)
    return f"{h:d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def reveal_in_file_manager(path: Path) -> None:
    """플랫폼별 파일 탐색기에서 해당 파일 위치 열기."""
    if sys.platform == "darwin":
        subprocess.run(["open", "-R", str(path)], check=False)
    elif sys.platform.startswith("win"):
        subprocess.run(["explorer", f"/select,{path}"], check=False)
    else:
        subprocess.run(["xdg-open", str(path.parent)], check=False)


def open_file(path: Path) -> None:
    """기본 앱으로 파일 열기."""
    if sys.platform == "darwin":
        subprocess.run(["open", str(path)], check=False)
    elif sys.platform.startswith("win"):
        os.startfile(str(path))  # type: ignore[attr-defined]
    else:
        subprocess.run(["xdg-open", str(path)], check=False)


def ensure_ascii_path(src: Path) -> tuple[Path, Path | None]:
    """경로에 비-ASCII 문자가 있으면 임시 ASCII 경로에 복사하고 그 경로 반환.

    PyAV(faster-whisper의 FFmpeg 래퍼)가 Windows에서 한글/유니코드 경로를 못 여는
    이슈(errno 22) 우회용. ASCII 경로면 원본 그대로 반환.

    Returns:
        (사용할 경로, 정리 대상 임시 파일 또는 None)
    """
    try:
        str(src).encode("ascii")
        return src, None
    except UnicodeEncodeError:
        pass
    import shutil
    tmp_dir = Path(tempfile.gettempdir()) / "capcutsrt_input"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    ext = src.suffix.lower() or ".dat"
    tmp_path = tmp_dir / f"input_{int(time.time() * 1000)}{ext}"
    shutil.copy2(src, tmp_path)
    return tmp_path, tmp_path


class TranscribeWorker(QThread):
    progress = Signal(int, str)
    segment = Signal(str, str, str)
    done = Signal(str)
    failed = Signal(str)

    def __init__(
        self,
        input_path: Path,
        output_path: Path,
        model: str,
        language: str | None,
        vad_filter: bool = False,
        filter_hallucinations: bool = True,
    ):
        super().__init__()
        self.input_path = input_path
        self.output_path = output_path
        self.model_size = model
        self.language = language
        self.vad_filter = vad_filter
        self.filter_hallucinations = filter_hallucinations
        self._cancel = False

    def cancel(self) -> None:
        self._cancel = True

    def run(self) -> None:
        # 임시 파일에 먼저 쓰고 완료 시에만 최종 파일로 교체 (원본 보호)
        tmp_path = self.output_path.with_suffix(self.output_path.suffix + ".tmp")
        ascii_input_cleanup: Path | None = None
        try:
            self.progress.emit(0, f"모델 로드 중: {self.model_size} (최초 1회 다운로드)")
            # 한글/유니코드 경로면 임시 ASCII 경로로 복사 (PyAV Windows 호환)
            safe_input, ascii_input_cleanup = ensure_ascii_path(self.input_path)
            if ascii_input_cleanup:
                self.progress.emit(2, "한글 경로 호환을 위해 임시 복사 중…")
            model = WhisperModel(self.model_size, device="cpu", compute_type="int8")

            self.progress.emit(5, "전사 시작…")
            # condition_on_previous_text=False: 이전 자막을 다음 추론에 사용하지 않음 → 환각 연쇄 차단.
            # hallucination_silence_threshold=2.0: 침묵 2초 이상 구간에서 생성된 환각 자동 감지/제거 (faster-whisper >=1.0).
            # word_timestamps=True: 단어별 정확한 시각을 받아 노래/간주 구간에서 자막 시작점이
            # chunk 경계로 일찍 잡히는 문제를 보정 (segment.start = 첫 단어 시작 시각).
            segments, info = model.transcribe(
                str(safe_input),
                language=self.language,
                vad_filter=self.vad_filter,
                beam_size=10,
                best_of=10,
                patience=1.2,
                condition_on_previous_text=False,
                hallucination_silence_threshold=2.0,
                word_timestamps=True,
                language_detection_segments=3,
            )
            duration = max(info.duration, 0.001)
            self.progress.emit(
                8, f"언어 {info.language} · 전체 길이 {duration:.0f}s"
            )

            # 1) Whisper 세그먼트를 모두 메모리에 모음 (환각 필터 + 진행률 emit).
            # 다음 단계의 cross-segment 보정과 phrase 분리를 위해 일단 다 받아놓는다.
            dropped = 0
            materialized: list[dict] = []
            for seg in segments:
                if self._cancel:
                    self._cleanup_tmp(tmp_path)
                    self.failed.emit("사용자가 취소했습니다. (기존 파일 보존)")
                    return
                text = seg.text.strip()
                seg_start_raw = seg.start
                seg_end_raw = seg.end
                if self.filter_hallucinations and is_hallucination(text):
                    dropped += 1
                    self.segment.emit(
                        format_timestamp(seg_start_raw), format_timestamp(seg_end_raw),
                        f"[환각 제거] {text}",
                    )
                    pct = min(int(8 + 91 * (seg_end_raw / duration)), 99)
                    self.progress.emit(pct, f"환각 제거 · {format_timestamp(seg_start_raw)}")
                    continue
                materialized.append({
                    "words": list(getattr(seg, "words", None) or []),
                    "text": text,
                    "seg_start": seg_start_raw,
                    "seg_end": seg_end_raw,
                })
                pct = min(int(8 + 91 * (seg_end_raw / duration)), 99)
                self.progress.emit(pct, f"처리 중 · {format_timestamp(seg_start_raw)}")
            if dropped:
                self.progress.emit(99, f"환각 자막 {dropped}개 자동 제거됨")

            if not materialized:
                self._cleanup_tmp(tmp_path)
                self.failed.emit("전사 결과가 비어있습니다. 음원에 인식 가능한 음성이 있는지 확인하세요.")
                return

            # 2) Whisper 세그먼트 경계 오인식 보정.
            # 다음 phrase의 첫 단어("Stars are dancing…"의 "Stars")를 직전 세그먼트
            # 끝에 붙여버리는 케이스 보정 — 마지막 단어 앞 0.6초+ 침묵이면 다음 세그먼트로.
            self.progress.emit(99, "세그먼트 경계 보정 중…")
            TRAILING_GAP_S = 0.6
            for i in range(len(materialized) - 1):
                cur = materialized[i]["words"]
                nxt = materialized[i + 1]["words"]
                if len(cur) < 3 or not nxt:
                    continue
                while len(cur) >= 2:
                    if cur[-1].start - cur[-2].end > TRAILING_GAP_S:
                        nxt.insert(0, cur.pop())
                    else:
                        break

            # 3) 8초 초과 세그먼트는 가장 큰 침묵에서 분리, collected 빌드.
            collected: list[tuple[float, float, str]] = []
            for m in materialized:
                words = m["words"]
                if words:
                    for grp in split_long_words(words):
                        ph_start = grp[0].start
                        ph_end = grp[-1].end
                        ph_text = "".join(x.word for x in grp).strip()
                        if not ph_text:
                            continue
                        collected.append((ph_start, ph_end, ph_text))
                        self.segment.emit(
                            format_timestamp(ph_start), format_timestamp(ph_end), ph_text,
                        )
                else:
                    collected.append((m["seg_start"], m["seg_end"], m["text"]))
                    self.segment.emit(
                        format_timestamp(m["seg_start"]), format_timestamp(m["seg_end"]),
                        m["text"],
                    )

            # 4) 너무 짧은 단편을 가까운 이웃과 병합.
            collected = merge_tiny_phrases(collected)

            # 4) 양 경로 공통 — 0초/너무 짧은 자막 방지 (최소 표시 시간 확보).
            collected = enforce_min_visible(collected)

            if not collected:
                self._cleanup_tmp(tmp_path)
                self.failed.emit("전사 결과가 비어있습니다. 음원에 인식 가능한 음성이 있는지 확인하세요.")
                return

            # 6) 표준 SRT 포맷(UTF-8 no BOM + LF) 기록.
            # 자막은 실제 발화 끝 시각을 유지한다. 화면/이미지 트랙의 빈 구간 보정은
            # CapCut 프로젝트 빌더 쪽에서 처리하고, SRT 타이밍은 건드리지 않는다.
            with tmp_path.open("w", encoding="utf-8", newline="\n") as f:
                for i, (s, e, txt) in enumerate(collected):
                    f.write(f"{i + 1}\n{format_timestamp(s)} --> {format_timestamp(e)}\n{txt}\n\n")
                f.flush()
                os.fsync(f.fileno())

            # 성공: 최종 파일로 교체 (atomic rename)
            os.replace(tmp_path, self.output_path)

            self.progress.emit(100, "완료")
            self.done.emit(str(self.output_path))
        except Exception as e:  # noqa: BLE001
            self._cleanup_tmp(tmp_path)
            self.failed.emit(f"{type(e).__name__}: {e}")
        finally:
            if ascii_input_cleanup is not None:
                try:
                    ascii_input_cleanup.unlink()
                except OSError:
                    pass

    @staticmethod
    def _cleanup_tmp(tmp_path: Path) -> None:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass


class DropZone(QLabel):
    fileDropped = Signal(Path)
    clicked = Signal()

    def __init__(self):
        super().__init__()
        self.setObjectName("dropZone")
        self.setAlignment(Qt.AlignCenter)
        self.setAcceptDrops(True)
        self.setMinimumHeight(104)
        self.setCursor(Qt.PointingHandCursor)
        self._set_idle()

    def _refresh_style(self) -> None:
        self.style().unpolish(self)
        self.style().polish(self)

    def _set_idle(self, name: str | None = None):
        if name:
            self.setText(
                f"✅  선택됨 · {name}\n\n"
                "다른 파일을 드롭하거나 클릭해서 변경"
            )
            self.setProperty("selected", True)
        else:
            self.setText(
                "🎙  오디오 또는 비디오 파일을 여기로 드래그하세요\n\n"
                "클릭하면 파일 선택 창이 열립니다\n"
                "mp3 · wav · m4a · flac · mp4 · mov · mkv · webm …"
            )
            self.setProperty("selected", False)
        self.setProperty("active", False)
        self._refresh_style()

    def dragEnterEvent(self, e: QDragEnterEvent) -> None:
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
            self.setProperty("active", True)
            self._refresh_style()

    def dragLeaveEvent(self, e) -> None:
        self.setProperty("active", False)
        self._refresh_style()

    def dropEvent(self, e: QDropEvent) -> None:
        urls = e.mimeData().urls()
        if not urls:
            return
        path = Path(urls[0].toLocalFile())
        if path.suffix.lower() not in SUPPORTED_EXTS:
            QMessageBox.warning(self, "지원하지 않는 형식", f"{path.suffix} 확장자는 지원되지 않습니다.")
            self._set_idle()
            return
        self.fileDropped.emit(path)

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(e)


class ProjectBuilderWorker(QThread):
    progress = Signal(str)
    done = Signal(str)
    failed = Signal(str)

    def __init__(self, srt: str, images: list[str], audio: str, out_dir: str, name: str,
                 clip_effect: str = "none"):
        super().__init__()
        self.srt = srt
        self.images = images
        self.audio = audio
        self.out_dir = out_dir
        self.name = name
        self.clip_effect = clip_effect

    def run(self) -> None:
        try:
            self.progress.emit("템플릿 프로젝트 탐색 중…")
            proj_dir = capcut_project.build_project(
                Path(self.srt),
                [Path(p) for p in self.images],
                Path(self.audio),
                Path(self.out_dir),
                self.name,
                clip_effect=self.clip_effect,
            )
            self.done.emit(str(proj_dir))
        except Exception as e:  # noqa: BLE001
            self.failed.emit(f"{type(e).__name__}: {e}")


def _clean_lyrics_lines(text: str) -> list[str]:
    lines: list[str] = []
    for raw in text.replace("\r\n", "\n").splitlines():
        line = raw.strip()
        if not line or (line.startswith("[") and line.endswith("]")):
            continue
        line = line.replace("—", "").replace("–", "").strip()
        if line:
            lines.append(line)
    return lines


def _norm_align_text(text: str) -> str:
    return re.sub(r"[^0-9a-z가-힣]+", "", text.lower())


class LyricsAlignDialog(QDialog):
    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setWindowTitle("가사 원문으로 시간 맞추기")
        self.resize(620, 520)
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(7)
        title = QLabel("가사 원문")
        title.setStyleSheet("color: #111827; font-size: 12px; font-weight: 700;")
        root.addWidget(title)
        hint = QLabel("Verse/Chorus 같은 태그는 자동으로 무시됩니다. 가사 줄만 붙여넣으면 됩니다.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #64748b; font-size: 12px;")
        root.addWidget(hint)
        self.editor = QTextEdit()
        self.editor.setPlaceholderText("잠들었던 시간 끝에서\n다시 뛰는 작은 숨결\n어제보다 조금 더 크게\n...")
        root.addWidget(self.editor, 1)
        row = QHBoxLayout()
        row.addStretch()
        cancel_btn = QPushButton("취소")
        cancel_btn.clicked.connect(self.reject)
        ok_btn = QPushButton("정렬 시작")
        ok_btn.setObjectName("primary")
        ok_btn.clicked.connect(self.accept)
        row.addWidget(cancel_btn)
        row.addWidget(ok_btn)
        root.addLayout(row)

    def lyrics_text(self) -> str:
        return self.editor.toPlainText()


class LyricsAlignWorker(QThread):
    progress = Signal(str)
    done = Signal(str)
    failed = Signal(str)

    def __init__(self, audio_path: Path, lyrics_text: str):
        super().__init__()
        self.audio_path = audio_path
        self.lyrics_text = lyrics_text

    def run(self) -> None:
        try:
            lines = _clean_lyrics_lines(self.lyrics_text)
            if not lines:
                self.failed.emit("가사 원문이 비어있습니다.")
                return
            try:
                import whisperx
            except ImportError:
                self.failed.emit(
                    "WhisperX가 설치되어 있지 않습니다.\n\n"
                    "고급 정렬 기능을 사용하려면 터미널에서 실행하세요:\n"
                    f"{sys.executable} -m pip install whisperx"
                )
                return

            self.progress.emit("WhisperX 한국어 정렬 모델 로드 중…")
            align_model, metadata = whisperx.load_align_model(language_code="ko", device="cpu")
            lyric_text = " ".join(lines)
            try:
                import av
                with av.open(str(self.audio_path)) as c:
                    duration = float(c.duration / 1_000_000) if c.duration else 3600.0
            except Exception:
                duration = 3600.0

            self.progress.emit("가사 원문을 오디오에 정렬 중…")
            aligned = whisperx.align(
                [{"start": 0.0, "end": duration, "text": lyric_text}],
                align_model,
                metadata,
                str(self.audio_path),
                "cpu",
                return_char_alignments=False,
            )
            words = aligned.get("word_segments") or []
            if not words:
                self.failed.emit("정렬 결과가 비어있습니다. 보컬이 잘 들리는 오디오인지 확인하세요.")
                return

            rows = self._lines_to_srt_rows(lines, words)
            srt_lines: list[str] = []
            for idx, (start, end, text) in enumerate(rows, 1):
                srt_lines.append(f"{idx}\n{format_timestamp(start)} --> {format_timestamp(end)}\n{text}\n")
            self.done.emit("\n".join(srt_lines).strip() + "\n")
        except Exception as e:  # noqa: BLE001
            self.failed.emit(f"{type(e).__name__}: {e}")

    @staticmethod
    def _lines_to_srt_rows(lines: list[str], words: list[dict]) -> list[tuple[float, float, str]]:
        rows: list[tuple[float, float, str]] = []
        pos = 0
        for line in lines:
            target = _norm_align_text(line)
            found: tuple[int, int] | None = None
            for i in range(pos, min(len(words), pos + 80)):
                acc = ""
                for j in range(i, min(len(words), i + 14)):
                    acc += _norm_align_text(str(words[j].get("word", "")))
                    if acc == target:
                        found = (i, j)
                        break
                    if len(acc) > len(target) + 10:
                        break
                if found:
                    break
            if found:
                i, j = found
                start = float(words[i].get("start") or (rows[-1][1] + 0.2 if rows else 0.0))
                end = float(words[j].get("end") or (start + 1.5))
                pos = j + 1
            else:
                start = rows[-1][1] + 0.35 if rows else 0.0
                end = start + 2.0
            if rows and start < rows[-1][1]:
                start = rows[-1][1]
            if end <= start:
                end = start + 1.2
            rows.append((start, end, line))
        return rows


VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".flv"}


class CustomMatchingDialog(QDialog):
    """자막 ↔ 미디어 수동 매칭 모달.

    왼쪽: 자막 슬롯 표 (#, 자막, 길이, 할당된 미디어, 예상 속도)
    오른쪽: 미디어 썸네일 라이브러리 (한 미디어를 여러 슬롯에 재사용 가능)

    사용법:
      1. 왼쪽에서 자막 행을 클릭해 활성화
      2. 오른쪽 미디어 썸네일을 클릭 → 활성 슬롯에 할당, 다음 슬롯으로 자동 이동
      3. 슬롯 우클릭 → 할당 해제

    영상 미디어는 자막 길이와 자체 길이의 비율을 "속도" 컬럼에 표시 — 빌더가
    capcut_project._video_segment 에서 source_timerange/target_timerange 로 자동 속도 조절.
    """

    THUMB_SIZE = 110

    def __init__(self, parent: QWidget, media_paths: list[Path], segments: list):
        super().__init__(parent)
        self.setWindowTitle("자막 ↔ 미디어 매칭 (커스텀)")
        self.resize(1200, 740)
        self.media_paths = media_paths
        self.segments = segments
        # 슬롯별 미디어 인덱스 (None = 미할당)
        self.assignments: list[int | None] = [None] * len(segments)
        # 기본값: 1:1 자동 매칭 (가능한 만큼)
        for i in range(min(len(media_paths), len(segments))):
            self.assignments[i] = i
        # 비디오 길이 캐시 (반복 호출 방지)
        self._video_dur_cache: dict[int, int] = {}
        self._focused_slot = 0
        # 보기 모드: "subtitle" = 자막마다 미디어 선택, "image" = 이미지마다 자막 담기
        self._view_mode = "subtitle"
        self._focused_media = 0
        self._init_ui()
        self._load_media_thumbnails()
        self._refresh_slots()
        if self.segments:
            self.slot_table.selectRow(0)

    def _init_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 12)
        root.setSpacing(7)

        # --- 보기 전환 ---
        view_row = QHBoxLayout()
        view_row.setSpacing(6)
        view_lbl = QLabel("보기")
        view_lbl.setStyleSheet("color: #64748b; font-size: 12px;")
        view_row.addWidget(view_lbl)
        self.view_box = QComboBox()
        self.view_box.addItem("자막 기준 — 자막마다 미디어 선택", "subtitle")
        self.view_box.addItem("이미지 기준 — 이미지마다 자막 담기", "image")
        self.view_box.currentIndexChanged.connect(self._on_view_changed)
        view_row.addWidget(self.view_box)
        view_row.addStretch()
        root.addLayout(view_row)

        self.hint = QLabel()
        self.hint.setWordWrap(True)
        root.addWidget(self.hint)

        self.body = QHBoxLayout()
        self.body.setSpacing(12)

        # --- 자막 패널 ---
        self.subtitle_panel = QWidget()
        sp = QVBoxLayout(self.subtitle_panel)
        sp.setContentsMargins(0, 0, 0, 0)
        sp.setSpacing(6)
        self.subtitle_lbl = QLabel()
        self.subtitle_lbl.setStyleSheet("color: #111827; font-size: 12px; font-weight: 700;")
        sp.addWidget(self.subtitle_lbl)

        self.slot_table = QTableWidget(len(self.segments), 5)
        self.slot_table.setHorizontalHeaderLabels(["#", "자막", "길이", "할당된 미디어", "속도"])
        self.slot_table.verticalHeader().setVisible(False)
        self.slot_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.slot_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.slot_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.slot_table.itemSelectionChanged.connect(self._on_slot_selected)
        self.slot_table.cellClicked.connect(self._on_slot_clicked)
        self.slot_table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.slot_table.customContextMenuRequested.connect(self._on_slot_context)
        header = self.slot_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeToContents)
        self.slot_table.setMinimumWidth(620)
        sp.addWidget(self.slot_table, 1)

        # --- 미디어 패널 ---
        self.media_panel = QWidget()
        mp = QVBoxLayout(self.media_panel)
        mp.setContentsMargins(0, 0, 0, 0)
        mp.setSpacing(6)
        self.media_lbl = QLabel()
        self.media_lbl.setStyleSheet("color: #111827; font-size: 12px; font-weight: 700;")
        mp.addWidget(self.media_lbl)

        self.media_list = QListWidget()
        self.media_list.setViewMode(QListWidget.IconMode)
        self.media_list.setIconSize(QSize(self.THUMB_SIZE, self.THUMB_SIZE))
        self.media_list.setResizeMode(QListWidget.Adjust)
        self.media_list.setMovement(QListWidget.Static)
        self.media_list.setSpacing(6)
        self.media_list.setUniformItemSizes(True)
        self.media_list.setWordWrap(True)
        self.media_list.setMinimumWidth(380)
        self.media_list.itemClicked.connect(self._on_media_clicked)
        mp.addWidget(self.media_list, 1)

        root.addLayout(self.body, 1)
        self._apply_view_layout()

        # --- 하단 버튼 ---
        btn_row = QHBoxLayout()
        btn_row.setSpacing(6)
        reset_btn = QPushButton("자동 매칭 (파일명 순)")
        reset_btn.setToolTip("순서대로 자막 1↔미디어 1, 자막 2↔미디어 2 … 로 재설정")
        reset_btn.clicked.connect(self._reset_auto)
        clear_btn = QPushButton("모두 해제")
        clear_btn.clicked.connect(self._clear_all)
        btn_row.addWidget(reset_btn)
        btn_row.addWidget(clear_btn)
        btn_row.addStretch()
        cancel_btn = QPushButton("취소")
        cancel_btn.clicked.connect(self.reject)
        ok_btn = QPushButton("확인")
        ok_btn.setObjectName("primary")
        ok_btn.clicked.connect(self._on_ok)
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(ok_btn)
        root.addLayout(btn_row)

    # ---- 보기 전환 ----
    def _apply_view_layout(self) -> None:
        """현재 보기 모드에 맞춰 두 패널을 좌우로 재배치하고 라벨/힌트를 갱신."""
        for w in (self.subtitle_panel, self.media_panel):
            self.body.removeWidget(w)
        if self._view_mode == "image":
            self.body.addWidget(self.media_panel, 2)
            self.body.addWidget(self.subtitle_panel, 3)
            self.subtitle_lbl.setText(f"자막 · {len(self.segments)}개 (클릭해서 담기)")
            self.media_lbl.setText(f"이미지 · {len(self.media_paths)}개 (선택)")
        else:
            self.body.addWidget(self.subtitle_panel, 3)
            self.body.addWidget(self.media_panel, 2)
            self.subtitle_lbl.setText(f"자막 슬롯 · {len(self.segments)}개")
            self.media_lbl.setText(f"미디어 · {len(self.media_paths)}개 (클릭해서 할당)")
        self.subtitle_panel.show()
        self.media_panel.show()
        self._update_hint()

    def _on_view_changed(self) -> None:
        self._view_mode = self.view_box.currentData()
        self._apply_view_layout()
        self._refresh_slots()
        self._refresh_media_items()
        if self._view_mode == "image":
            self.media_list.setCurrentRow(self._focused_media)

    def _update_hint(self) -> None:
        if self._view_mode == "image":
            self.hint.setText(
                "왼쪽에서 이미지를 선택한 뒤 오른쪽 자막을 클릭해 그 이미지에 담으세요. "
                "한 이미지에는 이어진(연속된) 자막만 담을 수 있고, 이미 담긴 자막을 다시 클릭하면 제외됩니다."
            )
        else:
            self.hint.setText(
                "왼쪽 자막을 선택한 뒤 오른쪽 미디어를 클릭하면 할당됩니다. "
                "같은 미디어를 여러 자막에 재사용할 수 있어요. 슬롯 우클릭으로 할당을 해제합니다."
            )
        self.hint.setStyleSheet("color: #64748b; font-size: 12px;")

    def _set_hint(self, text: str, *, warn: bool = False) -> None:
        self.hint.setText(text)
        color = "#b45309" if warn else "#64748b"
        self.hint.setStyleSheet(f"color: {color}; font-size: 12px;")

    def _refresh_media_items(self) -> None:
        """이미지 기준 보기에서 각 미디어에 담긴 자막 수를 라벨에 표시."""
        counts: dict[int, int] = {}
        if self._view_mode == "image":
            for m in self.assignments:
                if m is not None:
                    counts[m] = counts.get(m, 0) + 1
        for i in range(self.media_list.count()):
            item = self.media_list.item(i)
            name = self.media_paths[i].name
            if self._view_mode == "image":
                item.setText(f"{name}\n({counts.get(i, 0)}자막)")
            else:
                item.setText(name)

    # ---- 연속성 검사 (이미지 기준) ----
    @staticmethod
    def _first_noncontiguous(assignments: list) -> "int | None":
        """같은 이미지에 담긴 자막이 연속되지 않으면 그 미디어 인덱스를 반환."""
        from collections import defaultdict
        runs: dict[int, list[int]] = defaultdict(list)
        for slot, media in enumerate(assignments):
            if media is not None:
                runs[media].append(slot)
        for media, idxs in runs.items():
            if max(idxs) - min(idxs) + 1 != len(idxs):
                return media
        return None

    def _try_assign_image(self, slot: int, media: "int | None") -> bool:
        """이미지 기준 보기 전용: 연속성을 보장하며 슬롯 할당을 변경."""
        trial = list(self.assignments)
        trial[slot] = media
        bad = self._first_noncontiguous(trial)
        if bad is not None:
            self._set_hint(
                f"'{self.media_paths[bad].name}'에 연속되지 않은 자막이 생깁니다. "
                "한 이미지에는 이어진 자막만 담을 수 있어요.",
                warn=True,
            )
            return False
        self.assignments = trial
        self._refresh_slots()
        self._refresh_media_items()
        return True

    # ---- 썸네일 ----
    def _load_media_thumbnails(self) -> None:
        for i, path in enumerate(self.media_paths):
            item = QListWidgetItem(path.name)
            item.setIcon(self._thumb_for(path))
            tip = str(path)
            if path.suffix.lower() in VIDEO_EXTS:
                dur_us = self._video_duration(i)
                if dur_us:
                    tip += f"\n영상 길이: {dur_us / 1_000_000:.2f}s"
            item.setToolTip(tip)
            item.setData(Qt.UserRole, i)
            self.media_list.addItem(item)

    def _thumb_for(self, path: Path) -> QIcon:
        size = self.THUMB_SIZE
        if path.suffix.lower() in VIDEO_EXTS:
            # 영상은 첫 프레임을 PyAV 로 추출 (느리면 fallback)
            try:
                import av
                with av.open(str(path)) as container:
                    if container.streams.video:
                        for frame in container.decode(video=0):
                            img = frame.to_image()
                            import io
                            buf = io.BytesIO()
                            img.save(buf, format="PNG")
                            pix = QPixmap()
                            if pix.loadFromData(buf.getvalue()):
                                pix = pix.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                                return QIcon(self._badge(pix, "▶"))
                            break
            except Exception:
                pass
            return QIcon(self._placeholder("▶ video"))
        pix = QPixmap(str(path))
        if pix.isNull():
            return QIcon(self._placeholder("이미지"))
        pix = pix.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        return QIcon(pix)

    def _placeholder(self, text: str) -> QPixmap:
        size = self.THUMB_SIZE
        pix = QPixmap(size, size)
        pix.fill(QColor("#e5e7eb"))
        p = QPainter(pix)
        p.setPen(QColor("#475569"))
        p.drawText(pix.rect(), Qt.AlignCenter, text)
        p.end()
        return pix

    def _badge(self, pix: QPixmap, badge_text: str) -> QPixmap:
        """영상 썸네일 좌상단에 ▶ 배지 오버레이."""
        out = QPixmap(pix.size())
        out.fill(Qt.transparent)
        p = QPainter(out)
        p.drawPixmap(0, 0, pix)
        p.setPen(QColor("#047857"))
        font = p.font()
        font.setBold(True)
        font.setPointSize(14)
        p.setFont(font)
        p.drawText(6, 22, badge_text)
        p.end()
        return out

    # ---- 비디오 길이 (캐시) ----
    def _video_duration(self, media_idx: int) -> int:
        if media_idx in self._video_dur_cache:
            return self._video_dur_cache[media_idx]
        path = self.media_paths[media_idx]
        if path.suffix.lower() not in VIDEO_EXTS:
            self._video_dur_cache[media_idx] = 0
            return 0
        try:
            info = capcut_project._video_info(path)
            dur = int(info.get("duration_us", 0))
        except Exception:
            dur = 0
        self._video_dur_cache[media_idx] = dur
        return dur

    # ---- 슬롯 인터랙션 ----
    def _on_slot_selected(self) -> None:
        rows = self.slot_table.selectionModel().selectedRows()
        if rows:
            self._focused_slot = rows[0].row()

    def _on_media_clicked(self, item: QListWidgetItem) -> None:
        media_idx = item.data(Qt.UserRole)
        if media_idx is None:
            return
        if self._view_mode == "image":
            # 이미지 기준: 미디어 클릭은 "이 이미지를 활성화" — 담긴 자막을 강조
            self._focused_media = int(media_idx)
            self._refresh_slots()
            self._update_hint()
            return
        if not (0 <= self._focused_slot < len(self.assignments)):
            return
        self.assignments[self._focused_slot] = int(media_idx)
        next_slot = self._focused_slot + 1
        self._refresh_slot_row(self._focused_slot)
        if next_slot < len(self.segments):
            self.slot_table.selectRow(next_slot)
            self._focused_slot = next_slot

    def _on_slot_clicked(self, row: int, _col: int) -> None:
        """이미지 기준 보기에서만: 자막 클릭 → 활성 이미지에 담기/제외 토글."""
        if self._view_mode != "image":
            return
        m = self._focused_media
        if not (0 <= m < len(self.media_paths)):
            self._set_hint("먼저 왼쪽에서 이미지를 선택하세요.", warn=True)
            return
        target = None if self.assignments[row] == m else m
        if self._try_assign_image(row, target):
            self._update_hint()

    def _on_slot_context(self, pos) -> None:
        idx = self.slot_table.indexAt(pos)
        if not idx.isValid():
            return
        row = idx.row()
        menu = QMenu(self.slot_table)
        act_unassign = menu.addAction("할당 해제")
        chosen = menu.exec(self.slot_table.viewport().mapToGlobal(pos))
        if chosen == act_unassign:
            if self._view_mode == "image":
                self._try_assign_image(row, None)
            else:
                self.assignments[row] = None
                self._refresh_slot_row(row)

    def _reset_auto(self) -> None:
        for i in range(len(self.segments)):
            self.assignments[i] = i if i < len(self.media_paths) else None
        self._refresh_slots()
        self._refresh_media_items()

    def _clear_all(self) -> None:
        self.assignments = [None] * len(self.segments)
        self._refresh_slots()
        self._refresh_media_items()

    # ---- 표 갱신 ----
    def _refresh_slots(self) -> None:
        for i in range(len(self.segments)):
            self._refresh_slot_row(i)

    def _refresh_slot_row(self, i: int) -> None:
        seg = self.segments[i]
        # # 컬럼
        num_item = QTableWidgetItem(str(i + 1))
        num_item.setTextAlignment(Qt.AlignCenter)
        self.slot_table.setItem(i, 0, num_item)
        # 자막
        text = seg.text.replace("\n", " ")
        if len(text) > 80:
            text = text[:80] + "…"
        text_item = QTableWidgetItem(text)
        text_item.setToolTip(seg.text)
        self.slot_table.setItem(i, 1, text_item)
        # 길이
        dur_s = seg.duration_us / 1_000_000
        dur_item = QTableWidgetItem(f"{dur_s:.2f}s")
        dur_item.setTextAlignment(Qt.AlignCenter)
        self.slot_table.setItem(i, 2, dur_item)
        # 할당된 미디어 + 속도
        media_idx = self.assignments[i]
        if media_idx is None:
            empty_item = QTableWidgetItem("— 비어있음 —")
            empty_item.setForeground(QColor("#94a3b8"))
            self.slot_table.setItem(i, 3, empty_item)
            self.slot_table.setItem(i, 4, QTableWidgetItem(""))
        else:
            path = self.media_paths[media_idx]
            media_item = QTableWidgetItem(path.name)
            media_item.setToolTip(str(path))
            self.slot_table.setItem(i, 3, media_item)
            speed_item = self._speed_item(path, media_idx, seg.duration_us)
            self.slot_table.setItem(i, 4, speed_item)
        # 이미지 기준 보기: 활성 이미지에 담긴 자막 행을 강조
        if self._view_mode == "image" and media_idx is not None and media_idx == self._focused_media:
            for c in range(5):
                it = self.slot_table.item(i, c)
                if it is not None:
                    it.setBackground(QColor("#ecfdf5"))

    def _speed_item(self, path: Path, media_idx: int, target_dur_us: int) -> QTableWidgetItem:
        if path.suffix.lower() not in VIDEO_EXTS:
            item = QTableWidgetItem("이미지")
            item.setTextAlignment(Qt.AlignCenter)
            item.setForeground(QColor("#64748b"))
            return item
        video_dur = self._video_duration(media_idx)
        if video_dur <= 0 or target_dur_us <= 0:
            item = QTableWidgetItem("?")
            item.setTextAlignment(Qt.AlignCenter)
            return item
        speed = video_dur / target_dur_us
        if abs(speed - 1.0) < 0.02:
            label = "1.00× (그대로)"
            color = QColor("#047857")
        elif speed > 1.0:
            label = f"{speed:.2f}× 빨리"
            color = QColor("#b45309") if speed > 4 else QColor("#334155")
        else:
            label = f"{1 / speed:.2f}× 느리게"
            color = QColor("#b45309") if speed < 0.25 else QColor("#334155")
        if speed > 4 or speed < 0.25:
            label = "⚠ " + label
        item = QTableWidgetItem(label)
        item.setTextAlignment(Qt.AlignCenter)
        item.setForeground(color)
        return item

    # ---- 확정 ----
    def _on_ok(self) -> None:
        missing = [i + 1 for i, a in enumerate(self.assignments) if a is None]
        if missing:
            preview = ", ".join(str(m) for m in missing[:6])
            extra = f" 외 {len(missing) - 6}개" if len(missing) > 6 else ""
            QMessageBox.warning(
                self, "할당 미완료",
                f"미디어가 할당되지 않은 자막이 있습니다: {preview}{extra}\n\n"
                "모든 자막에 미디어를 지정해야 합니다.",
            )
            return
        self.accept()

    def get_ordered_paths(self) -> list[Path]:
        """자막 순서대로 할당된 미디어 경로 리스트."""
        return [self.media_paths[i] for i in self.assignments if i is not None]


class ProjectBuilderTab(QWidget):
    IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif",
                  ".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".flv"}

    def __init__(self):
        super().__init__()
        self.image_paths: list[Path] = []
        self.audio_path: Path | None = None
        self.output_dir: Path | None = None
        self.worker: ProjectBuilderWorker | None = None
        self.extract_worker: TranscribeWorker | None = None
        self.align_worker: LyricsAlignWorker | None = None
        self._proj_dir: Path | None = None
        self._tmp_dir = Path(tempfile.mkdtemp(prefix="capcutsrt_builder_"))
        self._extract_tmp_srt = self._tmp_dir / "extracted.srt"

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 10, 16, 8)
        layout.setSpacing(6)

        layout.addWidget(hero_header(
            "CapCut 프로젝트 만들기",
            "오디오 가사 추출 → 미디어 매칭 → CapCut 프로젝트 빌드",
            eyebrow="CAPCUT · BUILDER",
            on_refresh=self.reset,
        ))
        body = QHBoxLayout()
        body.setSpacing(6)
        left_col = QVBoxLayout()
        left_col.setSpacing(6)
        right_col = QVBoxLayout()
        right_col.setSpacing(6)
        body.addLayout(left_col, 5)
        body.addLayout(right_col, 5)
        layout.addLayout(body, 1)

        # === Step 1: 오디오 + 가사 추출/편집 ===
        ec = QWidget()
        ec.setObjectName("card"); apply_card_shadow(ec)
        el = QVBoxLayout(ec)
        el.setContentsMargins(10, 8, 10, 8)
        el.setSpacing(7)

        eh = QLabel("Step 1 · 오디오 + 가사")
        eh.setStyleSheet("color: #111827; font-size: 12px; font-weight: 700;")
        el.addWidget(eh)

        el.addLayout(self._file_row("오디오 파일", "audio_label", "오디오 선택…", self._pick_audio))

        opt_row = QHBoxLayout()
        opt_row.setSpacing(7)
        opt_row.addSpacing(100)
        opt_row.addWidget(QLabel("종류"))
        self.content_mode_box = QComboBox()
        for label, value in CONTENT_MODES:
            self.content_mode_box.addItem(label, value)
        self.content_mode_box.currentIndexChanged.connect(self._on_content_mode_changed)
        opt_row.addWidget(self.content_mode_box)
        opt_row.addSpacing(8)
        opt_row.addWidget(QLabel("모델"))
        self.lyr_model_box = QComboBox()
        self.lyr_model_box.addItems(MODELS)
        self.lyr_model_box.setCurrentText("turbo")
        opt_row.addWidget(self.lyr_model_box)
        opt_row.addSpacing(8)
        opt_row.addWidget(QLabel("언어"))
        self.lyr_lang_box = QComboBox()
        for label, _ in LANGUAGES:
            self.lyr_lang_box.addItem(label)
        self.lyr_lang_box.setCurrentIndex(0)  # 자동 감지 (영어/한국어 노래 혼용 안전)
        opt_row.addWidget(self.lyr_lang_box)
        opt_row.addStretch()
        el.addLayout(opt_row)
        self._on_content_mode_changed()

        extract_row = QHBoxLayout()
        extract_row.setSpacing(6)
        extract_row.addSpacing(100)
        self.extract_btn = QPushButton(" 오디오에서 가사 추출")
        self.extract_btn.setIcon(lucide("microphone", "#016837", 18))
        self.extract_btn.setIconSize(QSize(18, 18))
        self.extract_btn.clicked.connect(self._extract)
        self.extract_btn.setEnabled(False)
        extract_row.addWidget(self.extract_btn)
        self.load_srt_btn = QPushButton(" 기존 SRT 불러오기")
        self.load_srt_btn.setIcon(lucide("file-text", "#0f172a", 18))
        self.load_srt_btn.setIconSize(QSize(18, 18))
        self.load_srt_btn.clicked.connect(self._load_srt)
        extract_row.addWidget(self.load_srt_btn)
        self.align_lyrics_btn = QPushButton(" 가사 원문 정렬")
        self.align_lyrics_btn.setIcon(lucide("waveform", "#0f172a", 18))
        self.align_lyrics_btn.setIconSize(QSize(18, 18))
        self.align_lyrics_btn.clicked.connect(self._align_lyrics)
        self.align_lyrics_btn.setEnabled(False)
        extract_row.addWidget(self.align_lyrics_btn)
        extract_row.addStretch()
        el.addLayout(extract_row)

        self.extract_progress = QProgressBar()
        self.extract_progress.setValue(0)
        self.extract_progress.setVisible(False)
        el.addWidget(self.extract_progress)

        self.srt_editor = QTextEdit()
        self.srt_editor.setFont(QFont("Menlo, Consolas, monospace", 11))
        self.srt_editor.setPlaceholderText(
            "여기에 가사 SRT가 표시됩니다.\n\n"
            "1. 오디오를 선택하고 \"오디오에서 가사 추출\"을 누르면 자동으로 채워집니다.\n"
            "2. 직접 편집해서 자막 개수를 이미지 수와 맞출 수 있습니다.\n\n"
            "SRT 표준 형식:\n"
            "1\n00:00:00,000 --> 00:00:05,000\n첫 줄\n\n"
            "2\n00:00:05,000 --> 00:00:10,000\n둘째 줄"
        )
        self.srt_editor.setMinimumHeight(108)
        self.srt_editor.textChanged.connect(self._on_srt_edited)
        el.addWidget(self.srt_editor)
        left_col.addWidget(ec, 1)

        # === Step 2: 이미지/영상 폴더 ===
        ic = QWidget()
        ic.setObjectName("card"); apply_card_shadow(ic)
        il = QVBoxLayout(ic)
        il.setContentsMargins(10, 8, 10, 8)
        il.setSpacing(7)
        ih = QLabel("Step 2 · 이미지/영상")
        ih.setStyleSheet("color: #111827; font-size: 12px; font-weight: 700;")
        il.addWidget(ih)

        mode_row = QHBoxLayout()
        mode_row.setSpacing(7)
        mode_lbl = QLabel("매칭 모드")
        mode_lbl.setMinimumWidth(90)
        mode_row.addWidget(mode_lbl)
        self.match_mode_box = QComboBox()
        self.match_mode_box.addItem("자동 — 파일명 순으로 자막과 1:1", "auto")
        self.match_mode_box.addItem("커스텀 — 자막마다 미디어 직접 선택", "custom")
        self.match_mode_box.setToolTip(
            "커스텀 모드: 폴더 선택 후 모달이 떠서 자막마다 미디어를 직접 지정합니다.\n"
            "영상은 자막 길이에 맞춰 자동으로 속도가 조절됩니다."
        )
        mode_row.addWidget(self.match_mode_box, 1)
        il.addLayout(mode_row)

        il.addLayout(self._file_row("미디어 폴더", "img_label", "폴더 선택…", self._pick_images))
        self.match_label = QLabel("자막 0개 / 미디어 0개")
        self.match_label.setStyleSheet("color: #64748b; font-size: 12px;")
        il.addWidget(self.match_label)
        right_col.addWidget(ic)

        # === Step 3: 출력 ===
        oc = QWidget()
        oc.setObjectName("card"); apply_card_shadow(oc)
        ol = QVBoxLayout(oc)
        ol.setContentsMargins(10, 8, 10, 8)
        ol.setSpacing(7)
        oh = QLabel("Step 3 · 출력")
        oh.setStyleSheet("color: #111827; font-size: 12px; font-weight: 700;")
        ol.addWidget(oh)
        ol.addLayout(self._file_row("출력 폴더", "out_label", "폴더 선택…", self._pick_output))

        name_row = QHBoxLayout()
        name_row.setSpacing(7)
        name_lbl = QLabel("프로젝트 이름")
        name_lbl.setMinimumWidth(90)
        name_row.addWidget(name_lbl)
        self.name_input = QLineEdit()
        self.name_input.setPlaceholderText("비우면 오디오 파일명 사용")
        name_row.addWidget(self.name_input, 1)
        ol.addLayout(name_row)

        self.copy_media_box = QCheckBox(
            "미디어 복사"
        )
        self.copy_media_box.setToolTip("프로젝트 폴더에 미디어를 복사해 CapCut의 미디어 미연결 경고를 줄입니다.")
        self.copy_media_box.setChecked(False)
        ol.addWidget(self.copy_media_box)

        # 클립 효과 (키프레임 기반 — 캐시 의존 없음, 이미지·영상 동일 적용)
        effect_row = QHBoxLayout()
        effect_row.setSpacing(7)
        eff_lbl = QLabel("클립 효과")
        eff_lbl.setMinimumWidth(90)
        effect_row.addWidget(eff_lbl)
        self.effect_box = QComboBox()
        self.effect_box.addItem("없음", "none")
        self.effect_box.addItem("줌 인 (점점 확대)", "zoom_in")
        self.effect_box.addItem("줌 아웃 (점점 축소)", "zoom_out")
        self.effect_box.addItem("랜덤 줌 (컷마다 번갈아)", "random_zoom")
        self.effect_box.addItem("페이드 인", "fade_in")
        self.effect_box.addItem("페이드 아웃", "fade_out")
        self.effect_box.addItem("페이드 인+아웃", "fade_in_out")
        self.effect_box.addItem("줌 인 + 페이드 인·아웃", "zoom_in_fade")
        self.effect_box.addItem("줌 아웃 + 페이드 인·아웃", "zoom_out_fade")
        self.effect_box.addItem("✨ 다양하게 자동 섞기 (추천)", "mixed")
        effect_row.addWidget(self.effect_box, 1)
        ol.addLayout(effect_row)
        right_col.addWidget(oc)

        # === 액션 ===
        action_row = QHBoxLayout()
        self.build_btn = QPushButton(" 프로젝트 만들기")
        self.build_btn.setIcon(lucide("play", "#ffffff", 18))
        self.build_btn.setIconSize(QSize(18, 18))
        self.build_btn.setObjectName("primary")
        self.build_btn.setEnabled(False)
        self.build_btn.clicked.connect(self._build)
        action_row.addWidget(self.build_btn)
        right_col.addLayout(action_row)

        self.status = QLabel("Step 1 · 오디오 파일을 선택하세요.")
        self.status.setObjectName("status")
        self.status.setWordWrap(True)
        right_col.addWidget(self.status)

        # === 결과 ===
        self.result_card = QWidget()
        self.result_card.setObjectName("resultCard"); apply_card_shadow(self.result_card)
        rl = QVBoxLayout(self.result_card)
        rl.setContentsMargins(12, 9, 12, 9)
        rl.setSpacing(6)
        self.result_path_label = QLabel("")
        self.result_path_label.setObjectName("resultPath")
        self.result_path_label.setWordWrap(True)
        rl.addWidget(self.result_path_label)
        guide = QLabel(
            "📌 다음 단계: 위 폴더를 통째로 아래 경로 안에 옮기고 CapCut을 다시 켜세요.\n"
            f"  {capcut_project.CAPCUT_DRAFT_DIR}"
        )
        guide.setWordWrap(True)
        guide.setStyleSheet("color: #64748b; font-size: 12px;")
        rl.addWidget(guide)
        rb = QHBoxLayout()
        rb.setSpacing(6)
        self.open_proj_btn = QPushButton(" 생성된 폴더 열기")
        self.open_proj_btn.setIcon(lucide("folder-open", "#016837", 18))
        self.open_proj_btn.setIconSize(QSize(18, 18))
        self.open_proj_btn.clicked.connect(self._open_proj)
        self.open_draft_btn = QPushButton(" CapCut 드래프트 폴더 열기")
        self.open_draft_btn.setIcon(lucide("folder-open", "#0f172a", 18))
        self.open_draft_btn.setIconSize(QSize(18, 18))
        self.open_draft_btn.clicked.connect(self._open_draft_dir)
        rb.addWidget(self.open_proj_btn)
        rb.addWidget(self.open_draft_btn)
        rb.addStretch()
        rl.addLayout(rb)
        self.result_card.setVisible(False)
        right_col.addWidget(self.result_card)
        right_col.addStretch(1)

    # -------- 입력 row 헬퍼 --------
    def _file_row(self, label_text: str, attr_name: str, btn_text: str, slot) -> QHBoxLayout:
        h = QHBoxLayout()
        h.setSpacing(7)
        lbl_title = QLabel(label_text)
        lbl_title.setMinimumWidth(90)
        h.addWidget(lbl_title)
        value_lbl = QLabel("선택 안 됨")
        value_lbl.setStyleSheet("color: #64748b; font-size: 12px;")
        setattr(self, attr_name, value_lbl)
        h.addWidget(value_lbl, 1)
        btn = QPushButton(btn_text)
        btn.clicked.connect(slot)
        h.addWidget(btn)
        return h

    # -------- 입력 picker --------
    def _pick_images(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "이미지/영상 폴더 선택")
        if not d:
            return
        folder = Path(d)
        # 자연 정렬: 1, 2, 3, ..., 10, 11, ... (사전식 1, 10, 11, ..., 2, 20 방지)
        import re

        def natural_key(p: Path) -> list:
            parts = re.split(r"(\d+)", p.name)
            return [int(s) if s.isdigit() else s.lower() for s in parts]

        imgs = sorted(
            (p for p in folder.iterdir() if p.suffix.lower() in self.IMAGE_EXTS),
            key=natural_key,
        )
        if not imgs:
            QMessageBox.warning(self, "미디어 없음", f"{folder}에 이미지/영상 파일이 없습니다.")
            return

        mode = self.match_mode_box.currentData()
        if mode == "custom":
            # 커스텀 모드: 자막이 먼저 로드되어 있어야 함
            text = self.srt_editor.toPlainText()
            try:
                segments = capcut_project.parse_srt_text(text)
            except Exception:
                segments = []
            if not segments:
                QMessageBox.warning(
                    self, "자막 필요",
                    "커스텀 매칭은 자막이 먼저 로드되어야 합니다.\n"
                    "Step 1에서 가사를 추출하거나 SRT를 불러오세요.",
                )
                return
            dlg = CustomMatchingDialog(self, imgs, segments)
            if dlg.exec() != QDialog.Accepted:
                return
            ordered = dlg.get_ordered_paths()
            if not ordered:
                return
            self.image_paths = ordered
            self.img_label.setText(f"{folder.name}/ — {len(ordered)}개 (커스텀)")
        else:
            self.image_paths = imgs
            self.img_label.setText(f"{folder.name}/ — {len(imgs)}개")
        self._refresh_state()

    def _pick_audio(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "오디오 파일 선택", "",
            "오디오 (*.mp3 *.wav *.m4a *.flac *.aac *.ogg *.opus)",
        )
        if path:
            self.audio_path = Path(path)
            self.audio_label.setText(self.audio_path.name)
            self._refresh_state()

    def _pick_output(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "출력 폴더 선택")
        if d:
            self.output_dir = Path(d)
            self.out_label.setText(str(self.output_dir))
            self._refresh_state()

    def _on_content_mode_changed(self) -> None:
        if self.content_mode_box.currentData() == "music":
            self.lyr_model_box.setCurrentText("large-v3")
        else:
            self.lyr_model_box.setCurrentText("turbo")

    def _load_srt(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "SRT 파일 선택", "", "SRT 자막 (*.srt)")
        if path:
            try:
                txt = Path(path).read_text(encoding="utf-8-sig")
            except UnicodeDecodeError:
                txt = Path(path).read_text(encoding="utf-8", errors="replace")
            self.srt_editor.setPlainText(txt)
            self.status.setText(f"SRT 불러옴: {Path(path).name}")

    # -------- 가사 추출 --------
    def _extract(self) -> None:
        if not self.audio_path:
            return
        # TranscribeWorker는 파일에 SRT를 저장. 빌더는 그 파일을 읽어 텍스트박스에 채움.
        model = self.lyr_model_box.currentText()
        lang = LANGUAGES[self.lyr_lang_box.currentIndex()][1]
        self.extract_worker = TranscribeWorker(
            self.audio_path, self._extract_tmp_srt, model, lang,
            filter_hallucinations=True,
        )
        self.extract_worker.progress.connect(self._on_extract_progress)
        self.extract_worker.segment.connect(self._on_extract_segment)
        self.extract_worker.done.connect(self._on_extract_done)
        self.extract_worker.failed.connect(self._on_extract_failed)
        self.srt_editor.clear()
        self._extract_segments: list[tuple[str, str, str]] = []
        self.extract_progress.setValue(0)
        self.extract_progress.setVisible(True)
        self.extract_btn.setEnabled(False)
        self.build_btn.setEnabled(False)
        self.status.setText(f"가사 추출 중 (모델: {model})…")
        self.extract_worker.start()

    def _align_lyrics(self) -> None:
        if not self.audio_path:
            return
        dlg = LyricsAlignDialog(self)
        if dlg.exec() != QDialog.Accepted:
            return
        lyrics = dlg.lyrics_text()
        self.align_worker = LyricsAlignWorker(self.audio_path, lyrics)
        self.align_worker.progress.connect(self.status.setText)
        self.align_worker.done.connect(self._on_align_done)
        self.align_worker.failed.connect(self._on_align_failed)
        self.extract_btn.setEnabled(False)
        self.align_lyrics_btn.setEnabled(False)
        self.build_btn.setEnabled(False)
        self.extract_progress.setVisible(True)
        self.extract_progress.setRange(0, 0)
        self.status.setText("가사 원문 정렬 준비 중…")
        self.align_worker.start()

    def _on_align_done(self, srt_text: str) -> None:
        self.extract_progress.setRange(0, 100)
        self.extract_progress.setValue(100)
        self.extract_progress.setVisible(False)
        self.extract_btn.setEnabled(True)
        self.align_lyrics_btn.setEnabled(True)
        self.srt_editor.setPlainText(srt_text)
        self.status.setText("가사 원문 정렬 완료")
        self._refresh_state()

    def _on_align_failed(self, msg: str) -> None:
        self.extract_progress.setRange(0, 100)
        self.extract_progress.setVisible(False)
        self.extract_btn.setEnabled(True)
        self.align_lyrics_btn.setEnabled(self.audio_path is not None)
        self.status.setText(f"정렬 실패 · {msg.splitlines()[0] if msg else ''}")
        QMessageBox.critical(self, "가사 원문 정렬 실패", msg)
        self._refresh_state()

    def _on_extract_progress(self, pct: int, msg: str) -> None:
        self.extract_progress.setValue(pct)
        self.status.setText(msg)

    def _on_extract_segment(self, start: str, end: str, text: str) -> None:
        # TranscribeWorker는 환각 제거된 세그먼트도 "[환각 제거] ..." 텍스트로 emit함 → 무시
        if text.startswith("[환각 제거]"):
            return
        self._extract_segments.append((start, end, text))

    def _on_extract_done(self, srt_path: str) -> None:
        self.extract_progress.setVisible(False)
        self.extract_btn.setEnabled(True)
        # 저장된 SRT 파일을 그대로 텍스트박스에 채움 (TranscribeWorker가 표준 형식으로 저장)
        try:
            txt = Path(srt_path).read_text(encoding="utf-8")
            self.srt_editor.setPlainText(txt)
        except OSError as e:
            self.status.setText(f"❌ SRT 읽기 실패: {e}")
            return
        n = len(self._extract_segments)
        self.status.setText(f"✅ 가사 추출 완료 · {n}개 자막")
        self._refresh_state()

    def _on_extract_failed(self, msg: str) -> None:
        self.extract_progress.setVisible(False)
        self.extract_btn.setEnabled(True)
        self.status.setText(f"❌ 추출 실패 · {msg}")
        QMessageBox.critical(self, "가사 추출 실패", msg)
        self._refresh_state()

    # -------- 상태 동기화 --------
    def _on_srt_edited(self) -> None:
        self._refresh_state()

    def _parse_srt_editor(self) -> tuple[int, list[str]]:
        # 빌드시 쓰는 parse_srt_text와 동일 로직으로 카운트해야 라벨과 빌드 결과가 일치한다.
        # 단순 "-->" 줄 카운트는 본문 비거나 블록 잘림 같은 케이스를 못 잡아서 빌드시 ValueError 났음.
        text = self.srt_editor.toPlainText()
        debug: list[str] = []
        segs = capcut_project.parse_srt_text(text, debug=debug)
        return len(segs), debug

    def _refresh_state(self) -> None:
        n_srt, srt_debug = self._parse_srt_editor()
        n_img = len(self.image_paths)
        if n_srt == 0 and n_img == 0:
            self.match_label.setText("자막 0개 / 미디어 0개")
            self.match_label.setStyleSheet("color: #64748b; font-size: 12px;")
            self.match_label.setToolTip("")
        elif n_srt == n_img and n_srt > 0:
            self.match_label.setText(f"✅ 자막 {n_srt}개 / 미디어 {n_img}개 — 매칭 OK")
            self.match_label.setStyleSheet("color: #047857; font-size: 12px; font-weight: 700;")
            self.match_label.setToolTip("")
        else:
            diff = n_srt - n_img
            note = (f"자막이 {abs(diff)}개 더 많음 — 합치거나 지우세요"
                    if diff > 0 else f"미디어가 {abs(diff)}개 더 많음 — 자막을 쪼개거나 미디어를 줄이세요")
            label_text = f"⚠️ 자막 {n_srt}개 / 미디어 {n_img}개 — {note}"
            if srt_debug:
                shown = srt_debug[:3]
                label_text += "\n  ↳ " + "\n  ↳ ".join(shown)
                if len(srt_debug) > 3:
                    label_text += f"\n  ↳ … 외 {len(srt_debug) - 3}건 (마우스 올려 전체보기)"
                self.match_label.setToolTip("\n".join(srt_debug))
            else:
                self.match_label.setToolTip("")
            self.match_label.setText(label_text)
            self.match_label.setStyleSheet("color: #b45309; font-size: 12px;")

        self.extract_btn.setEnabled(self.audio_path is not None)
        self.align_lyrics_btn.setEnabled(self.audio_path is not None)
        ready = (n_srt > 0 and n_srt == n_img and self.audio_path and self.output_dir)
        self.build_btn.setEnabled(bool(ready))

        if not self.audio_path:
            self.status.setText("Step 1 · 오디오 파일을 선택하세요.")
        elif n_srt == 0:
            self.status.setText("Step 1 · 가사를 추출하거나 SRT를 불러오세요.")
        elif not self.image_paths:
            self.status.setText(f"Step 2 · 이미지/영상 {n_srt}개가 든 폴더를 선택하세요. (자막 {n_srt}개와 1:1 매칭)")
        elif n_srt != n_img:
            diff = n_srt - n_img
            hint = (f"자막을 {diff}개 줄이거나 미디어를 {diff}개 추가"
                    if diff > 0 else f"자막을 {-diff}개 늘리거나 미디어를 {-diff}개 빼기")
            self.status.setText(f"⚠️ 자막({n_srt}) ≠ 이미지({n_img}) · {hint}")
        elif not self.output_dir:
            self.status.setText("Step 3 · 출력 폴더를 선택하세요.")
        else:
            self.status.setText(f"준비 완료 · 자막/이미지 {n_srt}개 매칭")

    # -------- 초기화 --------
    def reset(self) -> None:
        """헤더 새로고침: 입력 + 설정까지 탭을 처음 상태로 되돌림."""
        if (self.worker and self.worker.isRunning()) or \
                (self.extract_worker and self.extract_worker.isRunning()) or \
                (self.align_worker and self.align_worker.isRunning()):
            QMessageBox.information(self, "작업 중", "작업이 진행 중입니다. 먼저 끝내거나 중지하세요.")
            return
        self.image_paths = []
        self.audio_path = None
        self.output_dir = None
        self._proj_dir = None
        self.audio_label.setText("선택 안 됨")
        self.img_label.setText("선택 안 됨")
        self.out_label.setText("선택 안 됨")
        self.name_input.clear()
        self.match_mode_box.setCurrentIndex(0)
        self.copy_media_box.setChecked(False)
        self.effect_box.setCurrentIndex(0)
        self.content_mode_box.setCurrentIndex(0)
        self.lyr_model_box.setCurrentText("turbo")
        self.lyr_lang_box.setCurrentIndex(0)
        self.extract_progress.setValue(0)
        self.extract_progress.setRange(0, 100)
        self.extract_progress.setVisible(False)
        self.result_card.setVisible(False)
        self.srt_editor.clear()
        self._refresh_state()

    # -------- 빌드 --------
    def _build(self) -> None:
        srt_text = self.srt_editor.toPlainText().strip()
        if not srt_text:
            QMessageBox.warning(self, "자막 없음", "자막이 비어있습니다.")
            return
        # 텍스트박스 내용을 임시 SRT 파일에 저장 (build_project가 파일 경로를 받음)
        srt_for_build = self._tmp_dir / "for_build.srt"
        srt_for_build.write_text(srt_text + "\n", encoding="utf-8")

        name = self.name_input.text().strip() or self.audio_path.stem

        # 미디어 복사 옵션 처리: 사용 폴더 안 Resources/로 미리 복사하고 그 경로로 빌드
        if self.copy_media_box.isChecked():
            # 빌더가 끝나기 전에 미리 복사하지 않고, Resources/는 build_project가 만듦.
            # 여기선 image/audio 경로를 출력폴더 하위로 복사 후 그 경로 사용.
            staging = self.output_dir / f"{name.replace(' ', '_')}__staging"
            staging.mkdir(parents=True, exist_ok=True)
            staged_images = []
            for img in self.image_paths:
                dst = staging / img.name
                if not dst.exists():
                    import shutil as _sh
                    _sh.copy2(img, dst)
                staged_images.append(dst)
            staged_audio = staging / self.audio_path.name
            if not staged_audio.exists():
                import shutil as _sh
                _sh.copy2(self.audio_path, staged_audio)
            images_for_build = [str(p) for p in staged_images]
            audio_for_build = str(staged_audio)
        else:
            images_for_build = [str(p) for p in self.image_paths]
            audio_for_build = str(self.audio_path)

        clip_effect = self.effect_box.currentData()
        self.worker = ProjectBuilderWorker(
            str(srt_for_build), images_for_build, audio_for_build,
            str(self.output_dir), name,
            clip_effect=clip_effect,
        )
        self.worker.progress.connect(self.status.setText)
        self.worker.done.connect(self._on_build_done)
        self.worker.failed.connect(self._on_build_failed)
        self.build_btn.setEnabled(False)
        self.result_card.setVisible(False)
        self.status.setText("빌드 중…")
        self.worker.start()

    def _on_build_done(self, path: str) -> None:
        self._proj_dir = Path(path)
        self.build_btn.setEnabled(True)
        self.status.setText("✅ 프로젝트 생성 완료")
        self.result_path_label.setText(f"생성됨 · {path}")
        self.result_card.setVisible(True)

    def _on_build_failed(self, msg: str) -> None:
        self.build_btn.setEnabled(True)
        self.status.setText(f"❌ 실패 · {msg}")
        QMessageBox.critical(self, "빌드 실패", msg)

    def _open_proj(self) -> None:
        if self._proj_dir and self._proj_dir.exists():
            reveal_in_file_manager(self._proj_dir)

    def _open_draft_dir(self) -> None:
        d = capcut_project.CAPCUT_DRAFT_DIR
        if d.exists():
            if sys.platform == "darwin":
                subprocess.run(["open", str(d)], check=False)
            elif sys.platform.startswith("win"):
                os.startfile(str(d))  # type: ignore[attr-defined]
            else:
                subprocess.run(["xdg-open", str(d)], check=False)
        else:
            QMessageBox.warning(self, "경로 없음", f"CapCut 폴더가 없습니다:\n{d}")


class VideoRenderWorker(QThread):
    progress = Signal(int, str)
    done = Signal(str)
    failed = Signal(str)

    def __init__(self, cfg: "video_render.RenderConfig"):
        super().__init__()
        self.cfg = cfg
        self._cancel = False

    def cancel(self) -> None:
        self._cancel = True

    def run(self) -> None:
        try:
            def cb(pct: int, msg: str) -> None:
                self.progress.emit(pct, msg)
            out = video_render.render_video(
                self.cfg, progress_cb=cb, is_cancelled=lambda: self._cancel,
            )
            self.done.emit(str(out))
        except Exception as e:  # noqa: BLE001
            self.failed.emit(f"{type(e).__name__}: {e}")


def _resolve_font_dir() -> Path:
    """번들 폰트 폴더 경로.

    - PyInstaller로 묶이면 datas로 포함된 _MEIPASS/fonts 를 사용.
    - 소스 실행이면 이 파일 옆 fonts/ (프로젝트 폴더) 를 사용.
    """
    if getattr(sys, "frozen", False):
        base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
        return base / "fonts"
    return Path(__file__).resolve().parent / "fonts"


class VideoRenderTab(QWidget):
    """탭3: 자막 + 음악 + 이미지 → mp4 직접 렌더 (캡컷 없이)."""

    IMAGE_EXTS = ProjectBuilderTab.IMAGE_EXTS
    # 폰트 폴더: 여기 안의 .ttf/.otf/.ttc 파일이 드롭다운 옵션으로 노출됨.
    # 소스 실행은 프로젝트 fonts/, 빌드(.app/.exe)는 번들된 fonts/ 를 자동으로 가리킴.
    FONT_DIR = _resolve_font_dir()
    FONT_EXTS = {".ttf", ".otf", ".ttc"}

    WAVEFORM_LABELS = [
        ("없음", "none"),
        ("막대", "bars"),
        ("원형", "circular"),
        ("파형", "wave"),
        ("미러", "mirror"),
    ]
    CLIP_ANIM_LABELS = [
        ("없음", "none"),
        ("줌 인", "zoom_in"),
        ("줌 아웃", "zoom_out"),
        ("랜덤 줌", "random_zoom"),
        ("페이드 인", "fade_in"),
        ("페이드 아웃", "fade_out"),
        ("페이드 인 + 아웃", "fade_in_out"),
        ("줌 인 + 페이드", "zoom_in_fade"),
        ("줌 아웃 + 페이드", "zoom_out_fade"),
        ("켄 번스", "ken_burns"),
        ("자동 섞기", "mixed"),
    ]
    SCENE_TRANS_LABELS = [
        ("컷", "cut"),
        ("디졸브", "dissolve"),
        ("페이드", "fade"),
        ("슬라이드", "slide_left"),
    ]
    LAYOUT_LABELS = [
        ("중앙 / 파형 하단", "lyrics_center_wave_bottom"),
        ("하단 / 파형 상단", "lyrics_bottom_wave_top"),
        ("하단 / 파형 하단", "lyrics_bottom_wave_bottom"),
    ]
    SLIDE_LABELS = [
        ("위", "up"),
        ("페이드", "fade"),
        ("왼쪽", "left"),
    ]
    RESOLUTION_LABELS = [
        ("1920 x 1080", (1920, 1080)),
        ("1280 x 720", (1280, 720)),
        ("1080 x 1920", (1080, 1920)),
    ]

    def __init__(self):
        super().__init__()
        self.image_paths: list[Path] = []
        self.audio_path: Path | None = None
        self.output_path: Path | None = None
        self.worker: VideoRenderWorker | None = None
        self.extract_worker: TranscribeWorker | None = None
        self.align_worker: LyricsAlignWorker | None = None
        self._tmp_dir = Path(tempfile.mkdtemp(prefix="capcutsrt_render_"))
        self._extract_tmp_srt = self._tmp_dir / "extracted.srt"
        self._result_path: Path | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 10, 16, 8)
        layout.setSpacing(6)

        layout.addWidget(hero_header(
            "영상 렌더 (mp4)",
            "오디오 + 자막 + 이미지 → 캡컷 없이 바로 mp4로 출력",
            eyebrow="DIRECT · RENDER",
            on_refresh=self.reset,
        ))
        body = QHBoxLayout()
        body.setSpacing(12)
        left_col = QVBoxLayout()
        left_col.setSpacing(6)
        right_col = QVBoxLayout()
        right_col.setSpacing(6)
        body.addLayout(left_col, 5)
        body.addLayout(right_col, 5)
        layout.addLayout(body, 1)

        # === Step 1 · 오디오 + 가사 ===
        ec = QWidget()
        ec.setObjectName("card"); apply_card_shadow(ec)
        el = QVBoxLayout(ec)
        el.setContentsMargins(10, 8, 10, 8)
        el.setSpacing(7)
        eh = QLabel("Step 1 · 오디오 + 가사")
        eh.setStyleSheet("color: #111827; font-size: 12px; font-weight: 700;")
        el.addWidget(eh)
        el.addLayout(self._file_row("오디오 파일", "audio_label", "오디오 선택…", self._pick_audio))

        opt_row = QHBoxLayout()
        opt_row.setSpacing(7)
        opt_row.addSpacing(100)
        opt_row.addWidget(QLabel("종류"))
        self.content_mode_box = QComboBox()
        for label, value in CONTENT_MODES:
            self.content_mode_box.addItem(label, value)
        self.content_mode_box.currentIndexChanged.connect(self._on_content_mode_changed)
        opt_row.addWidget(self.content_mode_box)
        opt_row.addSpacing(8)
        opt_row.addWidget(QLabel("모델"))
        self.lyr_model_box = QComboBox()
        self.lyr_model_box.addItems(MODELS)
        self.lyr_model_box.setCurrentText("turbo")
        opt_row.addWidget(self.lyr_model_box)
        opt_row.addSpacing(8)
        opt_row.addWidget(QLabel("언어"))
        self.lyr_lang_box = QComboBox()
        for label, _ in LANGUAGES:
            self.lyr_lang_box.addItem(label)
        self.lyr_lang_box.setCurrentIndex(0)
        opt_row.addWidget(self.lyr_lang_box)
        opt_row.addStretch()
        el.addLayout(opt_row)
        self._on_content_mode_changed()

        extract_row = QHBoxLayout()
        extract_row.setSpacing(6)
        extract_row.addSpacing(100)
        self.extract_btn = QPushButton(" 오디오에서 가사 추출")
        self.extract_btn.setIcon(lucide("microphone", "#016837", 18))
        self.extract_btn.setIconSize(QSize(18, 18))
        self.extract_btn.clicked.connect(self._extract)
        self.extract_btn.setEnabled(False)
        extract_row.addWidget(self.extract_btn)
        self.load_srt_btn = QPushButton(" 기존 SRT 불러오기")
        self.load_srt_btn.setIcon(lucide("file-text", "#0f172a", 18))
        self.load_srt_btn.setIconSize(QSize(18, 18))
        self.load_srt_btn.clicked.connect(self._load_srt)
        extract_row.addWidget(self.load_srt_btn)
        self.align_lyrics_btn = QPushButton(" 가사 원문 정렬")
        self.align_lyrics_btn.setIcon(lucide("waveform", "#0f172a", 18))
        self.align_lyrics_btn.setIconSize(QSize(18, 18))
        self.align_lyrics_btn.clicked.connect(self._align_lyrics)
        self.align_lyrics_btn.setEnabled(False)
        extract_row.addWidget(self.align_lyrics_btn)
        extract_row.addStretch()
        el.addLayout(extract_row)

        self.extract_progress = QProgressBar()
        self.extract_progress.setValue(0)
        self.extract_progress.setVisible(False)
        el.addWidget(self.extract_progress)

        self.srt_editor = QTextEdit()
        self.srt_editor.setFont(QFont("Menlo, Consolas, monospace", 11))
        self.srt_editor.setPlaceholderText(
            "여기에 가사 SRT가 표시됩니다.\n자막 개수 = 이미지 개수가 되어야 렌더 가능."
        )
        self.srt_editor.setMinimumHeight(84)
        self.srt_editor.textChanged.connect(self._refresh_state)
        el.addWidget(self.srt_editor)
        left_col.addWidget(ec, 1)

        # === Step 2 · 이미지 폴더 ===
        ic = QWidget()
        ic.setObjectName("card"); apply_card_shadow(ic)
        il = QVBoxLayout(ic)
        il.setContentsMargins(10, 8, 10, 8)
        il.setSpacing(7)
        ih = QLabel("Step 2 · 이미지/영상")
        ih.setStyleSheet("color: #111827; font-size: 12px; font-weight: 700;")
        il.addWidget(ih)

        mode_row = QHBoxLayout()
        mode_row.setSpacing(7)
        mode_lbl = QLabel("매칭 모드")
        mode_lbl.setMinimumWidth(90)
        mode_row.addWidget(mode_lbl)
        self.match_mode_box = QComboBox()
        self.match_mode_box.addItem("자동 — 파일명 순으로 자막과 1:1", "auto")
        self.match_mode_box.addItem("커스텀 — 자막마다 미디어 직접 선택", "custom")
        self.match_mode_box.setToolTip(
            "커스텀 모드: 폴더 선택 후 모달이 떠서 자막마다 미디어를 직접 지정합니다.\n"
            "영상은 자막 길이에 맞춰 자동으로 속도가 조절됩니다."
        )
        mode_row.addWidget(self.match_mode_box, 1)
        il.addLayout(mode_row)

        il.addLayout(self._file_row("미디어 폴더", "img_label", "폴더 선택…", self._pick_images))
        self.match_label = QLabel("자막 0개 / 미디어 0개")
        self.match_label.setStyleSheet("color: #64748b; font-size: 12px;")
        il.addWidget(self.match_label)
        right_col.addWidget(ic)

        # === Step 3 · 스타일 ===
        sc = QWidget()
        sc.setObjectName("card"); apply_card_shadow(sc)
        sl = QVBoxLayout(sc)
        sl.setContentsMargins(10, 8, 10, 8)
        sl.setSpacing(6)
        sh = QLabel("Step 3 · 스타일")
        sh.setStyleSheet("color: #111827; font-size: 12px; font-weight: 700;")
        sl.addWidget(sh)

        # 폰트 — 가족 선택 + 현재 가사 / 대기 가사 각각 굵기 & 크기
        self.font_families: list[font_utils.FontFamily] = font_utils.scan_font_families(self.FONT_DIR)

        family_row = QHBoxLayout()
        family_row.setSpacing(6)
        f_lbl = QLabel("폰트 가족")
        f_lbl.setMinimumWidth(88)
        family_row.addWidget(f_lbl)
        self.family_box = QComboBox()
        self.family_box.addItem("(시스템 기본)", -1)
        for idx, fam in enumerate(self.font_families):
            self.family_box.addItem(fam.display_name, idx)
        self.family_box.currentIndexChanged.connect(self._on_family_changed)
        family_row.addWidget(self.family_box, 1)
        sl.addLayout(family_row)

        # 현재 가사 — 굵기 + 크기
        cur_row = QHBoxLayout()
        cur_row.setSpacing(6)
        cur_lbl = QLabel("현재 가사")
        cur_lbl.setMinimumWidth(88)
        cur_row.addWidget(cur_lbl)
        self.cur_weight_box = QComboBox()
        self.cur_weight_box.setMinimumWidth(112)
        cur_row.addWidget(self.cur_weight_box, 1)
        cur_row.addWidget(QLabel("크기"))
        self.cur_size_box = QSpinBox()
        self.cur_size_box.setRange(20, 200)
        self.cur_size_box.setValue(64)
        self.cur_size_box.setSuffix(" px")
        cur_row.addWidget(self.cur_size_box)
        sl.addLayout(cur_row)

        # 대기 가사 — 굵기 + 크기
        q_row = QHBoxLayout()
        q_row.setSpacing(6)
        q_lbl = QLabel("대기 가사")
        q_lbl.setMinimumWidth(88)
        q_row.addWidget(q_lbl)
        self.q_weight_box = QComboBox()
        self.q_weight_box.setMinimumWidth(112)
        q_row.addWidget(self.q_weight_box, 1)
        q_row.addWidget(QLabel("크기"))
        self.q_size_box = QSpinBox()
        self.q_size_box.setRange(20, 200)
        self.q_size_box.setValue(44)
        self.q_size_box.setSuffix(" px")
        q_row.addWidget(self.q_size_box)
        sl.addLayout(q_row)

        # 가족 콤보 초기 상태에 맞춰 weight 콤보 채우기
        self._on_family_changed(self.family_box.currentIndex())

        if not self.font_families:
            hint = QLabel("폰트 폴더 없음")
            hint.setToolTip(str(self.FONT_DIR))
            hint.setStyleSheet("color: #b91c1c; font-size: 11px;")
            sl.addWidget(hint)

        # 웨이브폼 / 레이아웃 / 슬라이드 방향
        style_row1 = QHBoxLayout()
        style_row1.setSpacing(6)
        wl = QLabel("웨이브폼")
        wl.setMinimumWidth(88)
        style_row1.addWidget(wl)
        self.waveform_box = QComboBox()
        for label, key in self.WAVEFORM_LABELS:
            self.waveform_box.addItem(label, key)
        style_row1.addWidget(self.waveform_box, 1)
        sl.addLayout(style_row1)

        style_row2 = QHBoxLayout()
        style_row2.setSpacing(6)
        ll = QLabel("레이아웃")
        ll.setMinimumWidth(88)
        style_row2.addWidget(ll)
        self.layout_box = QComboBox()
        for label, key in self.LAYOUT_LABELS:
            self.layout_box.addItem(label, key)
        style_row2.addWidget(self.layout_box, 1)
        sl.addLayout(style_row2)

        style_row3 = QHBoxLayout()
        style_row3.setSpacing(6)
        sd_l = QLabel("자막 전환")
        sd_l.setMinimumWidth(88)
        style_row3.addWidget(sd_l)
        self.slide_box = QComboBox()
        for label, key in self.SLIDE_LABELS:
            self.slide_box.addItem(label, key)
        style_row3.addWidget(self.slide_box, 1)
        sl.addLayout(style_row3)

        style_row4 = QHBoxLayout()
        style_row4.setSpacing(6)
        res_l = QLabel("해상도")
        res_l.setMinimumWidth(88)
        style_row4.addWidget(res_l)
        self.resolution_box = QComboBox()
        for label, val in self.RESOLUTION_LABELS:
            self.resolution_box.addItem(label, val)
        style_row4.addWidget(self.resolution_box, 1)
        sl.addLayout(style_row4)

        # 이미지 애니메이션 (클립 한 장 안에서)
        anim_row = QHBoxLayout()
        anim_row.setSpacing(6)
        anim_l = QLabel("이미지 애니메이션")
        anim_l.setText("이미지 효과")
        anim_l.setMinimumWidth(88)
        anim_row.addWidget(anim_l)
        self.clip_anim_box = QComboBox()
        for label, key in self.CLIP_ANIM_LABELS:
            self.clip_anim_box.addItem(label, key)
        # 기본을 mixed로 — 정적인 이미지가 살짝씩 움직이게
        self.clip_anim_box.setCurrentIndex(len(self.CLIP_ANIM_LABELS) - 1)
        anim_row.addWidget(self.clip_anim_box, 1)
        sl.addLayout(anim_row)

        # 장면 전환 (인접 이미지 사이)
        trans_row = QHBoxLayout()
        trans_row.setSpacing(6)
        trans_l = QLabel("장면 전환")
        trans_l.setMinimumWidth(88)
        trans_row.addWidget(trans_l)
        self.scene_trans_box = QComboBox()
        for label, key in self.SCENE_TRANS_LABELS:
            self.scene_trans_box.addItem(label, key)
        # 기본을 dissolve로
        self.scene_trans_box.setCurrentIndex(1)
        trans_row.addWidget(self.scene_trans_box, 1)
        sl.addLayout(trans_row)

        beat_row = QHBoxLayout()
        beat_row.addSpacing(88)
        self.beat_box = QCheckBox("비트 동기화")
        self.beat_box.setToolTip("librosa로 박자를 감지해 웨이브폼 반응을 강화합니다.")
        self.beat_box.setChecked(True)
        beat_row.addWidget(self.beat_box)
        sl.addLayout(beat_row)
        right_col.addWidget(sc)

        # === Step 4 · 출력 ===
        oc = QWidget()
        oc.setObjectName("card"); apply_card_shadow(oc)
        ol = QVBoxLayout(oc)
        ol.setContentsMargins(10, 8, 10, 8)
        ol.setSpacing(7)
        oh = QLabel("Step 4 · 출력")
        oh.setStyleSheet("color: #111827; font-size: 12px; font-weight: 700;")
        ol.addWidget(oh)
        ol.addLayout(self._file_row("출력 mp4", "out_label", "저장 위치…", self._pick_output))
        right_col.addWidget(oc)

        # === 액션 ===
        action_row = QHBoxLayout()
        self.render_btn = QPushButton(" 영상 렌더 시작")
        self.render_btn.setIcon(lucide("play", "#ffffff", 18))
        self.render_btn.setIconSize(QSize(18, 18))
        self.render_btn.setObjectName("primary")
        self.render_btn.setEnabled(False)
        self.render_btn.clicked.connect(self._render)
        action_row.addWidget(self.render_btn, 3)
        self.cancel_btn = QPushButton(" 중지")
        self.cancel_btn.setIcon(lucide("stop", "#0f172a", 18))
        self.cancel_btn.setIconSize(QSize(18, 18))
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self._cancel)
        action_row.addWidget(self.cancel_btn, 1)
        right_col.addLayout(action_row)

        self.render_progress = QProgressBar()
        self.render_progress.setValue(0)
        right_col.addWidget(self.render_progress)

        self.status = QLabel("Step 1 · 오디오 파일을 선택하세요.")
        self.status.setObjectName("status")
        self.status.setWordWrap(True)
        right_col.addWidget(self.status)

        # === 결과 ===
        self.result_card = QWidget()
        self.result_card.setObjectName("resultCard"); apply_card_shadow(self.result_card)
        rl = QVBoxLayout(self.result_card)
        rl.setContentsMargins(12, 9, 12, 9)
        rl.setSpacing(6)
        self.result_path_label = QLabel("")
        self.result_path_label.setObjectName("resultPath")
        self.result_path_label.setWordWrap(True)
        rl.addWidget(self.result_path_label)
        rb = QHBoxLayout()
        rb.setSpacing(6)
        self.open_video_btn = QPushButton(" 영상 열기")
        self.open_video_btn.setIcon(lucide("play", "#016837", 18))
        self.open_video_btn.setIconSize(QSize(18, 18))
        self.open_video_btn.clicked.connect(self._open_result)
        self.open_folder_btn2 = QPushButton(" 저장 폴더 열기")
        self.open_folder_btn2.setIcon(lucide("folder-open", "#0f172a", 18))
        self.open_folder_btn2.setIconSize(QSize(18, 18))
        self.open_folder_btn2.clicked.connect(self._open_result_folder)
        rb.addWidget(self.open_video_btn)
        rb.addWidget(self.open_folder_btn2)
        rb.addStretch()
        rl.addLayout(rb)
        self.result_card.setVisible(False)
        right_col.addWidget(self.result_card)
        right_col.addStretch(1)

    def _file_row(self, label_text: str, attr_name: str, btn_text: str, slot) -> QHBoxLayout:
        h = QHBoxLayout()
        h.setSpacing(7)
        lbl_title = QLabel(label_text)
        lbl_title.setMinimumWidth(90)
        h.addWidget(lbl_title)
        value_lbl = QLabel("선택 안 됨")
        value_lbl.setStyleSheet("color: #64748b; font-size: 12px;")
        setattr(self, attr_name, value_lbl)
        h.addWidget(value_lbl, 1)
        btn = QPushButton(btn_text)
        btn.clicked.connect(slot)
        h.addWidget(btn)
        return h

    def _pick_audio(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "오디오 파일 선택", "",
            "오디오 (*.mp3 *.wav *.m4a *.flac *.aac *.ogg *.opus)",
        )
        if path:
            self.audio_path = Path(path)
            self.audio_label.setText(self.audio_path.name)
            self._refresh_state()

    def _pick_images(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "이미지/영상 폴더 선택")
        if not d:
            return
        folder = Path(d)
        import re

        def natural_key(p: Path) -> list:
            parts = re.split(r"(\d+)", p.name)
            return [int(s) if s.isdigit() else s.lower() for s in parts]

        imgs = sorted(
            (p for p in folder.iterdir() if p.suffix.lower() in self.IMAGE_EXTS),
            key=natural_key,
        )
        if not imgs:
            QMessageBox.warning(self, "미디어 없음", f"{folder}에 이미지/영상 파일이 없습니다.")
            return

        mode = self.match_mode_box.currentData()
        if mode == "custom":
            # 커스텀 모드: 자막이 먼저 로드되어 있어야 함
            text = self.srt_editor.toPlainText()
            try:
                segments = capcut_project.parse_srt_text(text)
            except Exception:
                segments = []
            if not segments:
                QMessageBox.warning(
                    self, "자막 필요",
                    "커스텀 매칭은 자막이 먼저 로드되어야 합니다.\n"
                    "Step 1에서 가사를 추출하거나 SRT를 불러오세요.",
                )
                return
            dlg = CustomMatchingDialog(self, imgs, segments)
            if dlg.exec() != QDialog.Accepted:
                return
            ordered = dlg.get_ordered_paths()
            if not ordered:
                return
            self.image_paths = ordered
            self.img_label.setText(f"{folder.name}/ — {len(ordered)}개 (커스텀)")
        else:
            self.image_paths = imgs
            self.img_label.setText(f"{folder.name}/ — {len(imgs)}개")
        self._refresh_state()

    def _pick_output(self) -> None:
        default = ""
        if self.audio_path:
            default = str(self.audio_path.with_suffix(".mp4"))
        path, _ = QFileDialog.getSaveFileName(
            self, "출력 mp4 저장 위치", default, "MP4 영상 (*.mp4)",
        )
        if path:
            self.output_path = Path(path)
            if self.output_path.suffix.lower() != ".mp4":
                self.output_path = self.output_path.with_suffix(".mp4")
            self.out_label.setText(str(self.output_path))
            self._refresh_state()

    def _on_family_changed(self, idx: int) -> None:
        """폰트 가족 변경 시 현재/대기 weight 드롭다운을 그 가족의 variant로 채움."""
        self.cur_weight_box.clear()
        self.q_weight_box.clear()
        fam_idx = self.family_box.itemData(idx)
        if fam_idx is None or fam_idx < 0:
            self.cur_weight_box.addItem("(시스템 기본)", None)
            self.q_weight_box.addItem("(시스템 기본)", None)
            return
        fam = self.font_families[fam_idx]
        # 굵은 weight를 현재 가사 기본값, 얇은 weight를 대기 가사 기본값으로 미리 추정
        bold_idx = 0
        regular_idx = 0
        bold_score = -1
        reg_score = 999
        weight_rank = {
            "HairLine": 0, "Thin": 1, "ExtraLight": 2, "UltraLight": 2,
            "Light": 3, "Regular": 4, "Normal": 4, "Medium": 5,
            "SemiBold": 6, "DemiBold": 6, "Bold": 7, "ExtraBold": 8,
            "UltraBold": 8, "Heavy": 9, "Black": 10,
        }
        for i, v in enumerate(fam.variants):
            label = v.weight_en
            self.cur_weight_box.addItem(label, str(v.path))
            self.q_weight_box.addItem(label, str(v.path))
            # 마지막 토큰으로 weight rank 계산
            last = v.weight_en.split()[-1] if v.weight_en else "Regular"
            rank = weight_rank.get(last, 4)
            if rank > bold_score:
                bold_score = rank
                bold_idx = i
            if rank < reg_score:
                reg_score = rank
                regular_idx = i
        self.cur_weight_box.setCurrentIndex(bold_idx)
        # 대기 가사: 가장 얇은 weight (Regular 이하). bold와 같으면 그냥 0번.
        self.q_weight_box.setCurrentIndex(regular_idx if regular_idx != bold_idx else 0)

    def _on_content_mode_changed(self) -> None:
        if self.content_mode_box.currentData() == "music":
            self.lyr_model_box.setCurrentText("large-v3")
        else:
            self.lyr_model_box.setCurrentText("turbo")

    def _load_srt(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "SRT 파일 선택", "", "SRT 자막 (*.srt)")
        if path:
            try:
                txt = Path(path).read_text(encoding="utf-8-sig")
            except UnicodeDecodeError:
                txt = Path(path).read_text(encoding="utf-8", errors="replace")
            self.srt_editor.setPlainText(txt)

    def _extract(self) -> None:
        if not self.audio_path:
            return
        model = self.lyr_model_box.currentText()
        lang = LANGUAGES[self.lyr_lang_box.currentIndex()][1]
        self.extract_worker = TranscribeWorker(
            self.audio_path, self._extract_tmp_srt, model, lang,
            filter_hallucinations=True,
        )
        self.extract_worker.progress.connect(self._on_extract_progress)
        self.extract_worker.done.connect(self._on_extract_done)
        self.extract_worker.failed.connect(self._on_extract_failed)
        self.srt_editor.clear()
        self.extract_progress.setValue(0)
        self.extract_progress.setVisible(True)
        self.extract_btn.setEnabled(False)
        self.render_btn.setEnabled(False)
        self.status.setText(f"가사 추출 중 (모델: {model})…")
        self.extract_worker.start()

    def _align_lyrics(self) -> None:
        if not self.audio_path:
            return
        dlg = LyricsAlignDialog(self)
        if dlg.exec() != QDialog.Accepted:
            return
        self.align_worker = LyricsAlignWorker(self.audio_path, dlg.lyrics_text())
        self.align_worker.progress.connect(self.status.setText)
        self.align_worker.done.connect(self._on_align_done)
        self.align_worker.failed.connect(self._on_align_failed)
        self.extract_progress.setVisible(True)
        self.extract_progress.setRange(0, 0)
        self.extract_btn.setEnabled(False)
        self.align_lyrics_btn.setEnabled(False)
        self.render_btn.setEnabled(False)
        self.status.setText("가사 원문 정렬 준비 중…")
        self.align_worker.start()

    def _on_align_done(self, srt_text: str) -> None:
        self.extract_progress.setRange(0, 100)
        self.extract_progress.setValue(100)
        self.extract_progress.setVisible(False)
        self.extract_btn.setEnabled(True)
        self.align_lyrics_btn.setEnabled(True)
        self.srt_editor.setPlainText(srt_text)
        self.status.setText("가사 원문 정렬 완료")
        self._refresh_state()

    def _on_align_failed(self, msg: str) -> None:
        self.extract_progress.setRange(0, 100)
        self.extract_progress.setVisible(False)
        self.extract_btn.setEnabled(True)
        self.align_lyrics_btn.setEnabled(self.audio_path is not None)
        self.status.setText(f"정렬 실패 · {msg.splitlines()[0] if msg else ''}")
        QMessageBox.critical(self, "가사 원문 정렬 실패", msg)
        self._refresh_state()

    def _on_extract_progress(self, pct: int, msg: str) -> None:
        self.extract_progress.setValue(pct)
        self.status.setText(msg)

    def _on_extract_done(self, srt_path: str) -> None:
        self.extract_progress.setVisible(False)
        self.extract_btn.setEnabled(True)
        try:
            txt = Path(srt_path).read_text(encoding="utf-8")
            self.srt_editor.setPlainText(txt)
        except OSError as e:
            self.status.setText(f"❌ SRT 읽기 실패: {e}")
            return
        self.status.setText("✅ 가사 추출 완료")
        self._refresh_state()

    def _on_extract_failed(self, msg: str) -> None:
        self.extract_progress.setVisible(False)
        self.extract_btn.setEnabled(True)
        self.status.setText(f"❌ 추출 실패 · {msg}")
        QMessageBox.critical(self, "가사 추출 실패", msg)
        self._refresh_state()

    def _refresh_state(self) -> None:
        text = self.srt_editor.toPlainText()
        segs = capcut_project.parse_srt_text(text)
        n_srt = len(segs)
        n_img = len(self.image_paths)
        if n_srt == 0 and n_img == 0:
            self.match_label.setText("자막 0개 / 미디어 0개")
            self.match_label.setStyleSheet("color: #64748b; font-size: 12px;")
        elif n_srt == n_img and n_srt > 0:
            self.match_label.setText(f"✅ 자막 {n_srt}개 / 미디어 {n_img}개 — 매칭 OK")
            self.match_label.setStyleSheet("color: #047857; font-size: 12px; font-weight: 700;")
        else:
            diff = n_srt - n_img
            note = (f"자막이 {abs(diff)}개 더 많음" if diff > 0
                    else f"미디어가 {abs(diff)}개 더 많음")
            self.match_label.setText(f"⚠️ 자막 {n_srt}개 / 미디어 {n_img}개 — {note}")
            self.match_label.setStyleSheet("color: #b45309; font-size: 12px;")

        self.extract_btn.setEnabled(self.audio_path is not None)
        self.align_lyrics_btn.setEnabled(self.audio_path is not None)
        ready = (n_srt > 0 and n_srt == n_img and self.audio_path and self.output_path)
        self.render_btn.setEnabled(bool(ready))

        if not self.audio_path:
            self.status.setText("Step 1 · 오디오 파일을 선택하세요.")
        elif n_srt == 0:
            self.status.setText("Step 1 · 가사를 추출하거나 SRT를 불러오세요.")
        elif not self.image_paths:
            self.status.setText(f"Step 2 · 이미지 {n_srt}개가 든 폴더를 선택하세요.")
        elif n_srt != n_img:
            self.status.setText(f"⚠️ 자막({n_srt}) ≠ 이미지({n_img}) · 수를 맞추세요")
        elif not self.output_path:
            self.status.setText("Step 4 · 출력 mp4 저장 위치를 선택하세요.")
        else:
            self.status.setText(f"준비 완료 · {n_srt}개 매칭 · 렌더 시작 가능")

    def reset(self) -> None:
        """헤더 새로고침: 입력 + 모든 스타일 설정까지 탭을 처음 상태로 되돌림."""
        if (self.worker and self.worker.isRunning()) or \
                (self.extract_worker and self.extract_worker.isRunning()) or \
                (self.align_worker and self.align_worker.isRunning()):
            QMessageBox.information(self, "작업 중", "작업이 진행 중입니다. 먼저 끝내거나 중지하세요.")
            return
        # 입력
        self.image_paths = []
        self.audio_path = None
        self.output_path = None
        self._result_path = None
        self.audio_label.setText("선택 안 됨")
        self.img_label.setText("선택 안 됨")
        self.out_label.setText("선택 안 됨")
        self.srt_editor.clear()
        self.match_mode_box.setCurrentIndex(0)
        # Step 1 설정
        self.content_mode_box.setCurrentIndex(0)
        self.lyr_model_box.setCurrentText("turbo")
        self.lyr_lang_box.setCurrentIndex(0)
        # Step 3 스타일 — __init__ 기본값과 동일하게
        self.family_box.setCurrentIndex(0)
        self._on_family_changed(self.family_box.currentIndex())
        self.cur_size_box.setValue(64)
        self.q_size_box.setValue(44)
        self.waveform_box.setCurrentIndex(0)
        self.layout_box.setCurrentIndex(0)
        self.slide_box.setCurrentIndex(0)
        self.resolution_box.setCurrentIndex(0)
        self.clip_anim_box.setCurrentIndex(len(self.CLIP_ANIM_LABELS) - 1)
        self.scene_trans_box.setCurrentIndex(1)
        self.beat_box.setChecked(True)
        # 진행/결과
        self.extract_progress.setValue(0)
        self.extract_progress.setRange(0, 100)
        self.extract_progress.setVisible(False)
        self.render_progress.setValue(0)
        self.cancel_btn.setEnabled(False)
        self.result_card.setVisible(False)
        self._refresh_state()

    def _render(self) -> None:
        srt_text = self.srt_editor.toPlainText().strip()
        if not srt_text or not self.audio_path or not self.output_path:
            return
        res = self.resolution_box.currentData()
        # 현재 가사 = 굵은 폰트 (Bold-equivalent), 대기 가사 = Regular-equivalent.
        # font_bold_path가 현재 가사용, font_regular_path가 대기 가사용으로 매핑됨.
        cur_path = self.cur_weight_box.currentData()
        q_path = self.q_weight_box.currentData()
        cfg = video_render.RenderConfig(
            audio_path=self.audio_path,
            srt_text=srt_text,
            media_paths=list(self.image_paths),
            output_path=self.output_path,
            width=res[0], height=res[1],
            font_regular_path=Path(q_path) if q_path else None,
            font_bold_path=Path(cur_path) if cur_path else None,
            font_size_current=self.cur_size_box.value(),
            font_size_queue=self.q_size_box.value(),
            waveform_style=self.waveform_box.currentData(),
            layout=self.layout_box.currentData(),
            slide_direction=self.slide_box.currentData(),
            beat_sync=self.beat_box.isChecked(),
            clip_animation=self.clip_anim_box.currentData(),
            scene_transition=self.scene_trans_box.currentData(),
        )
        self.worker = VideoRenderWorker(cfg)
        self.worker.progress.connect(self._on_render_progress)
        self.worker.done.connect(self._on_render_done)
        self.worker.failed.connect(self._on_render_failed)
        self.render_btn.setEnabled(False)
        self.cancel_btn.setEnabled(True)
        self.render_progress.setValue(0)
        self.result_card.setVisible(False)
        self.status.setText("렌더 시작…")
        self.worker.start()

    def _cancel(self) -> None:
        if self.worker and self.worker.isRunning():
            self.worker.cancel()
            self.status.setText("중지 요청됨…")

    def _on_render_progress(self, pct: int, msg: str) -> None:
        self.render_progress.setValue(pct)
        self.status.setText(msg)

    def _on_render_done(self, path: str) -> None:
        self.render_btn.setEnabled(True)
        self.cancel_btn.setEnabled(False)
        self.render_progress.setValue(100)
        self.status.setText("✅ 영상 렌더 완료")
        self._result_path = Path(path)
        self.result_path_label.setText(f"저장됨 · {path}")
        self.result_card.setVisible(True)

    def _on_render_failed(self, msg: str) -> None:
        self.render_btn.setEnabled(True)
        self.cancel_btn.setEnabled(False)
        self.status.setText(f"❌ 렌더 실패 · {msg}")
        QMessageBox.critical(self, "렌더 실패", msg)
        self._refresh_state()

    def _open_result(self) -> None:
        if self._result_path and self._result_path.exists():
            open_file(self._result_path)

    def _open_result_folder(self) -> None:
        if self._result_path and self._result_path.exists():
            reveal_in_file_manager(self._result_path)


def section_header(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("section")
    return label


def apply_card_shadow(widget: QWidget) -> None:
    """카드에 부드러운 drop shadow (QSS box-shadow가 Qt에서 동작하지 않아 effect로 처리)."""
    shadow = QGraphicsDropShadowEffect(widget)
    shadow.setBlurRadius(14)
    shadow.setOffset(0, 2)
    shadow.setColor(QColor(15, 23, 42, 16))
    widget.setGraphicsEffect(shadow)


def hero_header(title_text: str, subtitle_text: str, eyebrow: str = "CAPCUT · SRT",
                on_refresh=None) -> QWidget:
    """슬림 녹색 그라데이션 헤더 (eyebrow + 타이틀 + 서브타이틀).

    paintEvent에서 직접 QLinearGradient로 배경을 그리고 우상단에 화이트 radial highlight.
    QSS background-color는 paintEvent override 시 그려지지 않으므로 사용 안 함.

    on_refresh 가 주어지면 우상단에 새로고침(탭 초기화) 아이콘 버튼을 추가한다.
    본문 카드 레이아웃을 건드리지 않으므로 세 탭에 동일하게 달아도 UI가 깨지지 않는다.
    """
    from PySide6.QtGui import QPainter, QLinearGradient, QRadialGradient

    class _Hero(QWidget):
        def paintEvent(self, e) -> None:  # type: ignore[override]
            p = QPainter(self)
            p.setRenderHint(QPainter.Antialiasing)
            r = self.rect()
            # 1) 본 배경 — 차분한 녹색 대각 그라데이션 + 둥근 사각형
            g = QLinearGradient(0, 0, r.width(), r.height())
            g.setColorAt(0.0, QColor("#064e3b"))
            g.setColorAt(0.58, QColor("#047857"))
            g.setColorAt(1.0, QColor("#0f9f75"))
            p.setPen(Qt.NoPen)
            p.setBrush(g)
            p.drawRoundedRect(r, 12, 12)
            # 2) 우상단 화이트 radial highlight (분위기)
            rg = QRadialGradient(r.right(), r.top(), max(r.width(), r.height()) * 0.9)
            rg.setColorAt(0.0, QColor(255, 255, 255, 46))
            rg.setColorAt(0.5, QColor(255, 255, 255, 14))
            rg.setColorAt(1.0, QColor(255, 255, 255, 0))
            p.setBrush(rg)
            p.drawRoundedRect(r, 12, 12)
            p.end()

    hero = _Hero()
    hero.setObjectName("hero")
    hero.setMinimumHeight(60)
    hero.setMaximumHeight(60)
    # paintEvent가 시스템 stylesheet 처리를 우회하므로 자체 attribute로 색 폴백 보장
    hero.setAttribute(Qt.WA_StyledBackground, False)
    outer = QHBoxLayout(hero)
    outer.setContentsMargins(16, 8, 16, 8)
    outer.setSpacing(6)

    text_col = QVBoxLayout()
    text_col.setSpacing(1)
    eb = QLabel(eyebrow)
    eb.setObjectName("eyebrow")
    text_col.addWidget(eb)

    title = QLabel(title_text)
    title.setObjectName("title")
    text_col.addWidget(title)

    sub = QLabel(subtitle_text)
    sub.setObjectName("subtitle")
    sub.setWordWrap(True)
    text_col.addWidget(sub)
    outer.addLayout(text_col, 1)

    if on_refresh is not None:
        refresh_btn = QPushButton()
        refresh_btn.setObjectName("heroRefresh")
        refresh_btn.setIcon(lucide("arrow-clockwise", "#ffffff", 18))
        refresh_btn.setIconSize(QSize(16, 16))
        refresh_btn.setFixedSize(30, 30)
        refresh_btn.setCursor(Qt.PointingHandCursor)
        refresh_btn.setToolTip("이 탭 초기화")
        refresh_btn.clicked.connect(on_refresh)
        outer.addWidget(refresh_btn, 0, Qt.AlignTop)

    return hero


def hseparator() -> QFrame:
    line = QFrame()
    line.setFrameShape(QFrame.HLine)
    line.setObjectName("divider")
    return line


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("CapCut SRT — 자막 추출기")
        # 화면에 맞춰 사이즈 자동 조절 + 중앙 배치
        screen = QApplication.primaryScreen().availableGeometry()
        desired_w, desired_h = 1120, 760
        w = min(desired_w, screen.width() - 60)
        h = min(desired_h, screen.height() - 80)
        self.resize(w, h)
        self.move(
            screen.x() + (screen.width() - w) // 2,
            screen.y() + (screen.height() - h) // 2,
        )

        self.input_path: Path | None = None
        self.output_path: Path | None = None
        self.worker: TranscribeWorker | None = None
        self._start_time: float = 0.0

        self._elapsed_timer = QTimer(self)
        self._elapsed_timer.setInterval(1000)
        self._elapsed_timer.timeout.connect(self._update_elapsed)

        srt_tab = QWidget()
        root = QVBoxLayout(srt_tab)
        root.setContentsMargins(16, 10, 16, 8)
        root.setSpacing(7)

        # === 헤더 (슬림 녹색 그라데이션) ===
        root.addWidget(hero_header(
            "CapCut SRT",
            "오디오/비디오에서 자막을 추출하고 CapCut 호환 SRT로 저장합니다",
            on_refresh=self._reset_all,
        ))
        body = QHBoxLayout()
        body.setSpacing(12)
        left_col = QVBoxLayout()
        left_col.setSpacing(6)
        right_col = QVBoxLayout()
        right_col.setSpacing(6)
        body.addLayout(left_col, 5)
        body.addLayout(right_col, 5)
        root.addLayout(body, 1)

        # === 입력 섹션 ===
        left_col.addWidget(section_header("입력 파일"))
        self.drop = DropZone()
        self.drop.fileDropped.connect(self.set_input)
        self.drop.clicked.connect(self.pick_file)
        left_col.addWidget(self.drop)

        # === 설정 섹션 ===
        right_col.addWidget(section_header("설정"))
        settings_card = QWidget()
        settings_card.setObjectName("card"); apply_card_shadow(settings_card)
        settings_layout = QVBoxLayout(settings_card)
        settings_layout.setContentsMargins(12, 9, 12, 9)
        settings_layout.setSpacing(7)

        row1 = QHBoxLayout()
        row1.setSpacing(7)
        row1.addWidget(QLabel("종류"))
        self.content_mode_box = QComboBox()
        for label, value in CONTENT_MODES:
            self.content_mode_box.addItem(label, value)
        self.content_mode_box.currentIndexChanged.connect(self._on_content_mode_changed)
        row1.addWidget(self.content_mode_box)
        row1.addSpacing(12)
        row1.addWidget(QLabel("모델"))
        self.model_box = QComboBox()
        self.model_box.addItems(MODELS)
        self.model_box.setCurrentText("turbo")
        self.model_box.setToolTip(
            "작을수록 빠르고, 클수록 정확합니다.\n"
            "large-v3: 최고 정확도 (권장 · 노래/긴 대화)\n"
            "turbo: 빠르지만 일부 보컬 누락 가능\n"
            "small/base/tiny: 빠름, 짧은 음성 적합"
        )
        row1.addWidget(self.model_box)
        row1.addSpacing(16)
        row1.addWidget(QLabel("언어"))
        self.lang_box = QComboBox()
        for label, _ in LANGUAGES:
            self.lang_box.addItem(label)
        self.lang_box.setCurrentIndex(0)  # 자동 감지
        row1.addWidget(self.lang_box)
        row1.addStretch()
        settings_layout.addLayout(row1)
        self._on_content_mode_changed()

        right_col.addWidget(settings_card)

        # === 액션 버튼 ===
        action_row = QHBoxLayout()
        action_row.setSpacing(7)
        self.start_btn = QPushButton(" 자막 추출 시작")
        self.start_btn.setIcon(lucide("play", "#ffffff", 18))
        self.start_btn.setIconSize(QSize(18, 18))
        self.start_btn.setObjectName("primary")
        self.start_btn.setEnabled(False)
        self.start_btn.clicked.connect(self.start)
        self.cancel_btn = QPushButton(" 중지")
        self.cancel_btn.setIcon(lucide("stop", "#0f172a", 18))
        self.cancel_btn.setIconSize(QSize(18, 18))
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self.cancel)
        action_row.addWidget(self.start_btn, 3)
        action_row.addWidget(self.cancel_btn, 1)
        right_col.addLayout(action_row)

        # === 진행률/상태 ===
        self.progress = QProgressBar()
        self.progress.setValue(0)
        self.progress.setTextVisible(True)
        right_col.addWidget(self.progress)

        status_row = QHBoxLayout()
        self.status = QLabel("대기 중 · 파일을 선택하세요")
        self.status.setObjectName("status")
        self.elapsed = QLabel("")
        self.elapsed.setObjectName("elapsed")
        self.elapsed.setAlignment(Qt.AlignRight)
        status_row.addWidget(self.status, 1)
        status_row.addWidget(self.elapsed, 0)
        right_col.addLayout(status_row)

        # === 로그 ===
        left_col.addWidget(section_header("전사 로그"))
        self.log = QTextEdit()
        self.log.setReadOnly(True)
        self.log.setFont(QFont("Menlo, Consolas, monospace", 11))
        self.log.setPlaceholderText("전사가 시작되면 세그먼트별 결과가 여기에 표시됩니다.")
        left_col.addWidget(self.log, 1)

        # === 결과 액션 (완료 시 노출) ===
        self.result_card = QWidget()
        self.result_card.setObjectName("resultCard"); apply_card_shadow(self.result_card)
        result_layout = QVBoxLayout(self.result_card)
        result_layout.setContentsMargins(12, 9, 12, 9)
        result_layout.setSpacing(7)

        self.result_path_label = QLabel("")
        self.result_path_label.setObjectName("resultPath")
        self.result_path_label.setWordWrap(True)
        result_layout.addWidget(self.result_path_label)

        result_btns = QHBoxLayout()
        result_btns.setSpacing(6)
        self.open_srt_btn = QPushButton(" SRT 열기")
        self.open_srt_btn.setIcon(lucide("file-text", "#016837", 18))
        self.open_srt_btn.setIconSize(QSize(18, 18))
        self.open_srt_btn.clicked.connect(self._open_result_file)
        self.open_folder_btn = QPushButton(" 저장 폴더 열기")
        self.open_folder_btn.setIcon(lucide("folder-open", "#0f172a", 18))
        self.open_folder_btn.setIconSize(QSize(18, 18))
        self.open_folder_btn.clicked.connect(self._open_result_folder)
        self.new_file_btn = QPushButton(" 새 파일")
        self.new_file_btn.setIcon(lucide("arrow-clockwise", "#0f172a", 18))
        self.new_file_btn.setIconSize(QSize(18, 18))
        self.new_file_btn.clicked.connect(self._reset_for_new)
        result_btns.addWidget(self.open_srt_btn)
        result_btns.addWidget(self.open_folder_btn)
        result_btns.addWidget(self.new_file_btn)
        result_btns.addStretch()
        result_layout.addLayout(result_btns)

        self.result_card.setVisible(False)
        right_col.addWidget(self.result_card)
        right_col.addStretch(1)

        tabs = QTabWidget()
        # 컨텐츠가 창보다 길어지면 스크롤 가능하도록 두 탭 모두 QScrollArea로 감쌈
        srt_scroll = QScrollArea()
        srt_scroll.setWidget(srt_tab)
        srt_scroll.setWidgetResizable(True)
        srt_scroll.setFrameShape(QFrame.NoFrame)
        builder_scroll = QScrollArea()
        builder_scroll.setWidget(ProjectBuilderTab())
        builder_scroll.setWidgetResizable(True)
        builder_scroll.setFrameShape(QFrame.NoFrame)
        render_scroll = QScrollArea()
        render_scroll.setWidget(VideoRenderTab())
        render_scroll.setWidgetResizable(True)
        render_scroll.setFrameShape(QFrame.NoFrame)
        tabs.addTab(srt_scroll, lucide("microphone", "#0f172a", 16), "  SRT 추출")
        tabs.addTab(builder_scroll, lucide("film-strip", "#0f172a", 16), "  CapCut 프로젝트")
        tabs.addTab(render_scroll, lucide("video", "#0f172a", 16), "  영상 렌더")
        self.setCentralWidget(tabs)

    # -------- 이벤트 핸들러 --------

    def pick_file(self) -> None:
        if self.worker and self.worker.isRunning():
            return
        filters = "미디어 파일 (*.mp3 *.wav *.m4a *.flac *.ogg *.opus *.mp4 *.mov *.mkv *.webm *.avi);;모든 파일 (*)"
        path, _ = QFileDialog.getOpenFileName(self, "오디오/비디오 선택", "", filters)
        if path:
            self.set_input(Path(path))

    def set_input(self, path: Path) -> None:
        self.input_path = path
        self.drop._set_idle(path.name)
        self.start_btn.setEnabled(True)
        self.status.setText(f"준비 완료 · {path.name}")
        self.log.clear()
        self.result_card.setVisible(False)
        self.progress.setValue(0)

    def _on_content_mode_changed(self) -> None:
        if self.content_mode_box.currentData() == "music":
            self.model_box.setCurrentText("large-v3")
        else:
            self.model_box.setCurrentText("turbo")

    def start(self) -> None:
        if not self.input_path:
            return
        # CapCut은 파일명에 공백이 있으면 import를 거부함 → 공백을 _ 로 치환
        sanitized_stem = self.input_path.stem.replace(" ", "_")
        default_out = self.input_path.with_name(f"{sanitized_stem}.srt")
        output, _ = QFileDialog.getSaveFileName(
            self, "SRT 저장 위치 (CapCut 호환을 위해 공백 없는 파일명 권장)",
            str(default_out), "SRT 자막 (*.srt)"
        )
        if not output:
            return
        self.output_path = Path(output)
        # 사용자가 수동으로 공백을 다시 넣었을 가능성 경고
        if " " in self.output_path.stem:
            reply = QMessageBox.warning(
                self, "파일명에 공백 있음",
                "파일명에 공백이 포함되어 있습니다.\n\n"
                f"현재: {self.output_path.name}\n"
                f"권장: {self.output_path.stem.replace(' ', '_')}.srt\n\n"
                "공백을 밑줄(_)로 자동 변경할까요?",
                QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel,
                QMessageBox.Yes,
            )
            if reply == QMessageBox.Cancel:
                return
            if reply == QMessageBox.Yes:
                self.output_path = self.output_path.with_name(
                    self.output_path.stem.replace(" ", "_") + self.output_path.suffix
                )

        model = self.model_box.currentText()
        lang = LANGUAGES[self.lang_box.currentIndex()][1]

        self.worker = TranscribeWorker(
            self.input_path, self.output_path, model, lang,
            filter_hallucinations=True,
        )
        self.worker.progress.connect(self.on_progress)
        self.worker.segment.connect(self.on_segment)
        self.worker.done.connect(self.on_done)
        self.worker.failed.connect(self.on_failed)
        self.worker.start()

        self._start_time = time.time()
        self._elapsed_timer.start()
        self.log.clear()
        self.result_card.setVisible(False)
        self.set_running(True)

    def cancel(self) -> None:
        if self.worker and self.worker.isRunning():
            self.worker.cancel()
            self.status.setText("중지 요청됨…")

    def set_running(self, running: bool) -> None:
        self.start_btn.setEnabled(not running and self.input_path is not None)
        self.cancel_btn.setEnabled(running)
        self.drop.setEnabled(not running)
        self.model_box.setEnabled(not running)
        self.lang_box.setEnabled(not running)

    def _update_elapsed(self) -> None:
        if self._start_time:
            self.elapsed.setText(f"경과 {format_elapsed(time.time() - self._start_time)}")

    def on_progress(self, pct: int, msg: str) -> None:
        self.progress.setValue(pct)
        self.status.setText(msg)

    def on_segment(self, start: str, end: str, text: str) -> None:
        self.log.append(f"[{start} → {end}]  {text}")
        sb = self.log.verticalScrollBar()
        sb.setValue(sb.maximum())

    def on_done(self, path: str) -> None:
        self.set_running(False)
        self._elapsed_timer.stop()
        self.progress.setValue(100)
        self.status.setText("✅ 자막 추출 완료")
        self.result_path_label.setText(f"저장됨 · {path}")
        self.result_card.setVisible(True)

    def on_failed(self, msg: str) -> None:
        self.set_running(False)
        self._elapsed_timer.stop()
        self.status.setText(f"❌ 실패 · {msg}")
        QMessageBox.critical(self, "오류", msg)

    # -------- 결과 액션 --------

    def _open_result_file(self) -> None:
        if self.output_path and self.output_path.exists():
            open_file(self.output_path)

    def _open_result_folder(self) -> None:
        if self.output_path and self.output_path.exists():
            reveal_in_file_manager(self.output_path)

    def _reset_for_new(self) -> None:
        self.input_path = None
        self.output_path = None
        self.drop._set_idle()
        self.start_btn.setEnabled(False)
        self.status.setText("대기 중 · 파일을 선택하세요")
        self.progress.setValue(0)
        self.elapsed.setText("")
        self.log.clear()
        self.result_card.setVisible(False)

    def _reset_all(self) -> None:
        """헤더 새로고침: 입력 + 설정까지 탭을 처음 상태로 되돌림."""
        if self.worker and self.worker.isRunning():
            QMessageBox.information(self, "작업 중", "전사가 진행 중입니다. 먼저 중지하세요.")
            return
        self._elapsed_timer.stop()
        self._reset_for_new()
        self.content_mode_box.setCurrentIndex(0)
        self.model_box.setCurrentText("turbo")
        self.lang_box.setCurrentIndex(0)


DARK_QSS = """
* { font-family: -apple-system, 'Segoe UI', 'Apple SD Gothic Neo', 'Noto Sans KR', sans-serif; }

QMainWindow, QWidget { background-color: #f6f8fb; color: #111827; }

QLabel { color: #111827; font-size: 12px; }

/* 헤더 내부 라벨만 흰색 적용 (외부에는 영향 X) */
QWidget#hero QLabel#title {
    font-size: 17px; font-weight: 800; color: #ffffff; letter-spacing: 0;
    background: transparent;
}
QWidget#hero QLabel#eyebrow {
    color: rgba(255, 255, 255, 200);
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 2px;
    text-transform: uppercase;
    background: transparent;
}
QWidget#hero QLabel#subtitle {
    color: rgba(255, 255, 255, 220); font-size: 12px;
    background: transparent;
}

/* 헤더 밖 라벨 기본값 */
QLabel#title { font-size: 18px; font-weight: 700; color: #111827; }
QLabel#subtitle { color: #64748b; font-size: 12px; }
QLabel#section {
    color: #64748b;
    font-size: 10px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 1.2px;
    margin-top: 2px;
    margin-bottom: 1px;
}
QLabel#status { color: #334155; font-size: 12px; padding: 4px 0; }
QLabel#elapsed { color: #64748b; font-size: 12px; padding: 4px 0; }
QLabel#resultPath {
    color: #016837;
    font-size: 12px;
    font-family: Menlo, Consolas, monospace;
}

QWidget#hero {
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #064e3b, stop:0.58 #047857, stop:1 #0f9f75);
    border-radius: 12px;
}

QWidget#card, QWidget#resultCard {
    background-color: #ffffff;
    border: 1px solid #dbe3ea;
    border-radius: 10px;
}
QWidget#resultCard {
    border-color: #a7f3d0;
    background-color: #f0fdf4;
}

QLabel#dropZone {
    border: 1px dashed #94a3b8;
    border-radius: 12px;
    background-color: #ffffff;
    color: #64748b;
    font-size: 12px;
    padding: 14px;
    line-height: 1.4;
}
QLabel#dropZone:hover { border-color: #00B380; background-color: #f0fdf7; }
QLabel#dropZone[active="true"] {
    border-color: #00996D;
    background-color: #ecfdf5;
    color: #111827;
}
QLabel#dropZone[selected="true"] {
    border-style: solid;
    border-color: #00996D;
    background-color: #ecfdf5;
    color: #111827;
}

QPushButton {
    background-color: #ffffff;
    color: #111827;
    border: 1px solid #cbd5e1;
    padding: 3px 8px;
    border-radius: 7px;
    font-size: 12px;
    font-weight: 600;
}
QPushButton:hover { border-color: #00996D; color: #016837; }
QPushButton:pressed { background-color: #ecfdf5; }
QPushButton:disabled { color: #94a3b8; background-color: #f1f5f9; border-color: #e2e8f0; }

QPushButton#primary {
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #065f46, stop:1 #059669);
    color: #ffffff;
    border: none;
    font-weight: 700;
    padding: 6px 12px;
    font-size: 13px;
    border-radius: 7px;
}
QPushButton#primary:hover {
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #047857, stop:1 #10b981);
}
QPushButton#primary:disabled {
    background-color: #cbd5e1; color: #ffffff;
}

QPushButton#heroRefresh {
    background-color: rgba(255, 255, 255, 32);
    border: 1px solid rgba(255, 255, 255, 70);
    border-radius: 8px;
    padding: 0;
}
QPushButton#heroRefresh:hover {
    background-color: rgba(255, 255, 255, 52);
    border-color: rgba(255, 255, 255, 115);
}

QComboBox {
    background-color: #ffffff;
    color: #111827;
    border: 1px solid #cbd5e1;
    padding: 3px 7px;
    border-radius: 8px;
    min-width: 72px;
}
QComboBox:hover { border-color: #00996D; }
QComboBox::drop-down { border: none; width: 24px; }
QComboBox QAbstractItemView {
    background-color: #ffffff;
    color: #0f172a;
    border: 1px solid #e2e8f0;
    selection-background-color: #ecfdf5;
    selection-color: #016837;
    outline: 0;
    border-radius: 8px;
    padding: 4px;
}

QProgressBar {
    background-color: #f1f5f9;
    border: none;
    border-radius: 10px;
    text-align: center;
    color: #111827;
    height: 11px;
    font-size: 10px;
    font-weight: 600;
}
QProgressBar::chunk {
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 #016837, stop:1 #00B380);
    border-radius: 10px;
}

QTextEdit {
    background-color: #ffffff;
    color: #111827;
    border: 1px solid #dbe3ea;
    border-radius: 8px;
    padding: 6px;
    selection-background-color: #b8f2d6;
    selection-color: #016837;
}
QTextEdit:focus { border: 2px solid #00996D; }

QCheckBox { color: #111827; spacing: 10px; font-size: 12px; }
QCheckBox::indicator {
    width: 34px; height: 18px;
    border: none;
    background: transparent;
    image: url(__TOGGLE_OFF_PATH__);
}
QCheckBox::indicator:checked {
    image: url(__TOGGLE_ON_PATH__);
}

QMessageBox { background-color: #ffffff; }
QMessageBox QLabel { color: #0f172a; }

QTabWidget::pane {
    border: 1px solid #e2e8f0;
    border-radius: 10px;
    top: -1px;
    background-color: #ffffff;
}
QTabWidget::tab-bar { alignment: left; left: 8px; }
QTabBar::tab {
    background-color: #ffffff;
    color: #64748b;
    padding: 6px 14px;
    border: 1px solid #e2e8f0;
    border-bottom: none;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
    margin-right: 4px;
    font-size: 12px;
    font-weight: 600;
}
QTabBar::tab:selected {
    background-color: #ecfdf5;
    color: #065f46;
    border: 1px solid #a7f3d0;
    border-bottom: 1px solid #ecfdf5;
}
QTabBar::tab:hover:!selected { color: #016837; background-color: #ecfdf5; }

QLineEdit {
    background-color: #ffffff;
    color: #111827;
    border: 1px solid #cbd5e1;
    padding: 3px 7px;
    border-radius: 8px;
}
QLineEdit:focus { border: 2px solid #00996D; }

QSpinBox, QDoubleSpinBox {
    background-color: #ffffff;
    color: #111827;
    border: 1px solid #cbd5e1;
    padding: 3px 6px;
    border-radius: 8px;
    min-width: 46px;
}
QSpinBox:hover, QDoubleSpinBox:hover { border-color: #00996D; }
QSpinBox:focus, QDoubleSpinBox:focus { border: 2px solid #00996D; }
QSpinBox::up-button, QDoubleSpinBox::up-button,
QSpinBox::down-button, QDoubleSpinBox::down-button {
    background-color: transparent;
    border: none;
    width: 16px;
}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {
    width: 8px; height: 8px;
    border-left: 4px solid transparent;
    border-right: 4px solid transparent;
    border-bottom: 5px solid #64748b;
}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {
    width: 8px; height: 8px;
    border-left: 4px solid transparent;
    border-right: 4px solid transparent;
    border-top: 5px solid #64748b;
}

QTableWidget, QListWidget {
    background-color: #ffffff;
    color: #111827;
    border: 1px solid #dbe3ea;
    border-radius: 8px;
    gridline-color: #e5e7eb;
    selection-background-color: #ecfdf5;
    selection-color: #065f46;
    outline: 0;
}
QHeaderView::section {
    background-color: #f8fafc;
    color: #475569;
    border: none;
    border-bottom: 1px solid #e2e8f0;
    padding: 5px 8px;
    font-size: 12px;
    font-weight: 700;
}
QListWidget::item {
    border-radius: 7px;
    padding: 4px;
}
QListWidget::item:selected {
    background-color: #ecfdf5;
    color: #065f46;
}

QScrollBar:vertical {
    background: transparent;
    width: 5px;
    border-radius: 100px;
}
QScrollBar::handle:vertical {
    background: #cbd5e1;
    border-radius: 100px;
    min-height: 30px;
}
QScrollBar::handle:vertical:hover { background: #00996D; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
"""


def _write_toggle_png(checked: bool, dest: Path) -> None:
    """34x18 토글 스위치 PNG (체크/언체크 상태)를 파일로 저장."""
    scale = 3  # 슈퍼샘플링으로 외곽선 부드럽게
    w, h = 34 * scale, 18 * scale
    img = QImage(w, h, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    track_color = QColor("#00996D") if checked else QColor("#cbd5e1")
    p.setBrush(track_color)
    p.drawRoundedRect(0, 0, w, h, h / 2, h / 2)
    knob_d = h - 4 * scale
    knob_x = (w - knob_d - 2 * scale) if checked else 2 * scale
    p.setBrush(QColor("#ffffff"))
    p.drawEllipse(knob_x, 2 * scale, knob_d, knob_d)
    p.end()
    img.save(str(dest), "PNG")


def main() -> int:
    app = QApplication(sys.argv)
    tmp = Path(tempfile.gettempdir())
    off_path = tmp / "capcutsrt_toggle_off.png"
    on_path = tmp / "capcutsrt_toggle_on.png"
    _write_toggle_png(False, off_path)
    _write_toggle_png(True, on_path)
    # QSS는 윈도우 경로의 백슬래시를 좋아하지 않으므로 forward slash로 변환
    qss = DARK_QSS.replace("__TOGGLE_OFF_PATH__", off_path.as_posix())
    qss = qss.replace("__TOGGLE_ON_PATH__", on_path.as_posix())
    app.setStyleSheet(qss)
    app.setApplicationName("CapCut SRT")
    icon_path = resource_path("app.ico")
    if icon_path.exists():
        app.setWindowIcon(QIcon(str(icon_path)))

    # 로그인 게이트 — tbstudy 연결코드로 사용 권한 확인. 통과 못 하면 종료.
    from license_gate import ensure_licensed
    if not ensure_licensed():
        return 0

    w = MainWindow()
    w.show()
    return app.exec()


if __name__ == "__main__":
    # PyInstaller 번들에서 multiprocessing 하위 프로세스가 앱을 재시작하지 않도록.
    # 반드시 main() 호출보다 먼저 실행되어야 함.
    multiprocessing.freeze_support()
    # macOS 기본 spawn 방식이 번들 앱과 충돌할 수 있어 fork로 강제 (가능한 경우).
    try:
        multiprocessing.set_start_method("fork", force=True)
    except (RuntimeError, ValueError):
        pass
    sys.exit(main())
