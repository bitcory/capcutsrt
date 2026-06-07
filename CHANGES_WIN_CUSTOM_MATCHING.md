# 변경 사항 — 커스텀 자막 매칭 모달 (Windows 적용용)

이번 세션에서 `gui.py` 한 파일에만 추가된 기능입니다.
Windows PC 에서 같은 결과를 만들려면 아래 4개 변경을 그대로 반영하고
`build_windows.bat` 으로 다시 빌드하면 됩니다.

> **요약**: `capcut_project.py` 는 손대지 않습니다. 빌더 쪽 속도 조절 로직
> (`_video_segment` 의 `source_timerange / target_timerange`) 이 이미 들어있어서
> 정렬된 미디어 경로 리스트만 넘기면 영상이 자막 길이에 맞춰 자동으로
> 빠르게/느리게 재생됩니다. 추가한 건 그 리스트를 사용자가 직접 만들 수 있는 UI 뿐.

---

## 추가된 기능

캡컷프로젝트 탭의 **Step 2 · 이미지/영상** 카드에:

1. **매칭 모드 드롭다운** (자동 ↔ 커스텀) — 기본값은 "자동" 이라 기존 동작 그대로.
2. **커스텀 모드**: 폴더 선택 → 모달이 뜸. 왼쪽 자막 표 + 오른쪽 미디어 썸네일.
   - 자막 행 클릭 → 미디어 썸네일 클릭 → 자동으로 다음 자막으로 포커스 이동
   - 우클릭 → 할당 해제
   - 영상이면 "속도" 컬럼에 `2.30× 빨리` / `1.45× 느리게` 표시 (4× 초과면 ⚠ 경고색)
   - 한 미디어를 여러 자막에 재사용 가능
   - 미할당 자막 있으면 확인 차단

---

## 적용 파일

| 파일 | 변경 |
|---|---|
| `gui.py` | 4 곳 (아래 §1~§4) |
| `capcut_project.py` | **변경 없음** |
| `requirements.txt` | **변경 없음** (PyAV/PySide6 모두 기존 의존성에 이미 있음) |
| `CapCutSRT.spec` | **변경 없음** |
| `build_windows.bat` | **변경 없음** — 그대로 다시 돌리면 됨 |

---

## §1. `gui.py` — 임포트 추가

### Qt 코어 (`from PySide6.QtGui import …`) 줄

**변경 전:**
```python
from PySide6.QtGui import QColor, QDragEnterEvent, QDropEvent, QFont, QIcon, QImage, QPainter
```

**변경 후:**
```python
from PySide6.QtGui import QAction, QColor, QDragEnterEvent, QDropEvent, QFont, QIcon, QImage, QPainter, QPixmap
```

추가된 것: `QAction`, `QPixmap`.

### Qt 위젯 (`from PySide6.QtWidgets import (…)`) 블록

**변경 전:**
```python
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)
```

**변경 후:**
```python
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
```

추가된 것: `QAbstractItemView`, `QDialog`, `QHeaderView`, `QListWidget`, `QListWidgetItem`, `QMenu`, `QTableWidget`, `QTableWidgetItem`.

---

## §2. `gui.py` — `CustomMatchingDialog` 신규 클래스 + `VIDEO_EXTS` 상수

`class ProjectBuilderTab(QWidget):` 줄 **바로 위**에 아래 블록 전체를 통째로 붙여넣기.
(파일 안에 `class ProjectBuilderTab` 검색하면 한 군데 — `ProjectBuilderWorker` 정의 끝나고 그 다음 클래스. 정확한 위치는 `class ProjectBuilderTab(QWidget):` 직전.)

