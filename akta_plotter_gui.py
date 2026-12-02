"""
ÄKTA Smart Plotter Pro - load UNICORN result .zip files and/or UNICORN
curve-export .csv files, preview, and export either one figure per run or one
combined figure (overlay or stacked panels).
"""

import ctypes
import os
import sys
from pathlib import Path

from PyQt5.QtCore import Qt, QThread, QTimer, QSettings, pyqtSignal
from PyQt5.QtGui import QIcon
from PyQt5.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDoubleSpinBox,
    QFileDialog, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QListWidget, QMainWindow, QMessageBox, QProgressBar, QPushButton,
    QScrollArea, QSpinBox, QSplitter, QTableWidget, QTableWidgetItem, QTextEdit,
    QVBoxLayout, QWidget,
)
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg
from matplotlib.figure import Figure

import plotting
import unicorn

# --- Windows taskbar icon fix: identify the process so Windows uses our icon ---
try:
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('aktaplotter.pro.v3')
except Exception:
    pass

PREVIEW_DPI = 100
AUTO = -9999.0  # spin-box value that means "auto"
COL_USE, COL_NAME, COL_CURVES, COL_INJ, COL_SRC = range(5)


class LoadThread(QThread):
    loaded = pyqtSignal(object)
    failed = pyqtSignal(str, str)
    finished_all = pyqtSignal()

    def __init__(self, paths):
        super().__init__()
        self.paths = paths

    def run(self):
        for p in self.paths:
            try:
                for sample in unicorn.load_sample(p):
                    self.loaded.emit(sample)
            except Exception as e:  # one bad file must not stop the batch
                self.failed.emit(str(p), str(e))
        self.finished_all.emit()


def _auto_spin(prefix, decimals=2):
    s = QDoubleSpinBox()
    s.setRange(AUTO, 99999)
    s.setDecimals(decimals)
    s.setPrefix(prefix)
    s.setSpecialValueText(prefix + "auto")
    s.setValue(AUTO)
    s.setKeyboardTracking(False)
    return s


def _val(spin):
    return None if spin.value() == AUTO else spin.value()


class ChromatogramPlotter(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("ÄKTA Smart Plotter Pro")
        self.resize(1500, 920)
        self.setAcceptDrops(True)
        icon_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icon.ico")
        if os.path.exists(icon_path):
            self.setWindowIcon(QIcon(icon_path))
        self.settings = QSettings("AktaPlotter", "AktaPlotter")
        self.samples = []
        self.loader = None

        self.redraw_timer = QTimer(singleShot=True, interval=150)
        self.redraw_timer.timeout.connect(self.redraw)

        split = QSplitter()
        self.setCentralWidget(split)
        left = QScrollArea()
        left.setWidgetResizable(True)
        left.setWidget(self._build_left())
        split.addWidget(left)
        split.addWidget(self._build_preview())
        split.setStretchFactor(1, 1)
        split.setSizes([520, 980])
        self.on_layout_changed()

    # ---------- UI ----------
    def _build_left(self):
        w = QWidget()
        lay = QVBoxLayout(w)

        g1 = QGroupBox("1. Runs  (drag UNICORN .zip / .csv files or folders onto the window)")
        l1 = QVBoxLayout(g1)
        hb = QHBoxLayout()
        for text, fn in (("Add files", self.add_files), ("Add folder", self.add_folder),
                         ("Remove selected", self.remove_selected), ("Clear", self.clear_all)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            hb.addWidget(b)
        l1.addLayout(hb)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Use", "Display name (editable)", "Curves", "Inj. (mL)", "Source"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(COL_NAME, QHeaderView.Stretch)
        hh.setSectionResizeMode(COL_SRC, QHeaderView.Interactive)
        for col, width in ((COL_USE, 40), (COL_CURVES, 55), (COL_INJ, 65), (COL_SRC, 120)):
            self.table.setColumnWidth(col, width)
        self.table.setMinimumHeight(180)
        self.table.itemChanged.connect(self.on_item_changed)
        self.table.itemSelectionChanged.connect(self.schedule_redraw)
        l1.addWidget(self.table)

        hb2 = QHBoxLayout()
        for text, fn in (("Move up", lambda: self.move_selected(-1)), ("Move down", lambda: self.move_selected(+1)),
                         ("Check all", lambda: self.set_all_used(True)), ("Uncheck all", lambda: self.set_all_used(False))):
            b = QPushButton(text)
            b.clicked.connect(fn)
            hb2.addWidget(b)
        l1.addLayout(hb2)
        lay.addWidget(g1, 1)

        g2 = QGroupBox("2. Plot")
        l2 = QVBoxLayout(g2)
        row = QHBoxLayout()
        self.layout_cb = QComboBox()
        self.layout_cb.addItems(plotting.LAYOUTS)
        self.layout_cb.setCurrentText(self.settings.value("layout", plotting.LAYOUTS[0], str))
        row.addWidget(QLabel("Layout:"))
        row.addWidget(self.layout_cb, 1)
        l2.addLayout(row)

        row = QHBoxLayout()
        self.primary_cb = QComboBox()
        self.scale_cb = QComboBox()
        self.scale_cb.addItems(["Autoscale / normalized", "Shared y-scale (raw)"])
        row.addWidget(QLabel("Curve:"))
        row.addWidget(self.primary_cb, 1)
        row.addWidget(QLabel("Scale:"))
        row.addWidget(self.scale_cb)
        l2.addLayout(row)
        self.hint = QLabel("")
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet("color: gray;")
        l2.addWidget(self.hint)

        self.secondary_label = QLabel("")
        l2.addWidget(self.secondary_label)
        self.secondary_list = QListWidget()
        self.secondary_list.setSelectionMode(QAbstractItemView.MultiSelection)
        self.secondary_list.setMaximumHeight(110)
        l2.addWidget(self.secondary_list)

        self.title_edit = QLineEdit()
        self.title_edit.setPlaceholderText("Figure title (optional; Overlay / Stacked)")
        l2.addWidget(self.title_edit)

        self.xmin, self.xmax = _auto_spin("X min: "), _auto_spin("X max: ")
        self.ymin, self.ymax = _auto_spin("Y min: "), _auto_spin("Y max: ")
        row = QHBoxLayout()
        row.addWidget(self.xmin)
        row.addWidget(self.xmax)
        b = QPushButton("Reset axes")
        b.setToolTip("Set all axis limits back to auto")
        b.clicked.connect(lambda: [s.setValue(AUTO) for s in (self.xmin, self.xmax, self.ymin, self.ymax)])
        row.addWidget(b)
        l2.addLayout(row)
        row = QHBoxLayout()
        row.addWidget(self.ymin)
        row.addWidget(self.ymax)
        row.addStretch(1)
        l2.addLayout(row)

        row = QHBoxLayout()
        self.align_chk = QCheckBox("x = 0 at injection")
        self.align_chk.setToolTip("Shift each run so its injection mark is at 0 mL "
                                  "(lines up runs that had different equilibration / loading volumes)")
        self.norm_chk = QCheckBox("Normalize (%)")
        self.norm_chk.setToolTip("Individual layout: scale every curve to 0-100 % on one axis")
        row.addWidget(self.align_chk)
        row.addWidget(self.norm_chk)
        row.addStretch(1)
        l2.addLayout(row)

        row = QHBoxLayout()
        self.peaks_chk = QCheckBox("Peak labels / markers")
        self.prom_sb = QSpinBox()
        self.prom_sb.setRange(1, 90)
        self.prom_sb.setValue(5)
        self.prom_sb.setPrefix("min. height: ")
        self.prom_sb.setSuffix(" %")
        self.prom_sb.setToolTip("Only peaks at least this tall (as % of the visible signal range) are labelled")
        self.font_sb = QSpinBox()
        self.font_sb.setRange(4, 14)
        self.font_sb.setValue(7)
        self.font_sb.setPrefix("Label font: ")
        row.addWidget(self.peaks_chk)
        row.addWidget(self.prom_sb)
        row.addWidget(self.font_sb)
        l2.addLayout(row)
        lay.addWidget(g2)

        g3 = QGroupBox("3. Export")
        l3 = QVBoxLayout(g3)
        row = QHBoxLayout()
        self.out_dir = QLineEdit(self.settings.value("out_dir", "", str))
        self.out_dir.setPlaceholderText("Output folder")
        b = QPushButton("Browse…")
        b.clicked.connect(self.pick_out_dir)
        row.addWidget(self.out_dir)
        row.addWidget(b)
        l3.addLayout(row)
        row = QHBoxLayout()
        self.file_edit = QLineEdit("combined_chromatograms")
        self.file_edit.setToolTip("File name for Overlay / Stacked figures (Individual uses each run's name)")
        self.fmt_cb = QComboBox()
        self.fmt_cb.addItems(["png", "pdf", "svg", "tiff", "jpg"])
        self.dpi_sb = QSpinBox()
        self.dpi_sb.setRange(72, 1200)
        self.dpi_sb.setValue(300)
        self.dpi_sb.setPrefix("DPI: ")
        row.addWidget(self.file_edit, 1)
        row.addWidget(self.fmt_cb)
        row.addWidget(self.dpi_sb)
        l3.addLayout(row)
        self.export_btn = QPushButton("Export")
        self.export_btn.setStyleSheet("background-color: #4CAF50; color: white; font-weight: bold; height: 34px;")
        self.export_btn.clicked.connect(self.export)
        l3.addWidget(self.export_btn)
        self.pbar = QProgressBar()
        self.pbar.hide()
        l3.addWidget(self.pbar)
        lay.addWidget(g3)

        self.warn_label = QLabel("")
        self.warn_label.setWordWrap(True)
        self.warn_label.setStyleSheet("color: #b45309;")
        lay.addWidget(self.warn_label)
        self.log = QTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumHeight(90)
        lay.addWidget(self.log)

        for sig in (self.scale_cb.currentIndexChanged, self.primary_cb.currentIndexChanged,
                    self.secondary_list.itemSelectionChanged, self.title_edit.textChanged,
                    self.xmin.valueChanged, self.xmax.valueChanged, self.ymin.valueChanged,
                    self.ymax.valueChanged, self.align_chk.toggled, self.norm_chk.toggled,
                    self.peaks_chk.toggled, self.prom_sb.valueChanged, self.font_sb.valueChanged):
            sig.connect(self.schedule_redraw)
        self.layout_cb.currentIndexChanged.connect(self.on_layout_changed)
        self.scale_cb.currentIndexChanged.connect(self.update_hint)
        return w

    def _build_preview(self):
        self.fig = Figure(figsize=(10, 6), dpi=PREVIEW_DPI)
        self.canvas = FigureCanvasQTAgg(self.fig)
        self.scroll = QScrollArea()
        self.scroll.setWidget(self.canvas)
        self.scroll.setWidgetResizable(False)
        return self.scroll

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.schedule_redraw()

    def individual(self):
        return self.layout_cb.currentText() == plotting.INDIVIDUAL

    def on_layout_changed(self):
        ind = self.individual()
        self.scale_cb.setEnabled(not ind)
        self.norm_chk.setEnabled(ind)
        self.title_edit.setEnabled(not ind)
        self.file_edit.setEnabled(not ind)
        self.secondary_label.setText(
            "Extra curves (each gets its own y-axis) and marks (Fractions, Injection):" if ind else
            "Marks shown in each panel (Fractions, Injection); signal curves are ignored here:"
            if self.layout_cb.currentText() == 'Stacked panels' else
            "(Overlay draws only the curve above; extra curves are not used)")
        self.secondary_list.setEnabled(self.layout_cb.currentText() != 'Overlay')
        self.export_btn.setText("Export one figure per checked run" if ind else "Export figure")
        self.settings.setValue("layout", self.layout_cb.currentText())
        self.update_hint()
        self.schedule_redraw()

    def update_hint(self):
        layout, shared = self.layout_cb.currentText(), self.scale_cb.currentIndex() == 1
        self.hint.setText({
            ('Overlay', False): "Overlay: each run scaled to 0-100 % of its own visible range (compares shape).",
            ('Overlay', True): "Overlay: raw values on one axis (compares amounts).",
            ('Stacked panels', False): "Stacked: each panel uses its own y-range.",
            ('Stacked panels', True): "Stacked: all panels share one y-range (heights comparable).",
        }.get((layout, shared), "Individual: preview shows the selected run (or the first checked one); "
                                "export writes one file per checked run."))
        self.schedule_redraw()

    # ---------- sample management ----------
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        self.load_paths([u.toLocalFile() for u in e.mimeData().urls()])

    def add_files(self):
        start = self.settings.value("in_dir", "", str)
        files, _ = QFileDialog.getOpenFileNames(self, "Select UNICORN results / exports", start,
                                                "ÄKTA data (*.zip *.csv);;UNICORN result (*.zip);;Curve export (*.csv)")
        if files:
            self.settings.setValue("in_dir", str(Path(files[0]).parent))
            self.load_paths(files)

    def add_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Select folder", self.settings.value("in_dir", "", str))
        if d:
            self.settings.setValue("in_dir", d)
            self.load_paths([d])

    def load_paths(self, paths):
        if self.loader and self.loader.isRunning():
            self.log.append("Still loading - try again in a moment.")
            return
        have = {s['path'] for s in self.samples}
        files = [str(p) for p in unicorn.collect_files(paths) if str(p) not in have]
        if not files:
            self.log.append("No new .zip / .csv files to add.")
            return
        self.log.append(f"Loading {len(files)} file(s)…")
        self.loader = LoadThread(files)
        self.loader.loaded.connect(self.on_loaded)
        self.loader.failed.connect(lambda p, m: self.log.append(f"✗ {Path(p).name}: {m}"))
        self.loader.finished_all.connect(lambda: self.log.append("Done loading."))
        self.loader.start()

    def on_loaded(self, sample):
        self.samples.append(sample)
        for w in sample['warnings']:
            self.log.append(f"⚠ {sample['name']}: {w}")
        self.refresh_table()
        self.refresh_curve_choices()
        self.schedule_redraw()

    def refresh_curve_choices(self):
        """Curve pickers list every curve in any loaded run; keep the user's picks."""
        current = self.primary_cb.currentText() or self.settings.value("primary", "", str)
        picked = {i.text() for i in self.secondary_list.selectedItems()}
        names = unicorn.signal_names(self.samples)
        self.primary_cb.blockSignals(True)
        self.primary_cb.clear()
        self.primary_cb.addItems(names)
        if current in names:
            self.primary_cb.setCurrentText(current)
        self.primary_cb.blockSignals(False)
        self.secondary_list.blockSignals(True)
        self.secondary_list.clear()
        for n in unicorn.all_plot_names(self.samples):
            self.secondary_list.addItem(n)
            if n in picked:
                self.secondary_list.item(self.secondary_list.count() - 1).setSelected(True)
        self.secondary_list.blockSignals(False)

    def remove_selected(self):
        rows = {i.row() for i in self.table.selectedIndexes()}
        self.samples = [s for i, s in enumerate(self.samples) if i not in rows]
        self.refresh_table()
        self.refresh_curve_choices()
        self.schedule_redraw()

    def clear_all(self):
        self.samples = []
        self.refresh_table()
        self.refresh_curve_choices()
        self.schedule_redraw()

    def move_selected(self, delta):
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        if not rows:
            return
        order = list(range(len(self.samples)))
        for r in (rows if delta < 0 else reversed(rows)):
            t = r + delta
            if 0 <= t < len(order) and t not in rows:
                order[r], order[t] = order[t], order[r]
        self.samples = [self.samples[i] for i in order]
        self.refresh_table()
        self.table.clearSelection()
        mode = self.table.selectionMode()
        self.table.setSelectionMode(QAbstractItemView.MultiSelection)
        for r in rows:
            self.table.selectRow(min(max(r + delta, 0), len(self.samples) - 1))
        self.table.setSelectionMode(mode)
        self.schedule_redraw()

    def set_all_used(self, state):
        for s in self.samples:
            s['use'] = state
        self.refresh_table()
        self.schedule_redraw()

    def refresh_table(self):
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.samples))
        for r, s in enumerate(self.samples):
            use = QTableWidgetItem()
            use.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            use.setCheckState(Qt.Checked if s['use'] else Qt.Unchecked)
            name = QTableWidgetItem(s['name'])
            sig = [n for n, c in s['curves'].items() if c['type'] == 'signal']
            curves = QTableWidgetItem(str(len(sig)))
            curves.setToolTip("\n".join(sig))
            inj = QTableWidgetItem("-" if s['injection'] is None else f"{s['injection']:.2f}")
            src = QTableWidgetItem(Path(s['path']).name + (f" [{s['run']}]" if s.get('run') else ""))
            src.setToolTip(s['path'])
            for it in (curves, inj, src):
                it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            for c, it in enumerate((use, name, curves, inj, src)):
                self.table.setItem(r, c, it)
        self.table.blockSignals(False)

    def on_item_changed(self, item):
        s = self.samples[item.row()]
        if item.column() == COL_USE:
            s['use'] = item.checkState() == Qt.Checked
        elif item.column() == COL_NAME:
            s['name'] = item.text()
        self.schedule_redraw()

    def used(self):
        return [s for s in self.samples if s['use']]

    def preview_sample(self):
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        if rows and rows[0] < len(self.samples):
            return self.samples[rows[0]]
        used = self.used()
        return used[0] if used else None

    # ---------- drawing ----------
    def plot_kwargs(self):
        lo, hi = _val(self.xmin), _val(self.xmax)
        if lo is not None and hi is not None and hi <= lo:
            lo = hi = None  # nonsensical range: ignore it
        ylo, yhi = _val(self.ymin), _val(self.ymax)
        if ylo is not None and yhi is not None and yhi <= ylo:
            ylo = yhi = None
        if self.primary_cb.currentText():
            self.settings.setValue("primary", self.primary_cb.currentText())
        return dict(
            primary=self.primary_cb.currentText(),
            secondary=[i.text() for i in self.secondary_list.selectedItems()],
            xlim=(lo, hi) if (lo is not None or hi is not None) else None,
            ylim=(ylo, yhi) if (ylo is not None or yhi is not None) else None,
            normalize=self.norm_chk.isChecked(),
            shared_scale=self.scale_cb.currentIndex() == 1,
            align_injection=self.align_chk.isChecked(),
            peaks=self.peaks_chk.isChecked(),
            peak_prominence=self.prom_sb.value() / 100.0,
            label_fontsize=self.font_sb.value(),
            title=self.title_edit.text().strip() or None,
        )

    def schedule_redraw(self):
        self.redraw_timer.start()

    def redraw(self):
        layout = self.layout_cb.currentText()
        if self.individual():
            s = self.preview_sample()
            samples = [s] if s else []
        else:
            samples = self.used()
        w, h = plotting.figure_size(layout, len(samples))
        # Shrink the preview to fit the pane's width (export size is unaffected).
        avail = max(self.scroll.viewport().width() - 4, 300)
        dpi = min(PREVIEW_DPI, avail / w)
        self.fig.set_dpi(dpi)
        self.fig.set_size_inches(w, h)
        self.canvas.setFixedSize(int(w * dpi), int(h * dpi))
        warnings = []
        if not samples:
            self.fig.clear()
            self.fig.text(0.5, 0.5, "Add UNICORN .zip results or .csv exports, then check the runs to plot",
                          ha='center', va='center', color='gray')
        else:
            try:
                warnings = plotting.draw(self.fig, layout, samples, **self.plot_kwargs())
            except Exception as e:
                self.fig.clear()
                self.fig.text(0.5, 0.5, f"Could not draw: {e}", ha='center', va='center', color='firebrick')
        self.warn_label.setText("\n".join(f"⚠ {w}" for w in warnings))
        self.canvas.draw_idle()

    # ---------- export ----------
    def pick_out_dir(self):
        d = QFileDialog.getExistingDirectory(self, "Output folder", self.out_dir.text())
        if d:
            self.out_dir.setText(d)

    @staticmethod
    def _safe(name):
        return "".join("_" if c in '<>:"/\\|?*' else c for c in name).strip() or "chromatogram"

    def _save(self, layout, samples, out):
        fig = Figure(figsize=plotting.figure_size(layout, len(samples)))
        FigureCanvasAgg(fig)
        plotting.draw(fig, layout, samples, **self.plot_kwargs())
        fig.savefig(out, dpi=self.dpi_sb.value())

    def export(self):
        samples = self.used()
        if not samples:
            QMessageBox.warning(self, "Nothing to export", "Check at least one run.")
            return
        if not self.out_dir.text().strip():
            QMessageBox.warning(self, "No output folder", "Choose an output folder first.")
            return
        out_dir = Path(self.out_dir.text().strip())
        out_dir.mkdir(parents=True, exist_ok=True)
        self.settings.setValue("out_dir", str(out_dir))
        ext = self.fmt_cb.currentText()
        layout = self.layout_cb.currentText()

        if not self.individual():
            out = out_dir / f"{self._safe(self.file_edit.text())}.{ext}"
            if out.exists() and QMessageBox.question(
                    self, "Overwrite?", f"{out.name} already exists. Overwrite it?") != QMessageBox.Yes:
                return
            try:
                self._save(layout, samples, out)
            except Exception as e:
                QMessageBox.critical(self, "Export failed", str(e))
                return
            self.log.append(f"✓ Saved {out}")
            return

        outs, seen = [], set()
        for s in samples:
            stem = self._safe(s['name'])
            base, k = stem, 2
            while stem.lower() in seen:
                stem = f"{base}_{k}"
                k += 1
            seen.add(stem.lower())
            outs.append(out_dir / f"{stem}.{ext}")
        existing = [o for o in outs if o.exists()]
        if existing and QMessageBox.question(
                self, "Overwrite?", f"{len(existing)} of {len(outs)} files already exist in "
                                    f"{out_dir}. Overwrite them?") != QMessageBox.Yes:
            return
        self.export_btn.setEnabled(False)
        self.pbar.setRange(0, len(samples))
        self.pbar.setValue(0)
        self.pbar.show()
        ok = 0
        for i, (s, out) in enumerate(zip(samples, outs), 1):
            try:
                self._save(layout, [s], out)
                ok += 1
                self.log.append(f"✓ {out.name}")
            except Exception as e:
                self.log.append(f"✗ {s['name']}: {e}")
            self.pbar.setValue(i)
            QApplication.processEvents()
        self.pbar.hide()
        self.export_btn.setEnabled(True)
        QMessageBox.information(self, "Done", f"Saved {ok} of {len(samples)} figure(s) to {out_dir}.")


if __name__ == '__main__':
    app = QApplication(sys.argv)
    app.setStyle('Fusion')
    win = ChromatogramPlotter()
    win.show()
    sys.exit(app.exec_())