```python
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
        self._init_ui()
        self._load_media_thumbnails()
        self._refresh_slots()
        if self.segments:
            self.slot_table.selectRow(0)

    def _init_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 12)
        root.setSpacing(10)

        hint = QLabel(
            "왼쪽 자막을 선택한 뒤 오른쪽 미디어를 클릭하면 할당됩니다. "
            "같은 미디어를 여러 자막에 재사용할 수 있어요. "
            "슬롯 우클릭으로 할당을 해제합니다."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #a6adc8; font-size: 12px;")
        root.addWidget(hint)

        body = QHBoxLayout()
        body.setSpacing(12)

        # --- 왼쪽: 자막 슬롯 ---
        left_box = QVBoxLayout()
        left_box.setSpacing(6)
        left_lbl = QLabel(f"자막 슬롯 · {len(self.segments)}개")
        left_lbl.setStyleSheet("color: #f5c2e7; font-size: 12px; font-weight: 600;")
        left_box.addWidget(left_lbl)

        self.slot_table = QTableWidget(len(self.segments), 5)
        self.slot_table.setHorizontalHeaderLabels(["#", "자막", "길이", "할당된 미디어", "속도"])
        self.slot_table.verticalHeader().setVisible(False)
        self.slot_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.slot_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.slot_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.slot_table.itemSelectionChanged.connect(self._on_slot_selected)
        self.slot_table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.slot_table.customContextMenuRequested.connect(self._on_slot_context)
        header = self.slot_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeToContents)
        self.slot_table.setMinimumWidth(620)
        left_box.addWidget(self.slot_table, 1)
        body.addLayout(left_box, 3)

        # --- 오른쪽: 미디어 라이브러리 ---
        right_box = QVBoxLayout()
        right_box.setSpacing(6)
        right_lbl = QLabel(f"미디어 · {len(self.media_paths)}개 (클릭해서 할당)")
        right_lbl.setStyleSheet("color: #f5c2e7; font-size: 12px; font-weight: 600;")
        right_box.addWidget(right_lbl)

        self.media_list = QListWidget()
        self.media_list.setViewMode(QListWidget.IconMode)
        self.media_list.setIconSize(QSize(self.THUMB_SIZE, self.THUMB_SIZE))
        self.media_list.setResizeMode(QListWidget.Adjust)
        self.media_list.setMovement(QListWidget.Static)
        self.media_list.setSpacing(8)
        self.media_list.setUniformItemSizes(True)
        self.media_list.setWordWrap(True)
        self.media_list.setMinimumWidth(380)
        self.media_list.itemClicked.connect(self._on_media_clicked)
        right_box.addWidget(self.media_list, 1)
        body.addLayout(right_box, 2)

        root.addLayout(body, 1)

        # --- 하단 버튼 ---
        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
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
        pix.fill(QColor("#1e1e2e"))
        p = QPainter(pix)
        p.setPen(QColor("#cdd6f4"))
        p.drawText(pix.rect(), Qt.AlignCenter, text)
        p.end()
        return pix

    def _badge(self, pix: QPixmap, badge_text: str) -> QPixmap:
        """영상 썸네일 좌상단에 ▶ 배지 오버레이."""
        out = QPixmap(pix.size())
        out.fill(Qt.transparent)
        p = QPainter(out)
        p.drawPixmap(0, 0, pix)
        p.setPen(QColor("#f5c2e7"))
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
        if not (0 <= self._focused_slot < len(self.assignments)):
            return
        self.assignments[self._focused_slot] = int(media_idx)
        next_slot = self._focused_slot + 1
        self._refresh_slot_row(self._focused_slot)
        if next_slot < len(self.segments):
            self.slot_table.selectRow(next_slot)
            self._focused_slot = next_slot

    def _on_slot_context(self, pos) -> None:
        idx = self.slot_table.indexAt(pos)
        if not idx.isValid():
            return
        row = idx.row()
        menu = QMenu(self.slot_table)
        act_unassign = menu.addAction("할당 해제")
        chosen = menu.exec(self.slot_table.viewport().mapToGlobal(pos))
        if chosen == act_unassign:
            self.assignments[row] = None
            self._refresh_slot_row(row)

    def _reset_auto(self) -> None:
        for i in range(len(self.segments)):
            self.assignments[i] = i if i < len(self.media_paths) else None
        self._refresh_slots()

    def _clear_all(self) -> None:
        self.assignments = [None] * len(self.segments)
        self._refresh_slots()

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
            empty_item.setForeground(QColor("#7f849c"))
            self.slot_table.setItem(i, 3, empty_item)
            self.slot_table.setItem(i, 4, QTableWidgetItem(""))
            return
        path = self.media_paths[media_idx]
        media_item = QTableWidgetItem(path.name)
        media_item.setToolTip(str(path))
        self.slot_table.setItem(i, 3, media_item)
        speed_item = self._speed_item(path, media_idx, seg.duration_us)
        self.slot_table.setItem(i, 4, speed_item)

    def _speed_item(self, path: Path, media_idx: int, target_dur_us: int) -> QTableWidgetItem:
        if path.suffix.lower() not in VIDEO_EXTS:
            item = QTableWidgetItem("이미지")
            item.setTextAlignment(Qt.AlignCenter)
            item.setForeground(QColor("#a6adc8"))
            return item
        video_dur = self._video_duration(media_idx)
        if video_dur <= 0 or target_dur_us <= 0:
            item = QTableWidgetItem("?")
            item.setTextAlignment(Qt.AlignCenter)
            return item
        speed = video_dur / target_dur_us
        if abs(speed - 1.0) < 0.02:
            label = "1.00× (그대로)"
            color = QColor("#a6e3a1")
        elif speed > 1.0:
            label = f"{speed:.2f}× 빨리"
            color = QColor("#fab387") if speed > 4 else QColor("#cdd6f4")
        else:
            label = f"{1 / speed:.2f}× 느리게"
            color = QColor("#fab387") if speed < 0.25 else QColor("#cdd6f4")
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
```

---

## §3. `gui.py` — Step 2 카드에 매칭 모드 콤보박스

`ProjectBuilderTab.__init__` 안에서 **첫 번째** (캡컷 프로젝트 탭의) Step 2 카드 블록을 찾기.
주석 `# === Step 2: 이미지/영상 폴더 ===` 또는 `Step 2 · 이미지/영상` 으로 검색하면 두 곳이 나오는데 — **`ProjectBuilderTab` 안의 것** (캡컷 프로젝트 탭) 만 변경. `VideoRenderTab` 쪽은 손대지 않음.

**변경 전:**
```python
        # === Step 2: 이미지/영상 폴더 ===
        ic = QWidget()
        ic.setObjectName("card"); apply_card_shadow(ic)
        il = QVBoxLayout(ic)
        il.setContentsMargins(14, 10, 14, 10)
        il.setSpacing(10)
        ih = QLabel("Step 2 · 이미지/영상")
        ih.setStyleSheet("color: #f5c2e7; font-size: 13px; font-weight: 600;")
        il.addWidget(ih)
        il.addLayout(self._file_row("미디어 폴더", "img_label", "폴더 선택…", self._pick_images))
        self.match_label = QLabel("자막 0개 / 미디어 0개")
        self.match_label.setStyleSheet("color: #a6adc8; font-size: 12px;")
        il.addWidget(self.match_label)
        layout.addWidget(ic)

        # === Step 3: 출력 ===
```

**변경 후:**
```python
        # === Step 2: 이미지/영상 폴더 ===
        ic = QWidget()
        ic.setObjectName("card"); apply_card_shadow(ic)
        il = QVBoxLayout(ic)
        il.setContentsMargins(14, 10, 14, 10)
        il.setSpacing(10)
        ih = QLabel("Step 2 · 이미지/영상")
        ih.setStyleSheet("color: #f5c2e7; font-size: 13px; font-weight: 600;")
        il.addWidget(ih)

        mode_row = QHBoxLayout()
        mode_row.setSpacing(10)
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
        self.match_label.setStyleSheet("color: #a6adc8; font-size: 12px;")
        il.addWidget(self.match_label)
        layout.addWidget(ic)

        # === Step 3: 출력 ===
```

---

## §4. `gui.py` — `_pick_images` 함수 (커스텀 모드 분기)

`ProjectBuilderTab._pick_images` 메서드 전체를 교체.

**변경 전:**
```python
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
        self.image_paths = imgs
        self.img_label.setText(f"{folder.name}/ — {len(imgs)}개")
        self._refresh_state()
```

**변경 후:**
```python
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
```

---

## 검증 (Windows 에서)

1. **문법 확인:**
   ```cmd
   .venv\Scripts\python -c "import ast; ast.parse(open('gui.py', encoding='utf-8').read()); print('OK')"
   ```

2. **개발 모드 실행** (빌드 전):
   ```cmd
   .venv\Scripts\python gui.py
   ```
   - 캡컷 프로젝트 탭 → Step 2 에 "매칭 모드" 콤보박스가 보여야 함
   - 자동 모드 + 폴더 선택 → 기존 동작 (모달 안 뜸)
   - 커스텀 모드 + 폴더 선택 → 모달이 떠야 함 (자막을 먼저 추출/로드해두어야 함)

3. **빌드:**
   ```cmd
   build_windows.bat
   ```
   결과: `dist\CapCutSRT.exe`

---

## 배포 (Windows 의 DMG 대응)

Windows 는 macOS DMG 같은 표준 마운트 가능 디스크 이미지가 없습니다. 대안:

| 방식 | 비고 |
|---|---|
| **`.exe` 자체 배포** (현재 빌드) | 간단. 받는 사람이 `CapCutSRT.exe` 더블클릭. SmartScreen 경고 한 번 나오면 "추가 정보 → 실행" 클릭. |
| **`.zip` 압축** | `CapCutSRT.exe` 만 압축하면 됨. 다운로드 후 "차단 해제" 가 필요할 수 있음 — 파일 우클릭 → 속성 → 하단 "차단 해제" 체크. |
| **인스톨러 (Inno Setup / NSIS)** | 별도 도구로 `.exe` 인스톨러 패키지 생성. 자동으로 Program Files 에 설치 + 시작 메뉴 등록 + Mark-of-the-Web 자체 처리. macOS DMG 와 가장 비슷한 사용자 경험. |

코드 서명이 없으면 어느 방식이든 **첫 실행 시 SmartScreen "Windows의 PC 보호" 경고**가 한 번 나옵니다.
받는 사람에게 같이 보낼 안내문:

> 1. `CapCutSRT.exe` 더블클릭
> 2. "Windows가 PC를 보호했습니다" 창이 뜨면 → **추가 정보** 클릭 → **실행** 버튼
> 3. 처음 가사 추출하면 음성 인식 모델 약 1.5GB 한 번 다운로드 (인터넷 필요)
>
> 다운로드한 zip 안의 exe 가 실행 안 되면 zip 파일 우클릭 → 속성 → 하단 "차단 해제" 체크 후 다시 압축 해제.

---

## 체크리스트

- [ ] `gui.py` §1 임포트 2 줄 갱신
- [ ] `gui.py` §2 `VIDEO_EXTS` + `CustomMatchingDialog` 클래스 신규 추가
- [ ] `gui.py` §3 `ProjectBuilderTab` Step 2 카드에 매칭 모드 콤보 추가
- [ ] `gui.py` §4 `_pick_images` 메서드 교체
- [ ] `.venv\Scripts\python gui.py` 로 실행 테스트 (커스텀 모드 → 모달 뜨는지)
- [ ] `build_windows.bat` 로 재빌드
- [ ] `dist\CapCutSRT.exe` 실행 후 동작 재확인
