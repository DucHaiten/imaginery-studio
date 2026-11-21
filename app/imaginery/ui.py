"""Native CPU/GPU editor for the same source transactions used by agents.

The viewport only presents retained renderer outputs. Picking always uses the
immutable snapshot that produced the displayed frame, including its camera.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time

from PySide6.QtCore import Qt, QObject, Signal, QTimer, QPointF, QRectF, QSignalBlocker, QEvent
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap, QAction, QKeySequence, QFont, QFontDatabase
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QLabel, QPushButton, QToolButton,
    QVBoxLayout, QHBoxLayout, QGridLayout, QFormLayout, QSplitter, QTabWidget,
    QTreeWidget, QTreeWidgetItem, QLineEdit, QPlainTextEdit, QDoubleSpinBox,
    QSpinBox, QComboBox, QCheckBox, QGroupBox, QScrollArea, QFileDialog,
    QInputDialog, QProgressBar, QSlider, QListWidget, QMenu, QSizePolicy,
    QDialog, QTextBrowser,
)

from .store import ProjectStore, empty_project, evaluate_timeline, new_id, COMMANDS, digest, atomic_json, EXPORT_DEFAULTS
from .jobs import RenderManager
from .file_io import read_bytes, read_text
from .process_utils import process_group_options, terminate_process_tree

ROOT = Path(os.environ.get('IMAGINERY_ROOT', Path(__file__).resolve().parents[2]))
TERMINAL = {'completed', 'completed_stale', 'failed', 'cancelled', 'interrupted', 'validation_failed', 'candidate', 'needs_repair'}

# These operations use durable project state and can run in the existing
# cancellable process owner. Interactive session/recording commands remain in
# the window's service because they own process-local input and Qt capture.
BACKGROUND_COMMANDS = {
    'export.glb', 'export.video', 'project.bundle', 'recipe.run', 'task.run',
    'factory.build', 'factory.invoke', 'reference.calibrate', 'reference.fit',
    'factory.synthesize', 'factory.synthesis_qualify', 'factory.synthesis_invoke',
    'factory.configure_proposer', 'factory.propose',
    'gpu.deform', 'gpu.devices', 'gpu.raster',
    'capability.plan', 'capability.revalidate', 'task.discover', 'task.assess_goal',
    'task.configure_host', 'task.continue',
    'diagnosis.create', 'diagnosis.plan', 'diagnosis.execute', 'diagnosis.repair',
    'reference.evaluate', 'reference.segment', 'reference.match',
    'depth.import', 'depth.estimate', 'reconstruction.triangulate',
    'reconstruction.visual_hull', 'reconstruction.from_images',
    'reconstruction.from_video', 'reconstruction.portrait',
    'geometry.simplify', 'geometry.repair', 'geometry.uv',
    'geometry.intersections', 'geometry.field', 'geometry.refine',
    'geometry.contact', 'geometry.clearance', 'actor.rig', 'actor.skin',
    'actor.ik', 'actor.retarget', 'actor.gait', 'actor.motion_from_video',
    'actor.gait_from_world', 'face.build_rig', 'face.from_video',
    'face.from_audio', 'face.evaluate', 'media.vector', 'media.atlas',
    'media.particles', 'media.audio', 'media.speech', 'media.align',
    'media.features', 'media.transcribe', 'media.forced_align',
    'space.generate', 'space.from_floorplan', 'space.edit', 'space.validate',
    'convergence.run', 'convergence.resume', 'material.fit',
    'material.fit_resume', 'library.capture', 'library.instantiate',
    'library.resolve', 'library.adapt', 'library.migrate',
    'library.verify', 'workflow.observe', 'workflow.check', 'workflow.publish',
}


def service_result_from_output(raw):
    """Decode the final CLI receipt while preserving preceding native logs."""
    decoder = json.JSONDecoder()
    offset = 0
    for line in raw.splitlines(keepends=True):
        candidate = offset + len(line) - len(line.lstrip())
        if line.lstrip().startswith('{'):
            try:
                result, consumed = decoder.raw_decode(raw[candidate:])
                if isinstance(result, dict) and not raw[candidate + consumed:].strip():
                    return result
            except json.JSONDecodeError:
                pass
        offset += len(line)
    raise ValueError('Service process returned no complete JSON result')

def parameter_preview(parameters):
    """Bound the inspector document without changing the authored parameters."""
    compact=False;remaining=512
    def visit(value,depth=0):
        nonlocal compact,remaining
        remaining-=1
        if remaining<0 or depth>8:
            compact=True;return '[Open full JSON editor for this value]'
        if isinstance(value,dict):return {k:visit(v,depth+1) for k,v in value.items()}
        if isinstance(value,list):
            if len(value)>32:
                compact=True;shape=[len(value)]
                if value and isinstance(value[0],list) and all(isinstance(row,list) and len(row)==len(value[0]) for row in value):shape.append(len(value[0]))
                return '[Array '+ ' × '.join(map(str,shape))+'; preserved in source]'
            return [visit(v,depth+1) for v in value]
        if isinstance(value,str) and len(value)>512:
            compact=True;return '[Text: '+str(len(value))+' characters; preserved in source]'
        return value
    preview=visit(parameters)
    return json.dumps(preview,ensure_ascii=False,indent=2),compact

DEFAULT_RECIPE = '''def build(scene):
    # Existing project objects remain editable after this recipe runs.
    wood = scene.pbr("wood_floor_worn", id="recipe_wood", size_m=[2, 2])
    scene.box("recipe_wood_object", [0.9, 0.65, 0.9], wood,
              position=[0, 0, 0.45], bevel=0.025)
    scene.camera([2.2, -3.2, 1.6], [0, 0, 0.45], fov=48)
    return {"created": "recipe_wood_object"}
'''

STYLE = """
QWidget { background:#131923; color:#d9e2ef; font-family:DejaVu Sans; font-size:12px; }
QMainWindow { background:#10151d; }
QToolTip { background:#263448; color:#f2f6fc; border:1px solid #5a718e; padding:5px; }
QLabel#brand { font-size:20px; font-weight:700; color:#eef9f6; }
QLabel#subtitle, QLabel#muted { color:#91a2b8; }
QLabel#frameBadge { color:#99bfb5; padding:5px 9px; background:#182c2a; border-radius:4px; }
QLabel#sourceBadge { color:#91a2b8; padding:4px; }
QPushButton, QToolButton { background:#232e3d; border:1px solid #354357; border-radius:5px; padding:7px 11px; }
QPushButton:hover, QToolButton:hover { background:#304158; border-color:#55708a; }
QPushButton:pressed { background:#192f39; }
QPushButton:disabled { color:#57677c; border-color:#273344; background:#1a2330; }
QPushButton#primary { background:#72d3bc; border-color:#8be7d2; color:#102622; font-weight:700; }
QPushButton#primary:hover { background:#9ce7d5; }
QPushButton#danger { color:#efaaa4; }
QLineEdit, QPlainTextEdit, QSpinBox, QDoubleSpinBox, QComboBox { background:#0f1620; border:1px solid #344255; border-radius:4px; padding:5px; selection-background-color:#386961; }
QLineEdit:focus, QPlainTextEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus { border-color:#70cdb7; }
QComboBox QAbstractItemView { background:#162231; selection-background-color:#365a58; }
QTreeWidget, QListWidget { background:#111922; border:0; alternate-background-color:#151f2b; outline:0; }
QTreeWidget::item, QListWidget::item { min-height:25px; padding:2px; }
QTreeWidget::item:selected, QListWidget::item:selected { background:#264842; color:#e0fff5; }
QHeaderView::section { background:#1b2736; border:0; border-bottom:1px solid #354255; color:#91a2b8; padding:7px; }
QTabWidget::pane { border:1px solid #293749; border-radius:5px; }
QTabBar::tab { background:#16202d; color:#93a5bd; padding:9px 12px; border-bottom:2px solid transparent; }
QTabBar::tab:selected { color:#dff9f1; background:#1e2b39; border-bottom-color:#73d2ba; }
QGroupBox { border:1px solid #2b3a4d; border-radius:5px; margin-top:16px; padding:12px 8px 8px; font-weight:600; }
QGroupBox::title { subcontrol-origin:margin; left:9px; padding:0 4px; color:#a9bacf; }
QSplitter::handle { background:#111822; }
QSplitter::handle:hover { background:#40576b; }
QScrollArea { border:0; }
QScrollBar:vertical { background:#131e29; width:9px; }
QScrollBar::handle:vertical { background:#405267; min-height:28px; border-radius:4px; }
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical { height:0; }
QProgressBar { background:#15202c; border:1px solid #344658; border-radius:4px; text-align:center; min-height:16px; }
QProgressBar::chunk { background:#4e9f8e; border-radius:3px; }
QSlider::groove:horizontal { height:5px; background:#2e3d4f; border-radius:2px; }
QSlider::handle:horizontal { width:11px; margin:-4px 0; background:#8adbc4; border-radius:5px; }
QStatusBar { background:#101820; color:#8fa4bb; }
QMenu { background:#1b2837; border:1px solid #40536a; }
QMenu::item { padding:7px 18px; }
QMenu::item:selected { background:#30544e; }
"""


def button(text, callback=None, name=None, primary=False):
    widget = QPushButton(text)
    if name: widget.setObjectName(name)
    if primary: widget.setObjectName('primary')
    if callback: widget.clicked.connect(callback)
    return widget


def number(value=0, lo=-100000, hi=100000, decimals=3, step=.1, name=None):
    w = QDoubleSpinBox(); w.setRange(lo, hi); w.setDecimals(decimals)
    w.setSingleStep(step); w.setValue(value); w.setKeyboardTracking(False)
    if name: w.setObjectName(name)
    return w


def integer(value=0, lo=1, hi=100000, name=None):
    w = QSpinBox(); w.setRange(lo, hi); w.setValue(value); w.setKeyboardTracking(False)
    if name: w.setObjectName(name)
    return w


def vector(values, name, lo=-100000, hi=100000, labels=('X','Y','Z')):
    pane = QWidget(); layout = QHBoxLayout(pane); layout.setContentsMargins(0,0,0,0); layout.setSpacing(4)
    fields=[]
    for i,value in enumerate(values):
        box=number(value,lo,hi,name=f'{name}_{i}')
        box.setPrefix(labels[i]+' '); box.setMinimumWidth(70); layout.addWidget(box); fields.append(box)
    return pane, fields


def set_vector(fields, values):
    for f,v in zip(fields,values): f.setValue(float(v))


def values(fields): return [f.value() for f in fields]


def scrollable(content):
    scroll=QScrollArea(); scroll.setWidgetResizable(True); scroll.setWidget(content); return scroll


class Bridge(QObject):
    sourceChanged=Signal(object)
    jobChanged=Signal(object)
    pickFinished=Signal(object)
    importFinished=Signal(object)
    exportFinished=Signal(object)
    walkFinished=Signal(object)
    devicesFinished=Signal(object)


class RenderViewport(QWidget):
    pixelClicked=Signal(int,int,int,int)
    boundPixelClicked=Signal(object)
    framePresented=Signal(object)
    navigate=Signal(str,float,float)
    focusRequested=Signal()

    def __init__(self,parent=None):
        super().__init__(parent); self.setObjectName('renderViewport')
        self.setMinimumSize(360,240); self.setFocusPolicy(Qt.StrongFocus); self.setMouseTracking(True)
        self.pixmap=QPixmap(); self.frame_path=None; self.image_rect=QRectF()
        self._pending_presentation=None;self._presentation=None;self._presentation_serial=0;self._press_presentation=None
        self.zoom=1.0; self.offset=QPointF(); self.down=None; self.drag_button=None; self.drag_mode=None
        self.caption='No rendered frame yet'; self.subcaption='Render a preview to inspect the scene.'
        self.setToolTip('Click: select a rendered surface. Right drag: orbit. Middle drag: pan. Wheel: dolly. Alt + wheel: image zoom. WASD: move camera. F: frame selection.')

    def set_frame(self,path,caption='',binding=None):
        try:encoded=read_bytes(path)
        except OSError:return False
        pix=QPixmap();pix.loadFromData(encoded)
        if pix.isNull(): return False
        self._presentation_serial+=1
        self._pending_presentation={'pixmap':pix,'frame_path':str(path),'caption':caption,
            'binding':binding,'generation':self._presentation_serial,'encoded':encoded,
            'sha256':hashlib.sha256(encoded).hexdigest(),'width':pix.width(),'height':pix.height()}
        self.update();return True

    def clear(self):
        self.pixmap=QPixmap();self.frame_path=None;self._pending_presentation=None;self._presentation=None;self._press_presentation=None;self.image_rect=QRectF();self.update()

    def fit_image(self): self.zoom=1.0; self.offset=QPointF(); self.update()

    def paintEvent(self,event):
        p=QPainter(self); p.fillRect(self.rect(),QColor('#0a1017'))
        pending=self._pending_presentation
        pixmap=pending['pixmap'] if pending is not None else self.pixmap
        if pixmap.isNull():
            p.setPen(QColor('#b3c4d8')); p.setFont(QFont('DejaVu Sans',15,QFont.Weight.Medium))
            p.drawText(self.rect().adjusted(20,-15,-20,0),Qt.AlignCenter,self.caption)
            p.setFont(QFont('DejaVu Sans',10)); p.setPen(QColor('#647b95'))
            p.drawText(self.rect().adjusted(20,50,-20,0),Qt.AlignCenter,self.subcaption)
            self.image_rect=QRectF(); return
        scale=min((self.width()-24)/pixmap.width(),(self.height()-24)/pixmap.height())*self.zoom
        w,h=pixmap.width()*scale,pixmap.height()*scale
        self.image_rect=QRectF((self.width()-w)/2+self.offset.x(),(self.height()-h)/2+self.offset.y(),w,h)
        p.setRenderHint(QPainter.SmoothPixmapTransform,True)
        p.drawPixmap(self.image_rect,pixmap,QRectF(pixmap.rect()))
        p.setPen(QPen(QColor('#364957'),1)); p.drawRect(self.image_rect)
        p.end()
        if pending is not None:
            self.pixmap=pixmap;self.frame_path=pending['frame_path'];self.caption=pending['caption']
            self._presentation={k:v for k,v in pending.items() if k not in {'pixmap','caption'}}
            self._pending_presentation=None
            self.framePresented.emit(self._presentation)

    def mousePressEvent(self,event):
        self.setFocus(); self.down=event.position(); self.drag_button=event.button()
        self.drag_mode='orbit' if event.button()==Qt.RightButton or (event.button()==Qt.LeftButton and event.modifiers()&Qt.AltModifier) else 'pan' if event.button()==Qt.MiddleButton else 'pick'
        self._press_presentation=None
        if self.drag_mode=='pick' and self._presentation and self.image_rect.contains(event.position()):
            self._press_presentation={**self._presentation,'image_rect':QRectF(self.image_rect),
                'press_position':[event.position().x(),event.position().y()],
                'device_pixel_ratio':self.devicePixelRatioF()}

    def mouseReleaseEvent(self,event):
        if self.down is None:return
        delta=event.position()-self.down;mode=self.drag_mode;self.down=None
        presentation=self._press_presentation;self._press_presentation=None
        if mode in ('orbit','pan') and delta.manhattanLength()>2:
            self.navigate.emit(mode,delta.x(),delta.y()); return
        if mode=='pick' and delta.manhattanLength()<5 and presentation:
            rect=presentation.pop('image_rect');px,py=presentation['press_position']
            x=(px-rect.left())/rect.width()*presentation['width']
            y=(py-rect.top())/rect.height()*presentation['height']
            if not (0<=x<presentation['width'] and 0<=y<presentation['height']):return
            presentation.update(pixel=[int(x),int(y)],image_rect=[rect.left(),rect.top(),rect.width(),rect.height()],
                release_position=[event.position().x(),event.position().y()])
            self.boundPixelClicked.emit(presentation)
            self.pixelClicked.emit(int(x),int(y),presentation['width'],presentation['height'])

    def wheelEvent(self,event):
        steps=event.angleDelta().y()/120
        if event.modifiers()&Qt.AltModifier:
            self.zoom=max(.2,min(8,self.zoom*math.exp(steps*.15))); self.update()
        else:self.navigate.emit('dolly',steps,0)
        event.accept()

    def keyPressEvent(self,event):
        key=event.key()
        if key==Qt.Key_F:self.focusRequested.emit();return
        keys={Qt.Key_W:(0,1),Qt.Key_S:(0,-1),Qt.Key_A:(-1,0),Qt.Key_D:(1,0),Qt.Key_Q:(0,-1),Qt.Key_E:(0,1)}
        if key in keys:
            x,y=keys[key]; self.navigate.emit('rise' if key in (Qt.Key_Q,Qt.Key_E) else 'move',x,y);return
        super().keyPressEvent(event)


class StudioWindow(QMainWindow):
    def __init__(self,store,manager=None,auto_render=True):
        super().__init__(); self.store=store; self.manager=manager or RenderManager()
        self.bridge=Bridge(); self._updating=False; self._selected_id=None; self._selected_kind=None
        self._inspector_base_revision=None;self._displayed_revision=store.source['revision']
        self.frame_snapshot=None;self.frame_record=None;self.last_pick=None;self.preview_job=None;self._pick_request_serial=0
        self._query_threads=[];self._query_cancel=threading.Event()
        self.playhead=float(store.source.get('timeline',{}).get('time',0)); self.playing=False
        self._timeline_preview=bool(store.source.get('timeline',{}).get('evaluate',False));self.history_jobs={}
        self._last_progress_image={}; self._smoke_path=None; self._smoke_result=None; self._external_error=None
        self.export_jobs={};self._walk_world=None;self._walk_key=None;self._walk_pending=False;self.last_walk=None
        self.setWindowTitle('Imaginery Studio'); self.resize(1600,980); self.setMinimumSize(1120,740)
        self.setStyleSheet(STYLE); self._build()
        for widget in self.inspector_tabs.findChildren(QWidget):
            if isinstance(widget,(QSpinBox,QDoubleSpinBox)):widget.valueChanged.connect(self._track_inspector_edit)
            elif isinstance(widget,QLineEdit):widget.textEdited.connect(self._track_inspector_edit)
            elif isinstance(widget,QPlainTextEdit):widget.textChanged.connect(self._track_inspector_edit)
            elif isinstance(widget,QComboBox):widget.activated.connect(self._track_inspector_edit)
            elif isinstance(widget,QCheckBox):widget.clicked.connect(self._track_inspector_edit)
        self.bridge.sourceChanged.connect(self._source_changed)
        self.bridge.jobChanged.connect(self._job_changed)
        self.bridge.pickFinished.connect(self._pick_finished)
        self.bridge.importFinished.connect(self._import_finished)
        self.bridge.exportFinished.connect(self._export_finished)
        self.bridge.walkFinished.connect(self._walk_finished)
        self.bridge.devicesFinished.connect(self._devices_finished)
        self.manager.subscribe(self.bridge.jobChanged.emit); self._bind_store(store)
        from .service import StudioService
        self.preview_timer=QTimer(self);self.preview_timer.setSingleShot(True);self.preview_timer.timeout.connect(self._auto_preview)
        self.poll_timer=QTimer(self);self.poll_timer.setInterval(750);self.poll_timer.timeout.connect(self._poll);self.poll_timer.start()
        self.play_timer=QTimer(self);self.play_timer.setInterval(33);self.play_timer.timeout.connect(self._play_tick)
        self._sync(); self._load_retained_frame();self._reset_recipe_editor()
        QTimer.singleShot(0,lambda:self.center_split.setSizes([max(300,self.height()-340),205]))
        QTimer.singleShot(0,self.refresh_devices)
        if auto_render and self.frame_record is None:QTimer.singleShot(250,lambda:self.render_scene('preview'))

    def _build(self):
        central=QWidget(); outer=QVBoxLayout(central);outer.setContentsMargins(14,12,14,8);outer.setSpacing(10);self.setCentralWidget(central)
        header=QHBoxLayout();brand=QLabel('IMAGINERY');brand.setObjectName('brand');header.addWidget(brand)
        sub=QLabel('STUDIO  /  NATIVE 3D');sub.setObjectName('subtitle');header.addWidget(sub);header.addStretch()
        self.project_label=QLabel();self.project_label.setObjectName('subtitle');header.addWidget(self.project_label);outer.addLayout(header)
        tools=QHBoxLayout();tools.setSpacing(6)
        self.new_button=button('New',self.new_project,'newProject');tools.addWidget(self.new_button)
        self.open_button=button('Open',self.open_project,'openProject');tools.addWidget(self.open_button)
        self.save_button=button('Save',self.save_current,'saveProject');tools.addWidget(self.save_button)
        self.undo_button=button('Undo',lambda:self.command('undo'),'undo');tools.addWidget(self.undo_button)
        self.redo_button=button('Redo',lambda:self.command('redo'),'redo');tools.addWidget(self.redo_button)
        tools.addSpacing(10);self.preset_combo=QComboBox();self.preset_combo.setMinimumWidth(200);self.preset_combo.setObjectName('presetPicker');tools.addWidget(self.preset_combo)
        self.preset_button=button('Create scene',self.create_preset,'createPreset');tools.addWidget(self.preset_button)
        tools.addStretch();self.live=QCheckBox('Live preview');self.live.setChecked(True);tools.addWidget(self.live)
        self.preview_button=button('Preview',lambda:self.render_scene('preview'),'preview');tools.addWidget(self.preview_button)
        self.render_button=button('Render',lambda:self.render_scene('render'),primary=True);self.render_button.setToolTip('Render using the explicit resolution and samples in Render settings.');tools.addWidget(self.render_button)
        export=QToolButton();export.setText('Export');export.setPopupMode(QToolButton.InstantPopup);menu=QMenu(export)
        menu.addAction('Render final output',lambda:self.render_scene('final'))
        menu.addAction('Save retained PNG…',lambda:self.export_frame('png'))
        menu.addAction('Save retained linear EXR…',lambda:self.export_frame('linear_exr'))
        menu.addSeparator();menu.addAction('Export timeline MP4…',self.export_video);menu.addAction('Export scene GLB…',self.export_glb);menu.addAction('Package project…',self.bundle_project)
        export.setMenu(menu);tools.addWidget(export);outer.addLayout(tools)
        self.main_split=QSplitter(Qt.Horizontal);outer.addWidget(self.main_split,1)
        self.left_tabs=QTabWidget();self.left_tabs.setMinimumWidth(210);self.left_tabs.setMaximumWidth(420)
        self.left_tabs.addTab(self._hierarchy_panel(),'Scene');self.left_tabs.addTab(self._asset_panel(),'Materials');self.main_split.addWidget(self.left_tabs)
        center=QWidget();cv=QVBoxLayout(center);cv.setContentsMargins(4,0,4,0);cv.setSpacing(7)
        view_bar=QHBoxLayout();self.frame_badge=QLabel('No retained frame');self.frame_badge.setObjectName('frameBadge');view_bar.addWidget(self.frame_badge)
        view_bar.addStretch();self.follow=QCheckBox('Follow latest');self.follow.setChecked(True);view_bar.addWidget(self.follow)
        self.navigation_mode=QComboBox();self.navigation_mode.addItems(['Fly','Walk']);self.navigation_mode.setObjectName('navigationMode');self.navigation_mode.setToolTip('Fly: free camera. Walk: capsule sweep against actual scene geometry.');self.navigation_mode.setMaximumWidth(80);view_bar.addWidget(self.navigation_mode)
        self.input_owner=QComboBox();self.input_owner.addItems(['Authoring','Observer','ManualPlay']);self.input_owner.setObjectName('inputOwner');self.input_owner.setToolTip('Observer moves only the viewing camera. ManualPlay owns an isolated physical world.');view_bar.addWidget(self.input_owner);self.input_owner.currentTextChanged.connect(self._input_owner_changed)
        view_bar.addWidget(button('Fit image',lambda:self.viewport.fit_image()));view_bar.addWidget(button('Frame selection',self.frame_selection));cv.addLayout(view_bar)
        self.center_split=QSplitter(Qt.Vertical);self.viewport=RenderViewport();self.center_split.addWidget(self.viewport)
        self.viewport.boundPixelClicked.connect(self.pick_presented_pixel);self.viewport.framePresented.connect(self._frame_presented)
        self.viewport.navigate.connect(self.navigate_camera);self.viewport.focusRequested.connect(self.frame_selection)
        self.bottom_tabs=QTabWidget();self.bottom_tabs.addTab(self._timeline_panel(),'Timeline');self.bottom_tabs.addTab(self._jobs_panel(),'Render queue');self.bottom_tabs.addTab(self._console_panel(),'Commands');self.bottom_tabs.addTab(self._references_panel(),'References')
        self.recipe_panel=self._recipe_panel();self.bottom_tabs.addTab(self.recipe_panel,'Recipes');self.bottom_tabs.currentChanged.connect(self._bottom_tab_changed)
        self.center_split.addWidget(self.bottom_tabs);self.center_split.setStretchFactor(0,5);self.center_split.setStretchFactor(1,1);self.center_split.setSizes([600,210]);cv.addWidget(self.center_split,1)
        self.source_badge=QLabel();self.source_badge.setObjectName('sourceBadge');self.source_badge.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred);cv.addWidget(self.source_badge);self.main_split.addWidget(center)
        self.inspector_tabs=QTabWidget();self.inspector_tabs.setMinimumWidth(310);self.inspector_tabs.setMaximumWidth(470)
        self.inspector_tabs.addTab(scrollable(self._object_panel()),'Object');self.inspector_tabs.addTab(scrollable(self._material_panel()),'Material')
        self.inspector_tabs.addTab(scrollable(self._camera_panel()),'Camera');self.inspector_tabs.addTab(scrollable(self._render_panel()),'Render');self.main_split.addWidget(self.inspector_tabs)
        self.main_split.setSizes([235,1000,345]);self.statusBar().showMessage('Native renderer ready. Project edits are saved as source transactions.')
        for key,fn in [('Ctrl+S',self.save_current),('Ctrl+Z',lambda:self.command('undo')),('Ctrl+Shift+Z',lambda:self.command('redo')),('F5',lambda:self.render_scene('preview'))]:
            action=QAction(self);action.setShortcut(QKeySequence(key));action.triggered.connect(fn);self.addAction(action)
        self._load_presets()

    def _hierarchy_panel(self):
        w=QWidget();v=QVBoxLayout(w);v.setContentsMargins(9,9,9,9)
        self.filter=QLineEdit();self.filter.setPlaceholderText('Filter objects or lights');self.filter.setObjectName('sceneFilter');v.addWidget(self.filter);self.filter.textChanged.connect(self._filter_tree)
        self.tree=QTreeWidget();self.tree.setHeaderHidden(True);self.tree.setObjectName('sceneTree');self.tree.setAlternatingRowColors(True);v.addWidget(self.tree,1);self.tree.currentItemChanged.connect(self._tree_selected)
        row=QHBoxLayout();add=QToolButton();add.setText('+ Add');add.setPopupMode(QToolButton.InstantPopup);menu=QMenu(add)
        for kind in ['box','sphere','cylinder','rectangle']:
            menu.addAction(kind.title(),lambda checked=False,k=kind:self.add_object(k))
        menu.addAction('Area light',lambda:self.command('light.add',{'light':{'name':'Area light','position':[0,0,3],'rotation':[180,0,0],'intensity':15}}));add.setMenu(menu);row.addWidget(add)
        row.addWidget(button('Import model',self.import_model,'importModel'));v.addLayout(row)
        note=QLabel('Stable source objects\nAll edits also work through commands.');note.setObjectName('muted');note.setWordWrap(True);v.addWidget(note);return w

    def _asset_panel(self):
        w=QWidget();v=QVBoxLayout(w);v.setContentsMargins(9,9,9,9)
        text=QLabel('Offline PBR library');text.setStyleSheet('font-weight:700;font-size:14px');v.addWidget(text)
        self.asset_list=QListWidget();self.asset_list.setObjectName('materialLibrary');v.addWidget(self.asset_list,1)
        self.asset_info=QLabel('Select a material to see its source maps.');self.asset_info.setWordWrap(True);self.asset_info.setObjectName('muted');v.addWidget(self.asset_info)
        self.apply_asset_button=button('Apply to selected object',self.apply_library_material,'applyLibraryMaterial');v.addWidget(self.apply_asset_button)
        self.asset_list.currentRowChanged.connect(self._asset_selected)
        self.library={};manifest=ROOT/'assets/library/manifest.json'
        if manifest.exists():
            data=json.loads(manifest.read_text(encoding='utf-8'));self.library={k:a for k,a in data['assets'].items() if a.get('kind')=='pbr_material'}
            for key,a in self.library.items():self.asset_list.addItem(a.get('name',key)+'  ·  '+a.get('resolution',''));self.asset_list.item(self.asset_list.count()-1).setData(Qt.UserRole,key)
        return w

    def _object_panel(self):
        w=QWidget();v=QVBoxLayout(w);v.setContentsMargins(10,8,10,10)
        self.selection_title=QLabel('Select an object');self.selection_title.setStyleSheet('font-size:16px;font-weight:700');v.addWidget(self.selection_title)
        self.selection_id=QLabel();self.selection_id.setObjectName('muted');self.selection_id.setTextInteractionFlags(Qt.TextSelectableByMouse);v.addWidget(self.selection_id)
        self.entity_form=QWidget();form=QFormLayout(self.entity_form);form.setContentsMargins(0,4,0,0)
        form.setRowWrapPolicy(QFormLayout.WrapAllRows)
        self.object_name=QLineEdit();self.object_name.setObjectName('objectName');form.addRow('Name',self.object_name)
        self.visible=QCheckBox('Visible / enabled');form.addRow(self.visible)
        self.entity_vectors={}
        for key,label,default in [('position','Position · m',[0,0,0]),('rotation','Rotation · °',[0,0,0]),('scale','Scale',[1,1,1])]:
            box,fields=vector(default,'entity_'+key,lo=.0001 if key=='scale' else -100000);self.entity_vectors[key]=fields;form.addRow(label,box)
        self.entity_material=QComboBox();self.entity_material.setObjectName('entityMaterial');form.addRow('Material',self.entity_material)
        self.parameters=QPlainTextEdit('{}');self.parameters.setObjectName('entityParameters');self.parameters.setMaximumHeight(150);self.parameters.setToolTip('Editable procedural source parameters. Large arrays appear as a read-only summary.');form.addRow('Source parameters',self.parameters)
        self.parameters_compact=False;self.parameter_hint=QLabel();self.parameter_hint.setObjectName('muted');self.parameter_hint.setWordWrap(True);form.addRow(self.parameter_hint)
        self.edit_parameters_button=button('Open full JSON editor',self.edit_parameters,'editParameters');form.addRow(self.edit_parameters_button)
        self.geometry_path=QLineEdit();self.geometry_path.setReadOnly(True);form.addRow('Geometry',self.geometry_path)
        self.light_group=QGroupBox('Light');lf=QFormLayout(self.light_group)
        self.light_type=QComboBox();self.light_type.addItems(['area','point','directional']);lf.addRow('Type',self.light_type)
        self.light_intensity=number(10,0,100000,3);lf.addRow('Intensity',self.light_intensity)
        box,self.light_color=vector([1,1,1],'light_color',0,1,('R','G','B'));lf.addRow('Color',box)
        box,self.light_size=vector([2,2],'light_size',.001,10000,('W','H'));lf.addRow('Size · m',box)
        form.addRow(self.light_group);v.addWidget(self.entity_form)
        self.apply_object_button=button('Apply object changes',self.apply_object,'applyObject');v.addWidget(self.apply_object_button)
        actions=QHBoxLayout();self.duplicate_button=button('Duplicate',self.duplicate_object,'duplicateObject');actions.addWidget(self.duplicate_button);self.remove_button=button('Remove',self.remove_object,'removeObject');self.remove_button.setObjectName('danger');actions.addWidget(self.remove_button);v.addLayout(actions)
        self.pick_info=QLabel('Click a rendered surface to select its source object.');self.pick_info.setWordWrap(True);self.pick_info.setObjectName('muted');v.addWidget(self.pick_info);v.addStretch();return w

    def _material_panel(self):
        w=QWidget();v=QVBoxLayout(w);v.setContentsMargins(10,8,10,10);form=QFormLayout();form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        fallback_hint=QLabel('Base color, roughness, metallic and opacity are fallback values. Each is used when its texture map is absent.');fallback_hint.setObjectName('muted');fallback_hint.setWordWrap(True);v.addWidget(fallback_hint)
        self.material_picker=QComboBox();self.material_picker.setObjectName('materialPicker');form.addRow('Material',self.material_picker);self.material_picker.currentIndexChanged.connect(self._material_selected)
        self.material_name=QLineEdit();form.addRow('Name',self.material_name)
        self.material_type=QComboBox();self.material_type.addItems(['principled','diffuse','metal','glass','water','skin','hair','leaf','emissive']);form.addRow('Surface',self.material_type)
        box,self.material_color=vector([.5,.5,.5],'material_color',0,1,('R','G','B'));form.addRow('Base color',box)
        self.material_scalars={}
        for key,title,default,lo,hi in [('roughness','Roughness',.5,0,1),('metallic','Metallic',0,0,1),('ior','IOR',1.5,1.0001,5),('clearcoat','Clearcoat',0,0,1),('anisotropic','Anisotropy',0,0,1),('sheen','Sheen',0,0,1),('opacity','Opacity',1,0,1),('transmission','Transmission',0,0,1)]:
            spin=number(default,lo,hi,3,.05,'material_'+key);self.material_scalars[key]=spin;form.addRow(title,spin)
        v.addLayout(form);maps=QGroupBox('Texture maps');mf=QFormLayout(maps);self.texture_fields={}
        for key in ['base_color','roughness','normal','bump','opacity','metallic']:
            row=QWidget();layout=QHBoxLayout(row);layout.setContentsMargins(0,0,0,0);field=QLineEdit();field.setPlaceholderText('No map');field.setObjectName('texture_'+key);layout.addWidget(field);browse=button('…',lambda checked=False,k=key:self.choose_texture(k));browse.setMaximumWidth(30);layout.addWidget(browse);self.texture_fields[key]=field;mf.addRow(key.replace('_',' ').title(),row)
        v.addWidget(maps)
        gains=QGroupBox('Texture map gains');gf=QFormLayout(gains);gf.setRowWrapPolicy(QFormLayout.WrapAllRows)
        hint=QLabel('Multiply the mapped values. A gain of 1 preserves the source map.');hint.setWordWrap(True);hint.setObjectName('muted');gf.addRow(hint)
        box,self.texture_factor_color=vector([1,1,1],'texture_factor_base_color',0,100000,('R','G','B'));gf.addRow('Base color gain',box)
        self.texture_factor_scalars={}
        for key,title in [('roughness','Roughness gain'),('metallic','Metallic gain'),('opacity','Opacity gain')]:
            spin=number(1,0,100000,3,.05,'texture_factor_'+key);self.texture_factor_scalars[key]=spin;gf.addRow(title,spin)
        v.addWidget(gains);self.material_advanced=QPlainTextEdit('{}');self.material_advanced.setMaximumHeight(135);self.material_advanced.setToolTip('Additional native, medium, texture_scale and field properties. JSON object.');v.addWidget(QLabel('Additional material properties'));v.addWidget(self.material_advanced)
        v.addWidget(button('Apply material changes',self.apply_material,'applyMaterial'));v.addStretch();return w

    def _camera_panel(self):
        w=QWidget();v=QVBoxLayout(w);v.setContentsMargins(10,8,10,10);form=QFormLayout();form.setRowWrapPolicy(QFormLayout.WrapAllRows);self.camera_vectors={}
        self.camera_views=QComboBox();self.camera_views.setObjectName('cameraViews');self.camera_views.addItem('Scene camera views',None);v.addWidget(self.camera_views);v.addWidget(button('Use camera view',self.apply_camera_view,'applyCameraView'))
        for key,title,default in [('position','Position · m',[7,-10,5]),('target','Look at · m',[0,0,1.5]),('up','Up',[0,0,1])]:
            box,fields=vector(default,'camera_'+key);self.camera_vectors[key]=fields;form.addRow(title,box)
        self.camera_scalars={}
        for key,title,default,lo,hi in [('fov','Field of view · °',52,5,150),('aperture_radius','Aperture radius · m',0,0,.5),('focus_distance','Focus distance · m',10,.001,100000),('exposure','Exposure · EV',0,-20,20),('distortion','Lens distortion',0,-.4,.4),('chromatic_aberration','Chromatic aberration',0,0,.05),('grain','Grain',0,0,.2),('vignette','Vignette',0,0,1),('contrast','Contrast',1,.1,4),('shutter','Shutter · video seconds',0,0,10)]:
            spin=number(default,lo,hi,4 if key in ['aperture_radius','chromatic_aberration','shutter'] else 3,.05,'camera_'+key);self.camera_scalars[key]=spin;form.addRow(title,spin)
        self.camera_scalars['shutter'].setToolTip('Exposure interval for temporal sampling in timeline video exports. Still renders use the selected instant.')
        self.camera_profile=QComboBox();self.camera_profile.addItems(['neutral','bodycam','cinematic']);self.camera_profile.currentTextChanged.connect(self._camera_profile_changed);form.addRow('Display profile',self.camera_profile);v.addLayout(form)
        self.profile_hint=QLabel();self.profile_hint.setObjectName('muted');self.profile_hint.setWordWrap(True);v.addWidget(self.profile_hint)
        v.addWidget(button('Apply camera',self.apply_camera,'applyCamera'))
        tip=QLabel('Viewport controls\nRight drag: orbit   Middle drag: pan\nWheel: dolly   WASD: move   Q/E: height\nF: frame selection   Alt + wheel: image zoom');tip.setWordWrap(True);tip.setObjectName('muted');v.addWidget(tip)
        env=QGroupBox('Environment');ef=QFormLayout(env);ef.setRowWrapPolicy(QFormLayout.WrapLongRows);self.env_type=QComboBox();self.env_type.addItems(['constant','envmap']);ef.addRow('Type',self.env_type)
        self.env_strength=number(.5,0,100000,3);ef.addRow('Strength',self.env_strength)
        box,self.env_color=vector([.5,.62,.8],'env_color',0,100,('R','G','B'));ef.addRow('Color',box)
        self.env_path=QLineEdit();ef.addRow('HDRI path',self.env_path)
        self.env_rotation=number(0,-3600,3600,1,5);ef.addRow('Rotation · °',self.env_rotation)
        self.hdri_picker=QComboBox();self.hdri_picker.addItem('Choose offline HDRI…',None)
        manifest=ROOT/'assets/library/manifest.json'
        if manifest.exists():
            for aid,a in json.loads(manifest.read_text(encoding='utf-8'))['assets'].items():
                if a.get('kind')=='environment':self.hdri_picker.addItem(a['name'],a)
        ef.addRow('Library',self.hdri_picker);ef.addRow(button('Use library HDRI',self.apply_hdri));ef.addRow(button('Apply environment',self.apply_environment));v.addWidget(env);v.addStretch();return w

    def _render_panel(self):
        w=QWidget();v=QVBoxLayout(w);v.setContentsMargins(10,8,10,10);form=QFormLayout();self.render_fields={}
        self.render_device=QComboBox();self.render_device.setObjectName('renderDevice')
        self.render_device.addItem('Automatic device',{'backend':'auto','device':'auto'})
        self.render_device.setToolTip('Choose a native renderer and device. Explicit GPU selections report an error if unavailable.')
        form.addRow('Render device',self.render_device)
        self.device_refresh_button=button('Refresh devices',self.refresh_devices,'refreshDevices');form.addRow(self.device_refresh_button)
        self.device_info=QLabel('Detecting native render devices…');self.device_info.setWordWrap(True);form.addRow(self.device_info)
        for key,title,default,lo,hi in [('width','Width · px',960,16,16384),('height','Height · px',540,16,16384),('spp','Samples per pixel',32,1,65536),('max_depth','Path depth',12,1,128),('batch_spp','Samples per batch',8,1,1024),('tile_size','Tile size',512,16,4096),('seed','Seed',1,0,2147483647)]:
            spin=integer(default,lo,hi,'render_'+key);self.render_fields[key]=spin;form.addRow(title,spin)
        self.integrator=QComboBox();self.integrator.addItems(['path','volpath']);form.addRow('Integrator',self.integrator)
        self.denoise=QCheckBox('Denoise');form.addRow(self.denoise);v.addLayout(form);v.addWidget(button('Apply render settings',self.apply_render,'applyRender'))
        final=QGroupBox('Final image output');ff=QFormLayout(final);self.export_fields={}
        for key,title,default in [('image_width','Width · px',3840),('image_height','Height · px',2160),('image_spp','Samples per pixel',256)]:
            spin=integer(default,1,65536,'export_'+key);self.export_fields[key]=spin;ff.addRow(title,spin)
        v.addWidget(final);video=QGroupBox('Video output');vf=QFormLayout(video)
        for key,title in [('video_width','Video width · px'),('video_height','Video height · px'),('video_spp','Video samples per pixel'),('fps','Frame rate · fps')]:
            spin=integer(EXPORT_DEFAULTS[key],1,65536,'export_'+key);self.export_fields[key]=spin;vf.addRow(title,spin)
        self.export_duration=number(EXPORT_DEFAULTS['duration'],.1,86400,2);vf.addRow('Video duration · s',self.export_duration)
        self.video_reconstruction=QComboBox();self.video_reconstruction.setObjectName('videoReconstruction')
        self.video_reconstruction.addItem('R2 temporal stability','r2')
        self.video_reconstruction.addItem('OIDN per frame','oidn')
        self.video_reconstruction.addItem('Raw native samples','off')
        self.video_reconstruction.setToolTip('R2 follows scene surfaces between frames to reduce noise and flicker. Output stays at the selected native resolution.')
        vf.addRow('Noise and flicker',self.video_reconstruction)
        self.video_temporal_samples=integer(4,2,32,'videoTemporalSamples');vf.addRow('Shutter samples',self.video_temporal_samples)
        self.video_warmup_frames=integer(4,0,32,'videoWarmupFrames');vf.addRow('Stability warm-up frames',self.video_warmup_frames)
        v.addWidget(video)
        self.export_save_button=button('Save output settings',self.apply_exports,'saveOutputSettings');v.addWidget(self.export_save_button)
        note=QLabel('Preview uses the same native scene and materials at 480 × 270, 8 samples. Render and final output use the explicit settings above. Each job retains PNG, linear EXR and its source snapshot.');note.setWordWrap(True);note.setObjectName('muted');v.addWidget(note);v.addStretch();return w

    def refresh_devices(self):
        self.device_refresh_button.setEnabled(False);self.device_info.setText('Detecting native render devices…')
        def discover():
            try:
                from .devices import device_report
                report=device_report(refresh=True)
            except Exception as exc:report={'devices':[],'error':str(exc)}
            self.bridge.devicesFinished.emit(report)
        threading.Thread(target=discover,daemon=True).start()

    def _devices_finished(self,report):
        self.device_refresh_button.setEnabled(True);self.render_device.clear()
        self.render_device.addItem('Automatic device',{'backend':'auto','device':'auto'})
        for item in report.get('devices',[]):
            if item.get('available'):
                self.render_device.addItem(item['label'],{'backend':item['backend'],'device':item['device']})
        self._sync_render_device()
        count=sum(item.get('available',False) for item in report.get('devices',[]))
        self.device_info.setText(str(count)+' available native devices. Apply settings to save the selection.' if count else report.get('error','No native renderer is available.'))
        self.device_info.setToolTip(json.dumps(report,ensure_ascii=False,indent=2))

    def _sync_render_device(self):
        settings=self.store.source.get('render',{});chosen={key:settings.get(key,'auto') for key in ('backend','device')}
        for i in range(self.render_device.count()):
            if self.render_device.itemData(i)==chosen:
                self.render_device.setCurrentIndex(i);return
        self.render_device.addItem(chosen['backend']+' / '+chosen['device']+' (saved selection)',chosen)
        self.render_device.setCurrentIndex(self.render_device.count()-1)

    def _timeline_panel(self):
        w=QWidget();v=QVBoxLayout(w);v.setContentsMargins(10,8,10,8);row=QHBoxLayout()
        self.play_button=button('Play',self.toggle_play,'playTimeline');row.addWidget(self.play_button)
        self.pose_label=QLabel('Source pose');self.pose_label.setObjectName('muted');self.pose_label.setToolTip('Source pose uses editable transforms. Scrubbing or playing evaluates keyframes.');row.addWidget(self.pose_label)
        self.time_spin=number(0,0,86400,3,.1,'timelineTime');self.time_spin.setSuffix(' s');self.time_spin.setMaximumWidth(110);row.addWidget(self.time_spin)
        self.timeline_slider=QSlider(Qt.Horizontal);self.timeline_slider.setObjectName('timelineSlider');row.addWidget(self.timeline_slider,1)
        self.duration_spin=number(15,.1,86400,2,1,'timelineDuration');self.duration_spin.setPrefix('Length ');self.duration_spin.setSuffix(' s');self.duration_spin.setMaximumWidth(135);row.addWidget(self.duration_spin)
        self.fps_spin=integer(30,1,240,'timelineFps');self.fps_spin.setSuffix(' fps');self.fps_spin.setMaximumWidth(90);row.addWidget(self.fps_spin)
        row.addWidget(button('Set',self.apply_timeline));v.addLayout(row)
        self.timeline_slider.valueChanged.connect(self._slider_changed);self.time_spin.valueChanged.connect(self.seek)
        row=QHBoxLayout();self.key_target=QComboBox();self.key_target.setMinimumWidth(140);row.addWidget(self.key_target)
        self.key_property=QComboBox();self.key_property.setEditable(True);self.key_property.addItems(['position','rotation','scale','target','fov','exposure','intensity']);row.addWidget(self.key_property)
        self.key_button=button('Add key',self.add_key,'addKey');row.addWidget(self.key_button);row.addWidget(button('Remove key',self.remove_key,'removeKey'));row.addStretch();row.addWidget(button('Render this time',lambda:self.render_scene('preview')));v.addLayout(row)
        self.clip_controls=QWidget();clips=QHBoxLayout(self.clip_controls);clips.setContentsMargins(0,0,0,0);clips.addWidget(QLabel('Clip'))
        self.clip_binding=QComboBox();self.clip_binding.setObjectName('clipBinding');self.clip_binding.setMinimumWidth(110);clips.addWidget(self.clip_binding)
        self.clip_picker=QComboBox();self.clip_picker.setObjectName('clipPicker');self.clip_picker.setMinimumWidth(125);clips.addWidget(self.clip_picker,1)
        self.clip_start=number(0,0,86400,2,.1,'clipStart');self.clip_start.setPrefix('Start ');self.clip_start.setSuffix(' s');self.clip_start.setMaximumWidth(115);clips.addWidget(self.clip_start)
        self.clip_speed=number(1,.01,20,2,.1,'clipSpeed');self.clip_speed.setPrefix('Speed ');self.clip_speed.setMaximumWidth(110);clips.addWidget(self.clip_speed)
        self.clip_loop=QCheckBox('Loop');clips.addWidget(self.clip_loop);self.clip_enabled=QCheckBox('On');clips.addWidget(self.clip_enabled);clips.addWidget(button('Apply clip',self.apply_clip,'applyClip'));v.addWidget(self.clip_controls);self.clip_binding.currentIndexChanged.connect(self._clip_selected)
        self.track_tree=QTreeWidget();self.track_tree.setHeaderLabels(['Target','Property','Key times · s']);self.track_tree.setRootIsDecorated(False);self.track_tree.setObjectName('timelineTracks');self.track_tree.setColumnWidth(0,160);self.track_tree.setColumnWidth(1,110);v.addWidget(self.track_tree,1)
        return w

    def _jobs_panel(self):
        w=QWidget();v=QVBoxLayout(w);v.setContentsMargins(9,8,9,8);self.job_tree=QTreeWidget();self.job_tree.setObjectName('renderQueue');self.job_tree.setHeaderLabels(['Status','Source','Image','Samples','Elapsed','Job']);self.job_tree.setRootIsDecorated(False);self.job_tree.setColumnWidth(0,125);self.job_tree.setColumnWidth(1,65);self.job_tree.setColumnWidth(2,90);self.job_tree.setColumnWidth(3,70);self.job_tree.setColumnWidth(4,75);self.job_tree.itemDoubleClicked.connect(lambda item,col:self.show_job(item.data(0,Qt.UserRole)));v.addWidget(self.job_tree,1)
        row=QHBoxLayout();self.progress=QProgressBar();self.progress.setRange(0,1000);self.progress.setValue(0);row.addWidget(self.progress,1);row.addWidget(button('Show frame',self.show_selected_job));self.cancel_button=button('Cancel selected',self.cancel_selected_job,'cancelRender');row.addWidget(self.cancel_button);v.addLayout(row);return w

    def _console_panel(self):
        w=QWidget();v=QVBoxLayout(w);v.setContentsMargins(9,7,9,7)
        self.command_input=QPlainTextEdit();self.command_input.setObjectName('commandInput');self.command_input.setPlaceholderText('{"name":"entity.update","args":{"id":"object_id","patch":{"position":[0,0,1]}}}');self.command_input.setMaximumHeight(65);v.addWidget(self.command_input)
        row=QHBoxLayout();row.addWidget(button('Run JSON command',self.run_console,'runCommand'));row.addWidget(button('Show available commands',self.show_commands));note=QLabel('Source operations for you or a connected agent');note.setObjectName('muted');row.addWidget(note);row.addStretch();v.addLayout(row)
        self.console=QPlainTextEdit();self.console.setObjectName('commandLog');self.console.setReadOnly(True);self.console.setMaximumBlockCount(1000);self.console.setFont(QFont('DejaVu Sans Mono',10));v.addWidget(self.console,1);return w

    def _references_panel(self):
        w=QWidget();layout=QHBoxLayout(w);layout.setContentsMargins(9,7,9,7);left=QVBoxLayout();self.reference_list=QListWidget();self.reference_list.setMaximumWidth(230);self.reference_list.currentRowChanged.connect(self._reference_selected);left.addWidget(self.reference_list);left.addWidget(button('Add reference image',self.add_reference));layout.addLayout(left)
        self.reference_image=QLabel('Reference images are kept separate from rendered frames.');self.reference_image.setObjectName('muted');self.reference_image.setWordWrap(True);self.reference_image.setAlignment(Qt.AlignCenter);self.reference_image.setMinimumWidth(200);layout.addWidget(self.reference_image,1);return w

    def _recipe_panel(self):
        panel=QWidget();layout=QVBoxLayout(panel);layout.setContentsMargins(9,7,9,7);row=QHBoxLayout()
        self.recipe_path=QLineEdit('recipes/main.py');self.recipe_path.setObjectName('recipePath');row.addWidget(self.recipe_path,1)
        row.addWidget(button('Open',self.open_recipe,'openRecipe'));row.addWidget(button('Save',self.save_recipe,'saveRecipe'));self.recipe_run_button=button('Run recipe',self.run_recipe,'runRecipe');row.addWidget(self.recipe_run_button);layout.addLayout(row)
        self.recipe_editor=QPlainTextEdit();self.recipe_editor.setObjectName('recipeEditor');self.recipe_editor.setFont(QFont('DejaVu Sans Mono',10));self.recipe_editor.setStyleSheet('QPlainTextEdit { font-family:DejaVu Sans Mono; font-size:12px; }');self.recipe_editor.setLineWrapMode(QPlainTextEdit.NoWrap);self.recipe_editor.setTabStopDistance(self.recipe_editor.fontMetrics().horizontalAdvance('    '));self.recipe_editor.textChanged.connect(self._recipe_changed);layout.addWidget(self.recipe_editor,1)
        self.recipe_status=QLabel('Python source runs only when you choose Run recipe.');self.recipe_status.setObjectName('muted');layout.addWidget(self.recipe_status)
        help_text=QLabel('build(scene): material · pbr · box · wall · light · import_asset · camera  |  <a href="recipe-api" style="color:#8dddc8">Recipe API</a>');help_text.setObjectName('muted');help_text.setWordWrap(True);help_text.linkActivated.connect(self.show_recipe_help);layout.addWidget(help_text);return panel

    def _bottom_tab_changed(self,index):
        if self.bottom_tabs.widget(index) is self.recipe_panel:
            total=sum(self.center_split.sizes());self.center_split.setSizes([max(230,total-330),330])

    def _recipe_changed(self):
        self.recipe_status.setText('Modified Python source. Save or Run recipe to keep it in this project.')

    def _reset_recipe_editor(self):
        folder=self.store.project_dir/'recipes';path=folder/'main.py'
        if not path.is_file():path=next(iter(sorted(folder.glob('*.py'))),path)
        self.recipe_path.setText(str(path.relative_to(self.store.project_dir)))
        with QSignalBlocker(self.recipe_editor):self.recipe_editor.setPlainText(path.read_text(encoding='utf-8') if path.is_file() else DEFAULT_RECIPE)
        self.recipe_status.setText('Loaded '+path.name if path.is_file() else 'New Python recipe. Run applies one undoable source change.')

    def _recipe_target(self):
        root=self.store.project_dir.resolve();folder=root/'recipes';value=self.recipe_path.text().strip() or 'recipes/main.py';path=Path(value)
        if not path.is_absolute():path=root/path if path.parts[0]=='recipes' else folder/path
        path=path.resolve()
        if not path.is_relative_to(folder) or path.suffix.lower()!='.py':raise ValueError('Save a .py file inside this project’s recipes folder.')
        return path

    def save_recipe(self):
        try:
            path=self._recipe_target();path.parent.mkdir(parents=True,exist_ok=True);text=self.recipe_editor.toPlainText();temporary=path.with_name(path.name+'.saving');temporary.write_text(text,encoding='utf-8');os.replace(temporary,path)
            local=str(path.relative_to(self.store.project_dir));self.recipe_path.setText(local)
            self.recipe_status.setText('Saved '+local);return path
        except Exception as exc:self.report_error('Save recipe',exc);return None

    def open_recipe(self):
        selected,_=QFileDialog.getOpenFileName(self,'Open Python recipe',str(self.store.project_dir/'recipes'),'Python (*.py)')
        if not selected:return
        try:
            source=Path(selected).resolve();folder=(self.store.project_dir/'recipes').resolve();folder.mkdir(parents=True,exist_ok=True)
            if source.is_relative_to(folder):target=source
            else:
                target=folder/source.name;n=1
                while target.exists():target=folder/(source.stem+'_'+str(n)+'.py');n+=1
                shutil.copy2(source,target)
            self.recipe_path.setText(str(target.relative_to(self.store.project_dir)))
            with QSignalBlocker(self.recipe_editor):self.recipe_editor.setPlainText(target.read_text(encoding='utf-8'))
            self.save_recipe();self.recipe_status.setText('Opened '+target.name+' without executing it.')
        except Exception as exc:self.report_error('Open recipe',exc)

    def run_recipe(self):
        path=self.save_recipe()
        if path is None:return
        jid=self.start_export('recipe.run',{'path':str(path.relative_to(self.store.project_dir))});self.recipe_status.setText('Running '+path.name+' · '+jid);return jid

    def save_current(self):
        if self.bottom_tabs.currentWidget() is self.recipe_panel:self.save_recipe()
        return self.command('project.save')

    def show_recipe_help(self,*args):
        path=ROOT/'docs/RECIPE_API.md'
        if not path.is_file():self.report_error('Recipe API','Documentation file is unavailable.');return
        dialog=QDialog(self);dialog.setWindowTitle('Imaginery Recipe API');dialog.resize(850,650);layout=QVBoxLayout(dialog);text=QTextBrowser();text.setMarkdown(path.read_text(encoding='utf-8'));layout.addWidget(text);layout.addWidget(button('Close',dialog.close));dialog.show();self.recipe_help_window=dialog

    def _bind_store(self,store):
        if hasattr(self,'service'):self.service.session.close()
        if hasattr(self,'service') and self.service.recording.status().get('status')=='recording':
            self.service.recording.stop()
        self.store=store
        from .service import StudioService
        self.service=StudioService(store,self.manager)
        self.service.recording.attach_widget(self)
        store.subscribe(lambda e,sid=store.source['id']:self.bridge.sourceChanged.emit({**e,'project_id':sid}))
        self.manager.attach_project(store.project_dir)
        self.manager.set_current_revision(store.source['revision'],store.source['id'])
        self.history_jobs={j['id']:j for j in self.manager.list_jobs(store.project_dir)}

    def _sync(self):
        self._updating=True
        try:
            s=self.store.snapshot();self._displayed_revision=s['revision'];self.project_label.setText(f'{s["name"]}  /  r{s["revision"]}')
            self.setWindowTitle(s['name']+' · Imaginery Studio');self.undo_button.setEnabled(bool(self.store.history));self.redo_button.setEnabled(bool(self.store.redo_stack))
            selected=s.get('selection',[])
            if selected:self._selected_id=selected[0];self._selected_kind='entity' if any(e['id']==self._selected_id for e in s['entities']) else 'light'
            self.tree.clear();entities=QTreeWidgetItem(['Objects  ·  '+str(len(s['entities']))]);self.tree.addTopLevelItem(entities);lights=QTreeWidgetItem(['Lights  ·  '+str(len(s['lights']))]);self.tree.addTopLevelItem(lights);selected_item=None
            for parent,kind,items in [(entities,'entity',s['entities']),(lights,'light',s['lights'])]:
                for e in items:
                    item=QTreeWidgetItem([e.get('name',e['id'])]);item.setData(0,Qt.UserRole,{'kind':kind,'id':e['id']});item.setToolTip(0,e['id']+' · '+e.get('kind',e.get('type','')));parent.addChild(item)
                    if not e.get('visible',e.get('enabled',True)):item.setForeground(0,QColor('#62738a'))
                    if self._selected_id==e['id']:selected_item=item
            camera=QTreeWidgetItem(['Camera']);camera.setData(0,Qt.UserRole,{'kind':'camera','id':'camera'});self.tree.addTopLevelItem(camera);self.tree.expandAll()
            if self._selected_kind=='camera':selected_item=camera
            if selected_item:self.tree.setCurrentItem(selected_item)
            self._filter_tree(self.filter.text());self._sync_inspector(s)
            for key,fields in self.camera_vectors.items():set_vector(fields,s['camera'].get(key,[0,0,1]))
            current_view=self.camera_views.currentData();current_id=current_view.get('id') if isinstance(current_view,dict) else None;self.camera_views.clear();self.camera_views.addItem('Scene camera views',None)
            for annotation in s.get('annotations',[]):
                if annotation.get('kind')!='camera_presets':continue
                for i,view in enumerate(annotation.get('views',[])):
                    camera=copy.deepcopy(view.get('camera') or {k:view[k] for k in ['position','target','up','fov','exposure','profile','aperture_radius','focus_distance'] if k in view})
                    identity=view.get('id',view.get('name',str(i)));self.camera_views.addItem(view.get('name',view.get('id','View '+str(i+1))),{'id':identity,'camera':camera})
                    if identity==current_id:self.camera_views.setCurrentIndex(self.camera_views.count()-1)
            for key,w in self.camera_scalars.items():w.setValue(float(s['camera'].get(key,1 if key=='contrast' else 0)))
            self.camera_profile.setCurrentText(s['camera'].get('profile','neutral'));self._update_profile_hint()
            env=s['environment'];self.env_type.setCurrentText(env.get('type','constant'));self.env_strength.setValue(env.get('strength',1));set_vector(self.env_color,env.get('color',[1,1,1]));self.env_path.setText(env.get('path',''));self.env_rotation.setValue(env.get('rotation_z',0))
            for key,w in self.render_fields.items():w.setValue(int(s['render'].get(key,w.value())))
            self.integrator.setCurrentText(s['render'].get('integrator','path'));self.denoise.setChecked(bool(s['render'].get('denoise',False)))
            self._sync_render_device()
            for key,w in self.export_fields.items():w.setValue(int(s.get('exports',{}).get(key,EXPORT_DEFAULTS[key])))
            self.export_duration.setValue(s.get('exports',{}).get('duration',EXPORT_DEFAULTS['duration']))
            self.video_reconstruction.setCurrentIndex(max(0,self.video_reconstruction.findData(s.get('exports',{}).get('video_reconstruction','r2'))))
            self.video_temporal_samples.setValue(int(s.get('exports',{}).get('video_temporal_samples',4)))
            self.video_warmup_frames.setValue(int(s.get('exports',{}).get('video_warmup_frames',4)))
            self._sync_timeline(s);self._sync_references(s);self._sync_badges()
        finally:self._updating=False

    def _sync_inspector(self,s):
        obj=next((e for e in s['entities']+s['lights'] if e['id']==self._selected_id),None)
        islight=obj is not None and obj in s['lights'];self.entity_form.setEnabled(obj is not None)
        self.apply_object_button.setEnabled(obj is not None);self.duplicate_button.setEnabled(obj is not None and not islight);self.remove_button.setEnabled(obj is not None)
        self.light_group.setVisible(islight);self.entity_material.setEnabled(not islight);self.parameters.setEnabled(not islight);self.edit_parameters_button.setEnabled(obj is not None and not islight)
        self.selection_title.setText(obj.get('name',obj['id']) if obj else 'Camera' if self._selected_kind=='camera' else 'Select an object');self.selection_id.setText(obj['id'] if obj else '')
        oldmat=self.material_picker.currentData();self.material_picker.clear();self.entity_material.clear()
        for mid,mat in s['materials'].items():
            self.material_picker.addItem(mat.get('name',mid),mid);self.entity_material.addItem(mat.get('name',mid),mid)
        if obj:
            self.object_name.setText(obj.get('name',''));self.visible.setChecked(obj.get('visible',obj.get('enabled',True)))
            for key,fields in self.entity_vectors.items():set_vector(fields,obj.get(key,[1,1,1] if key=='scale' else [0,0,0]))
            preview,self.parameters_compact=parameter_preview(obj.get('params',{}));self.parameters.setReadOnly(self.parameters_compact);self.parameters.setPlainText(preview)
            self.parameter_hint.setText('Read-only summary. Object changes preserve every source parameter. Open the full editor to edit arrays.' if self.parameters_compact else 'JSON source parameters. Apply object changes commits these edits.')
            self.geometry_path.setText(obj.get('geometry',{}).get('path','Procedural / native primitive'))
            if islight:
                self.light_type.setCurrentText(obj.get('type','area'));self.light_intensity.setValue(obj.get('intensity',10));set_vector(self.light_color,obj.get('color',[1,1,1]));set_vector(self.light_size,obj.get('size',[2,2]))
            else:oldmat=obj.get('material','default');self.entity_material.setCurrentIndex(max(0,self.entity_material.findData(oldmat)))
        self.material_picker.setCurrentIndex(max(0,self.material_picker.findData(oldmat)));self._load_material()

    def _load_material(self):
        mid=self.material_picker.currentData();mat=self.store.source['materials'].get(mid)
        if not mat:return
        self.material_name.setText(mat.get('name',mid));self.material_type.setCurrentText(mat.get('type','principled'));set_vector(self.material_color,mat.get('base_color',[.5,.5,.5]))
        for key,w in self.material_scalars.items():w.setValue(mat.get(key,1.5 if key=='ior' else 1 if key=='opacity' else .5 if key=='roughness' else 0))
        for key,field in self.texture_fields.items():
            value=mat.get('textures',{}).get(key,'');field.setText(value.get('path','') if isinstance(value,dict) else value)
        factors=mat.get('texture_factors',{});base_gain=factors.get('base_color',[1,1,1]);set_vector(self.texture_factor_color,[base_gain]*3 if isinstance(base_gain,(int,float)) else base_gain)
        for key,field in self.texture_factor_scalars.items():field.setValue(factors.get(key,1))
        extras={k:v for k,v in mat.items() if k not in {'id','name','type','base_color','textures','texture_factors',*self.material_scalars}}
        self.material_advanced.setPlainText(json.dumps(extras,indent=2))

    def _material_selected(self,*args):
        if not self._updating:self._load_material()

    def _sync_timeline(self,s):
        timeline=s['timeline'];self.duration_spin.setValue(timeline.get('duration',15));self.fps_spin.setValue(timeline.get('fps',30));self.timeline_slider.setRange(0,round(timeline.get('duration',15)*timeline.get('fps',30)))
        self.time_spin.setMaximum(timeline.get('duration',15));self._update_playhead_widgets()
        old=self.key_target.currentData();self.key_target.clear();self.key_target.addItem('Camera','camera')
        for e in s['entities']+s['lights']:self.key_target.addItem(e.get('name',e['id']),e['id'])
        self.key_target.setCurrentIndex(max(0,self.key_target.findData(old or self._selected_id)))
        self.track_tree.clear()
        names={e['id']:e.get('name',e['id']) for e in s['entities']+s['lights']};names['camera']='Camera'
        for track in timeline.get('tracks',[]):
            item=QTreeWidgetItem([names.get(track['target'],track['target']),track['property'],', '.join(f'{k["time"]:g}' for k in track.get('keyframes',[]))]);self.track_tree.addTopLevelItem(item)
        bindings=timeline.get('clips',[]);old_binding=self.clip_binding.currentData();self.clip_controls.setVisible(bool(bindings))
        with QSignalBlocker(self.clip_binding):
            self.clip_binding.clear()
            for binding in bindings:self.clip_binding.addItem(binding.get('asset_id',binding['id']),binding['id'])
            self.clip_binding.setCurrentIndex(max(0,self.clip_binding.findData(old_binding)))
        self._load_clip()

    def _clip_selected(self,*args):
        if not self._updating:self._load_clip()

    def _load_clip(self):
        binding=next((b for b in self.store.source['timeline'].get('clips',[]) if b['id']==self.clip_binding.currentData()),None)
        self.clip_picker.clear()
        if not binding:return
        for clip in binding.get('available_clips',[]):
            self.clip_picker.addItem(clip.get('name','Clip '+str(clip.get('index',0)))+f' · {clip.get("duration",0):.2f}s',clip.get('index',0))
        self.clip_picker.setCurrentIndex(max(0,self.clip_picker.findData(binding.get('clip',0))));self.clip_start.setValue(binding.get('start',0));self.clip_speed.setValue(binding.get('speed',1));self.clip_loop.setChecked(binding.get('loop',True));self.clip_enabled.setChecked(binding.get('enabled',True))

    def apply_clip(self):
        cid=self.clip_binding.currentData()
        if not cid:return
        self.command('timeline.clip',{'id':cid,'patch':{'clip':self.clip_picker.currentData(),'start':self.clip_start.value(),'speed':self.clip_speed.value(),'loop':self.clip_loop.isChecked(),'enabled':self.clip_enabled.isChecked()}});self.seek(self.playhead)

    def _sync_references(self,s):
        old=self.reference_list.currentRow();self.reference_list.clear()
        for ref in s.get('references',[]):self.reference_list.addItem(ref.get('name',Path(ref['path']).name));self.reference_list.item(self.reference_list.count()-1).setData(Qt.UserRole,ref)
        if self.reference_list.count():self.reference_list.setCurrentRow(max(0,min(old,self.reference_list.count()-1)))

    def _sync_badges(self):
        s=self.store.source;parts=[f'Source r{s["revision"]}',f'{len(s["entities"])} objects',f'{len(s["lights"])} lights','Native path tracing']
        if self.frame_record:
            r=self.frame_record;fr=self.frame_snapshot.get('revision',r.get('revision',0)) if self.frame_snapshot else r.get('revision',0);ft=self.frame_snapshot.get('timeline',{}).get('time',0) if self.frame_snapshot else 0
            frame_evaluated=bool(self.frame_snapshot and self.frame_snapshot.get('timeline',{}).get('evaluate',False))
            pending=fr!=s['revision'] or frame_evaluated!=self._timeline_preview or (frame_evaluated and abs(ft-self.playhead)>.001) or r.get('project_dir')!=str(self.store.project_dir)
            pose=f'{ft:.2f}s' if frame_evaluated else 'source pose'
            self.frame_badge.setText(f'Frame r{fr}  ·  {pose}'+('  ·  source changed' if pending else ''))
            if self.viewport.pixmap.width():parts.append(f'{self.viewport.pixmap.width()} × {self.viewport.pixmap.height()} presented')
            renderer=(r.get('result') or {}).get('renderer',{})
            if renderer.get('device'):parts.append(str(renderer['device']))
            parts.append('Click a surface to select its retained source')
        self.source_badge.setText('   ·   '.join(parts))
        self.pose_label.setText('Keyframes' if self._timeline_preview else 'Source pose')

    def _filter_tree(self,text):
        needle=text.lower().strip()
        for i in range(self.tree.topLevelItemCount()):
            parent=self.tree.topLevelItem(i)
            if parent.childCount():
                visible=0
                for j in range(parent.childCount()):
                    child=parent.child(j);hide=bool(needle and needle not in (child.text(0)+' '+child.toolTip(0)).lower());child.setHidden(hide);visible+=not hide
                parent.setHidden(not visible)
            else:parent.setHidden(bool(needle and needle not in parent.text(0).lower()))

    def _tree_selected(self,item,previous=None):
        if self._updating or item is None:return
        data=item.data(0,Qt.UserRole)
        if not data:return
        self._inspector_base_revision=None
        self._selected_kind=data['kind'];self._selected_id=data['id'] if data['kind']!='camera' else None
        self.command('selection.set',{'ids':[self._selected_id] if self._selected_id else []},preview=False)
        if data['kind']=='camera':self.inspector_tabs.setCurrentIndex(2)

    def _track_inspector_edit(self,*_):
        if not self._updating and self._inspector_base_revision is None:
            self._inspector_base_revision=self._displayed_revision

    def command(self,name,args=None,expected_revision=None,preview=True):
        guarded=name in {'entity.update','material.update','light.update','camera.set','render.set','exports.set'}
        if guarded and expected_revision is None:
            expected_revision=self._inspector_base_revision if self._inspector_base_revision is not None else self._displayed_revision
        try:
            request=copy.deepcopy(args or {})
            if expected_revision is not None:request['expected_revision']=expected_revision
            result=self.service.call(name,request)
            if guarded:self._inspector_base_revision=None
            if not result.get('ok',True):self.statusBar().showMessage(result.get('error','Command was not applied'),6000)
            else:self.statusBar().showMessage(f'{name} · source revision {result.get("revision",self.store.source["revision"])}',3500)
            return result
        except Exception as exc:
            if guarded:
                self._inspector_base_revision=None;self.store.refresh();self._sync()
            self.report_error(name,exc);return {'ok':False,'error':str(exc)}

    def report_error(self,context,exc):
        message=f'{context}: {exc}';self.statusBar().showMessage(message,15000);self.log({'ok':False,'error':message})

    def log(self,value):self.console.appendPlainText(value if isinstance(value,str) else json.dumps(value,ensure_ascii=False,indent=2,default=str))

    def _source_changed(self,event):
        if event.get('project_id') and event['project_id']!=self.store.source['id']:return
        action=event.get('result',{}).get('action')
        if action=='camera.set':self._timeline_preview=False
        elif action in ['timeline.set','external.refresh']:
            self._timeline_preview=bool(self.store.source['timeline'].get('evaluate',False))
            self.playhead=float(self.store.source['timeline'].get('time',self.playhead))
        self.manager.set_current_revision(self.store.source['revision'],self.store.source['id']);self._sync()
        if action not in ['selection.set','project.save','reference.add','annotation.add','asset.register'] and event.get('changed_ids') and self.live.isChecked():self.preview_timer.start(550)

    def _poll(self):
        try:
            if hasattr(self.store,'refresh'):self.store.refresh()
        except Exception as exc:
            if str(exc)!=self._external_error:self._external_error=str(exc);self.report_error('Refresh project',exc)
        self._poll_exports()
        self.history_jobs.update({j['id']:j for j in self.manager.list_jobs(self.store.project_dir)})
        self._refresh_jobs()
        for job in self.manager.list_jobs():
            if job['status']=='rendering' and self.follow.isChecked() and job['revision']==self.store.source['revision'] and job['project_dir']==str(self.store.project_dir):
                path=Path(job['output_dir'])/'preview.png'
                if path.is_file() and path.stat().st_mtime!=self._last_progress_image.get(job['id']):
                    self._last_progress_image[job['id']]=path.stat().st_mtime;self._present(job,path)

    def apply_object(self):
        if not self._selected_id:return
        if self._selected_kind=='light':
            patch={'name':self.object_name.text(),'enabled':self.visible.isChecked(),'position':values(self.entity_vectors['position']),'rotation':values(self.entity_vectors['rotation']),'type':self.light_type.currentText(),'intensity':self.light_intensity.value(),'color':values(self.light_color),'size':values(self.light_size)}
            self.command('light.update',{'id':self._selected_id,'patch':patch});return
        patch={'name':self.object_name.text(),'visible':self.visible.isChecked(),'material':self.entity_material.currentData()}
        if not self.parameters_compact:
            try:
                params=json.loads(self.parameters.toPlainText());assert isinstance(params,dict),'Source parameters must be a JSON object'
            except Exception as exc:self.report_error('Object parameters',exc);return
            if params!=self.store.entity(self._selected_id).get('params',{}):patch['params']=params
        patch.update({k:values(fs) for k,fs in self.entity_vectors.items()});self.command('entity.update',{'id':self._selected_id,'patch':patch})

    def edit_parameters(self):
        if not self._selected_id or self._selected_kind!='entity':return
        entity_id=self._selected_id;project_id=self.store.source['id'];original=copy.deepcopy(self.store.entity(entity_id).get('params',{}));original_hash=digest(original)
        dialog=QDialog(self);dialog.setObjectName('fullParameterDialog');dialog.setAttribute(Qt.WA_DeleteOnClose);dialog.setWindowTitle('Source parameters · '+entity_id);dialog.setWindowModality(Qt.WindowModal);dialog.resize(900,680);layout=QVBoxLayout(dialog)
        note=QLabel('Full JSON source. Apply parameter edits creates one undoable transaction. Closing this window keeps the current source.');note.setWordWrap(True);layout.addWidget(note)
        editor=QPlainTextEdit();editor.setObjectName('fullParameterEditor');editor.setFont(QFont('DejaVu Sans Mono',10));editor.setLineWrapMode(QPlainTextEdit.NoWrap);editor.setPlainText(json.dumps(original,ensure_ascii=False,indent=2));layout.addWidget(editor,1)
        error=QLabel();error.setObjectName('parameterError');error.setWordWrap(True);layout.addWidget(error);row=QHBoxLayout();row.addStretch();row.addWidget(button('Cancel',dialog.reject,'cancelParameters'))
        def apply():
            try:
                parameters=json.loads(editor.toPlainText());assert isinstance(parameters,dict),'Source parameters must be a JSON object'
                if self.store.source['id']!=project_id:raise ValueError('The active project changed. Reopen the parameter editor.')
                self.store.refresh()
                if digest(self.store.entity(entity_id).get('params',{}))!=original_hash:raise ValueError('Source parameters changed while this editor was open. Reopen it to use the current values.')
                if parameters==original:dialog.accept();return
                result=self.command('entity.update',{'id':entity_id,'patch':{'params':parameters}},expected_revision=self.store.source['revision'])
                if result.get('ok'):dialog.accept()
                else:error.setText(result.get('error','The source update was not applied.'))
            except Exception as exc:error.setText(str(exc))
        row.addWidget(button('Apply parameter edits',apply,'applyParameters'));layout.addLayout(row);dialog.show();self.parameter_editor_window=dialog

    def add_object(self,kind):
        params={'radius':.5,'length':1} if kind=='cylinder' else {'radius':.5} if kind=='sphere' else {'size':[1,1]} if kind=='rectangle' else {'size':[1,1,1]}
        result=self.command('entity.add',{'entity':{'kind':kind,'name':kind.title(),'position':[0,0,.5],'params':params}})
        if result.get('ok'):self.command('selection.set',{'ids':[result['result']['entity_id']]})

    def duplicate_object(self):
        if self._selected_id:self.command('entity.duplicate',{'id':self._selected_id})

    def remove_object(self):
        if self._selected_id:
            key=self._selected_id;kind=self._selected_kind;self._selected_id=None;self.command('light.remove' if kind=='light' else 'entity.remove',{'id':key})

    def apply_material(self):
        mid=self.material_picker.currentData()
        if not mid:return
        try:
            extras=json.loads(self.material_advanced.toPlainText());assert isinstance(extras,dict),'Additional properties must be a JSON object'
        except Exception as exc:self.report_error('Material properties',exc);return
        original=self.store.source['materials'][mid];textures={}
        for key,field in self.texture_fields.items():
            path=field.text().strip()
            if not path:continue
            old=original.get('textures',{}).get(key)
            textures[key]={**old,'path':path} if isinstance(old,dict) else path
        patch={**extras,'name':self.material_name.text(),'type':self.material_type.currentText(),'base_color':values(self.material_color),'textures':textures}
        patch.update({k:w.value() for k,w in self.material_scalars.items()})
        patch['texture_factors']={**original.get('texture_factors',{}),'base_color':values(self.texture_factor_color),**{k:w.value() for k,w in self.texture_factor_scalars.items()}}
        # merge_dict preserves omitted texture keys. Explicit empty strings remove
        # their rendering effect while keeping the single shared transaction API.
        for key in original.get('textures',{}):
            if key not in textures:patch['textures'][key]=''
        self.command('material.update',{'id':mid,'patch':patch})

    def choose_texture(self,key):
        path,_=QFileDialog.getOpenFileName(self,'Import texture','','Images (*.png *.jpg *.jpeg *.exr *.hdr *.tif *.tiff);;All files (*)')
        if path:
            try:self.texture_fields[key].setText(self.store.import_file(path,'textures'))
            except Exception as exc:self.report_error('Import texture',exc)

    def _asset_selected(self,row):
        item=self.asset_list.item(row)
        if not item:return
        a=self.library[item.data(Qt.UserRole)];self.asset_info.setText(a.get('name','')+'\n'+a.get('resolution','').upper()+' · '+a.get('license','')+'\n'+', '.join(a.get('maps',{})).replace('_',' '))

    def apply_library_material(self):
        item=self.asset_list.currentItem()
        if not item or not self._selected_id or self._selected_kind!='entity':self.statusBar().showMessage('Select a scene object and a library material.',6000);return
        entity=self.store.entity(self._selected_id);geometry=entity.get('geometry',{});source_uv=bool(entity.get('params',{}).get('import') or geometry.get('import_record') or 'imported' in entity.get('tags',[]) or geometry.get('uv_units')=='source' or geometry.get('uv_v_flipped'))
        convention='source' if source_uv else 'generated';a=self.library[item.data(Qt.UserRole)];mid='library_'+a['id']+'_'+convention;textures={};self.live.blockSignals(True);live=self.live.isChecked();self.live.setChecked(False)
        try:
            for role,path in a['maps'].items():
                target=self.store.import_file(ROOT/'assets/library'/path,'textures');key='bump' if role=='height' else role;textures[key]=target
                desc=next((f for f in a['files'] if f['path']==path),{})
                self.command('asset.register',{'path':target,'source_url':desc.get('source_url',a['source_page']),'license':a['license'],'kind':'texture'})
            if textures.get('normal') and not source_uv:
                from .fields import normalize_metric_normal_texture
                textures['normal']=normalize_metric_normal_texture(textures['normal'],self.store.project_dir)
            mat={'id':mid,'name':a['name']+' · '+('Imported surface' if source_uv else 'Generated surface'),'type':'principled','base_color':[1,1,1],'roughness':.5,'metallic':0,'ior':1.5,'textures':textures,'native':{'bump_scale':.005},'fields':{},'library_uv_convention':convention}
            if mid in self.store.source['materials']:self.command('material.update',{'id':mid,'patch':mat})
            else:self.command('material.add',{'id':mid,'material':mat})
            self.command('entity.update',{'id':self._selected_id,'patch':{'material':mid}})
        except Exception as exc:self.report_error('Apply library material',exc)
        finally:self.live.setChecked(live);self.live.blockSignals(False)
        if live:self.preview_timer.start(500)

    def apply_camera(self):
        patch={k:values(fs) for k,fs in self.camera_vectors.items()};patch.update({k:w.value() for k,w in self.camera_scalars.items()});patch['profile']=self.camera_profile.currentText();self.command('camera.set',{'patch':patch})

    def _camera_profile_changed(self,name):
        if self._updating:return
        from .renderer import PROFILE_DEFAULTS
        for key,value in PROFILE_DEFAULTS.get(name,{}).items():
            if key in self.camera_scalars:self.camera_scalars[key].setValue(value)
        self._update_profile_hint()

    def _update_profile_hint(self):
        neutral=self.camera_profile.currentText()=='neutral'
        self.profile_hint.setText('Neutral: distortion, chromatic aberration, grain and vignette are off; contrast is 1.' if neutral else 'Changing profile loads its defaults. Adjust the lens values, then Apply camera.')

    def apply_camera_view(self):
        view=self.camera_views.currentData()
        if view:self.command('camera.set',{'patch':view['camera']})

    def apply_environment(self):
        patch={'type':self.env_type.currentText(),'strength':self.env_strength.value(),'color':values(self.env_color),'rotation_z':self.env_rotation.value()}
        if self.env_path.text().strip():patch['path']=self.env_path.text().strip()
        self.command('environment.set',{'patch':patch})

    def apply_hdri(self):
        a=self.hdri_picker.currentData()
        if not a:return
        try:
            path=self.store.import_file(ROOT/'assets/library'/a['environment'],'textures');self.command('environment.set',{'patch':{'type':'envmap','path':path,'strength':self.env_strength.value(),'rotation_z':self.env_rotation.value()}})
            self.command('asset.register',{'path':path,'source_url':a['files'][0]['source_url'],'license':a['license'],'kind':'environment'})
        except Exception as exc:self.report_error('Import HDRI',exc)

    def apply_render(self):
        patch={k:w.value() for k,w in self.render_fields.items()};patch.update(integrator=self.integrator.currentText(),denoise=self.denoise.isChecked());patch.update(self.render_device.currentData() or {'backend':'auto','device':'auto'});self.command('render.set',{'patch':patch})

    def apply_exports(self):
        patch={k:w.value() for k,w in self.export_fields.items()};patch.update(duration=self.export_duration.value(),
            video_reconstruction=self.video_reconstruction.currentData(),video_temporal_samples=self.video_temporal_samples.value(),
            video_warmup_frames=self.video_warmup_frames.value());self.command('exports.set',{'patch':patch})

    def apply_timeline(self):self.command('timeline.set',{'patch':{'duration':self.duration_spin.value(),'fps':self.fps_spin.value()}})

    def _update_playhead_widgets(self):
        with QSignalBlocker(self.time_spin):self.time_spin.setValue(self.playhead)
        with QSignalBlocker(self.timeline_slider):self.timeline_slider.setValue(round(self.playhead*self.store.source['timeline'].get('fps',30)))

    def _slider_changed(self,frame):
        if not self._updating:self.seek(frame/self.store.source['timeline'].get('fps',30))

    def seek(self,seconds):
        if self._updating:return
        self._timeline_preview=True
        self.playhead=max(0,min(float(seconds),float(self.store.source['timeline'].get('duration',15))));self._update_playhead_widgets();self._sync_badges()
        if self.live.isChecked() and not self.playing:self.preview_timer.start(550)

    def toggle_play(self):
        self.playing=not self.playing;self.play_button.setText('Pause' if self.playing else 'Play')
        if self.playing:self._timeline_preview=True;self._play_start=time.monotonic()-self.playhead;self.play_timer.start()
        else:self.play_timer.stop()

    def _play_tick(self):
        if self.isMinimized() or not self.isVisible():return
        duration=float(self.store.source['timeline'].get('duration',15));self.playhead=(time.monotonic()-self._play_start)%max(.1,duration);self._update_playhead_widgets();self._sync_badges()
        if self.live.isChecked() and not any(j['status'] not in TERMINAL for j in self.manager.list_jobs()):self.render_scene('preview')

    def _key_value(self,target,prop):
        source=self.store.snapshot();obj=source.get(target) if target in ('camera','environment') else next((e for e in source['entities']+source['lights'] if e['id']==target),None)
        if obj is None:raise ValueError('Choose a keyframe target')
        for part in prop.split('.'):obj=obj[part]
        return copy.deepcopy(obj)

    def add_key(self):
        try:
            target=self.key_target.currentData();prop=self.key_property.currentText().strip();value=self._key_value(target,prop);self.command('timeline.key',{'target':target,'property':prop,'time':self.playhead,'value':value})
        except Exception as exc:self.report_error('Add keyframe',exc)

    def remove_key(self):self.command('timeline.key',{'target':self.key_target.currentData(),'property':self.key_property.currentText(),'time':self.playhead,'remove':True})

    def _auto_preview(self):
        if not self.live.isChecked() or self.isMinimized() or not self.isVisible():return
        if self.preview_job:
            try:
                if self.manager.status(self.preview_job)['status'] not in TERMINAL:self.manager.cancel(self.preview_job)
            except KeyError:pass
        self.render_scene('preview')

    def render_scene(self,quality='render'):
        source=self.service.session.snapshot()['source'] if self.service.session.mode!='authoring' else self.store.snapshot();timeline_override={'time':self.playhead}
        if self._timeline_preview or 'evaluate' in source['timeline']:
            timeline_override['evaluate']=self._timeline_preview
        settings={}
        if quality=='preview':settings={'width':480,'height':270,'spp':8,'batch_spp':4,'tile_size':270}
        elif quality=='final':
            ex=source['exports'];settings={'width':ex.get('image_width',3840),'height':ex.get('image_height',2160),'spp':ex.get('image_spp',256)}
        try:
            jid=self.manager.submit(source,self.store.project_dir,settings,timeline_override=timeline_override)
            if quality=='preview':self.preview_job=jid
            self.follow.setChecked(True);self.statusBar().showMessage('Queued '+quality+' · '+jid,5000);self._refresh_jobs()
            for i in range(self.job_tree.topLevelItemCount()):
                item=self.job_tree.topLevelItem(i)
                if item.data(0,Qt.UserRole)==jid:self.job_tree.setCurrentItem(item)
            return jid
        except Exception as exc:self.report_error('Start render',exc);return None

    def _job_changed(self,job):
        if not self._job_in_current_project(job):return
        self._refresh_jobs()
        fraction=job.get('progress',{}).get('fraction')
        if fraction is not None:self.progress.setValue(int(max(0,min(1,float(fraction)))*1000))
        if job.get('kind','render')=='render' and job['status'] in ['completed','completed_stale']:
            if self.follow.isChecked() and job['revision']==self.store.source['revision'] and job['project_dir']==str(self.store.project_dir):self.show_job(job['id'],manual=False)
            if self._smoke_path and self._smoke_result is None:
                self.show_job(job['id'],manual=False);self._smoke_result=job;QTimer.singleShot(150,self._finish_smoke)
        elif job['status']=='failed':
            self.report_error('Render failed',job.get('error','Unknown error'))
            if self._smoke_path and self._smoke_result is None:self._smoke_result=job;QTimer.singleShot(100,self._finish_smoke)

    def _job_in_current_project(self,job):
        return job.get('project_dir')==str(self.store.project_dir) and (not job.get('source_id') or job['source_id']==self.store.source['id'])

    def _refresh_jobs(self):
        current=self.job_tree.currentItem();selected=current.data(0,Qt.UserRole) if current else None
        self.job_tree.clear()
        persisted={j['id']:j for j in self.manager.list_jobs()}
        indexed={**self.history_jobs,**persisted,**{jid:(persisted.get(jid,job) if job['status'] in TERMINAL else job) for jid,job in self.export_jobs.items()}}
        for job in sorted(indexed.values(),key=lambda j:j.get('created_at',0),reverse=True):
            if not self._job_in_current_project(job):continue
            settings=job.get('settings',{});result=job.get('result') or {};actual={**settings,**result.get('settings',{})}
            for key in ['width','height','spp']:
                if key in result:actual[key]=result[key]
            elapsed=(job.get('finished_at') or time.time())-(job.get('started_at') or time.time())
            dims=f'{actual.get("width","?")}×{actual.get("height","?")}' if 'width' in actual else job.get('kind','Image').split('.')[-1].upper()
            goal_pending=job['status']=='candidate' or job.get('goal_status',result.get('goal_status'))=='candidate'
            label='candidate · goal incomplete' if goal_pending else job['status']
            row=QTreeWidgetItem([label,f'r{job["revision"]}',dims,str(actual.get('spp','')),f'{max(0,elapsed):.1f}s',job['id']]);row.setData(0,Qt.UserRole,job['id']);row.setToolTip(0,job.get('error') or job['output_dir']);self.job_tree.addTopLevelItem(row)
            if job['id']==selected:self.job_tree.setCurrentItem(row)
            if goal_pending:row.setForeground(0,QColor('#d3b676'))
            elif job['status']=='failed':row.setForeground(0,QColor('#eeaaa0'))
            elif job['status']=='completed':row.setForeground(0,QColor('#88dfc7'))
        if self.job_tree.currentItem() is None and self.job_tree.topLevelItemCount():self.job_tree.setCurrentItem(self.job_tree.topLevelItem(0))

    def _resolve_frame_path(self,job,key):
        result=job.get('result') or {};p=Path(result.get('paths',{}).get(key,''))
        name={'png':'frame.png','linear_exr':'linear.exr','snapshot':'snapshot.json','preview':'preview.png'}.get(key,p.name)
        local=Path(job['output_dir'])/name
        if local.is_file():return local
        return p if p.is_file() else None

    def _present(self,job,image_path):
        if not self._job_in_current_project(job):return False
        snapshot=Path(job['output_dir'])/'snapshot.json'
        if not snapshot.is_file():return False
        try:retained=json.loads(snapshot.read_text(encoding='utf-8'))
        except (OSError,json.JSONDecodeError):return False
        if retained.get('id')!=self.store.source['id']:return False
        return self.viewport.set_frame(image_path,binding={'snapshot':retained,'job':copy.deepcopy(job)})

    def _frame_presented(self,presentation):
        binding=presentation.get('binding') or {};job=binding.get('job');snapshot=binding.get('snapshot')
        if not job or not snapshot or not self._job_in_current_project(job):return
        if snapshot.get('id')!=self.store.source['id']:return
        if not self.frame_record or job['id']!=self.frame_record['id']:self.pick_info.setText('Click a rendered surface to inspect its retained source.');self.progress.setFormat('%p%')
        self.frame_snapshot=snapshot;self.frame_record=job;self._sync_badges()

    def show_job(self,jid,manual=True):
        if jid in self.export_jobs:
            if not self._job_in_current_project(self.export_jobs[jid]):return
            self.log({k:v for k,v in self.export_jobs[jid].items() if not k.startswith('_')});self.bottom_tabs.setCurrentIndex(2);return
        try:job=self.manager.status(jid)
        except KeyError:
            job=self.history_jobs.get(jid)
            if not job or not self._job_in_current_project(job):return
            if job.get('kind'):
                self.log(job.get('result',job));self.bottom_tabs.setCurrentIndex(2);return
        if not self._job_in_current_project(job):return
        if job.get('kind') not in [None,'render']:
            self.log(job.get('result') or job);self.bottom_tabs.setCurrentIndex(2);return
        path=self._resolve_frame_path(job,'png') or self._resolve_frame_path(job,'preview')
        if path:
            if manual:self.follow.setChecked(False)
            self._present(job,path)
        else:self.statusBar().showMessage('This job has no retained image yet.',6000)

    def show_selected_job(self):
        item=self.job_tree.currentItem()
        if item:self.show_job(item.data(0,Qt.UserRole))

    def cancel_selected_job(self):
        item=self.job_tree.currentItem()
        if item:
            try:
                jid=item.data(0,Qt.UserRole)
                if jid in self.export_jobs:self.cancel_export(jid)
                else:self.manager.cancel(jid)
            except Exception as exc:self.report_error('Cancel render',exc)

    def _load_retained_frame(self):
        candidates=sorted(self.store.project_dir.glob('renders/*/frame.json'),key=lambda p:p.stat().st_mtime,reverse=True)
        for meta in candidates:
            try:
                result=json.loads(read_text(meta));job={'id':meta.parent.name,'output_dir':str(meta.parent),'project_dir':str(self.store.project_dir),'revision':result.get('revision',0),'status':'completed','result':result}
                path=self._resolve_frame_path(job,'png')
                if path and self._present(job,path):return
            except (OSError,json.JSONDecodeError):continue

    def pick_presented_pixel(self,presentation):
        self.pick_pixel(*presentation['pixel'],presentation['width'],presentation['height'],presentation=presentation)

    def pick_pixel(self,x,y,width,height,*,presentation=None):
        if self._query_cancel.is_set():return
        presentation=presentation or self.viewport._presentation
        binding=(presentation or {}).get('binding') or {}
        source=binding.get('snapshot',self.frame_snapshot);record=binding.get('job',self.frame_record)
        if not source or not record or not self._job_in_current_project(record):return
        if source.get('id')!=self.store.source['id']:return
        snapshot=copy.deepcopy(source);job=copy.deepcopy(record);self.statusBar().showMessage('Inspecting retained geometry…')
        self._pick_request_serial+=1;request_id=self._pick_request_serial
        def work():
            try:
                from .query_worker import run_native_query
                sample=None
                if presentation:
                    encoded=presentation['encoded'];image_hash=hashlib.sha256(encoded).hexdigest()
                    if image_hash!=presentation['sha256']:raise ValueError('Presented image bytes changed before selection')
                    directory=Path(job['project_dir'])/'observations'/'presented';directory.mkdir(parents=True,exist_ok=True)
                    image_path=directory/(image_hash+'.png')
                    if image_path.exists():
                        if hashlib.sha256(image_path.read_bytes()).hexdigest()!=image_hash:raise ValueError('Retained presented image bytes changed')
                    else:
                        temporary=directory/(image_hash+'.'+new_id()+'.tmp');temporary.write_bytes(encoded);os.replace(temporary,image_path)
                    sample={k:presentation[k] for k in ['generation','sha256','width','height','image_rect','press_position','release_position','device_pixel_ratio'] if k in presentation}
                    sample.update(path=str(image_path),input_space='Qt logical widget coordinates',pixel=[x,y],
                        sample_kind='native_final' if Path(presentation['frame_path']).name=='frame.png' else 'native_preview')
                result=run_native_query({'operation':'pick','snapshot':snapshot,'x':x,'y':y,'width':width,'height':height},job['project_dir'],manager=self.manager,cancel_event=self._query_cancel)
                result.update(job_id=job['id'],project_dir=job['project_dir'],project_id=snapshot['id'],selection_request_id=request_id,presentation=sample)
                self.bridge.pickFinished.emit({'ok':True,'result':result})
            except Exception as exc:
                if not self._query_cancel.is_set():self.bridge.pickFinished.emit({'ok':False,'error':str(exc)})
        self._query_threads=[worker for worker in self._query_threads if worker.is_alive()]
        worker=threading.Thread(target=work,daemon=True);self._query_threads.append(worker);worker.start()

    def _pick_finished(self,payload):
        if self._query_cancel.is_set():return
        if not payload.get('ok'):self.report_error('Pick surface',payload.get('error'));return
        result=payload['result']
        if not self.frame_record or not self._job_in_current_project(self.frame_record):return
        if result.get('project_dir',str(self.store.project_dir))!=str(self.store.project_dir) or result.get('project_id',self.store.source['id'])!=self.store.source['id']:return
        if result.get('selection_request_id') is not None:
            if result['selection_request_id']!=self._pick_request_serial:return
        elif result['job_id']!=self.frame_record['id']:return
        self.last_pick=result
        if not result.get('hit'):self.pick_info.setText('The clicked ray did not hit scene geometry.');return
        eid=result.get('entity_id') or result.get('source_id') or result.get('id');ids={e['id'] for e in self.store.source['entities']+self.store.source['lights']}
        if eid in ids:
            self._selected_id=eid;self._selected_kind='entity' if any(e['id']==eid for e in self.store.source['entities']) else 'light';self.command('selection.set',{'ids':[eid]});self.inspector_tabs.setCurrentIndex(0)
        lines=[str(eid or result.get('shape_id','surface'))+' · frame r'+str(result.get('revision'))]
        if 'position' in result:lines.append('Position: '+', '.join(f'{v:.3f}' for v in result['position'])+' m')
        if 'distance' in result:lines.append(f'Distance: {result["distance"]:.3f} m')
        if 'uv' in result:lines.append('UV: '+', '.join(f'{v:.3f}' for v in result['uv']))
        self.pick_info.setText('\n'.join(lines))
        self.statusBar().showMessage('Selected retained source '+str(eid),6000)

    def navigate_camera(self,mode,dx,dy):
        if self.service.session.mode!='authoring':
            try:
                self.service.call('session.input',{'kind':mode,'x':dx,'y':dy})
                self.preview_timer.start(150)
            except Exception as exc:self.report_error('View input',exc)
            return
        if self.navigation_mode.currentText()=='Walk':
            self._walk_navigation(mode,dx,dy);return
        c=copy.deepcopy(self.store.source['camera']);p=c['position'];t=c['target'];delta=[p[i]-t[i] for i in range(3)];distance=max(.02,math.sqrt(sum(v*v for v in delta)))
        forward=[-v/distance for v in delta];right=[forward[1],-forward[0],0];norm=math.hypot(right[0],right[1]) or 1;right=[v/norm for v in right]
        if mode=='orbit':
            az=math.atan2(delta[1],delta[0])-dx*.006;el=max(-1.5,min(1.5,math.asin(max(-1,min(1,delta[2]/distance)))+dy*.006));p=[t[0]+distance*math.cos(el)*math.cos(az),t[1]+distance*math.cos(el)*math.sin(az),t[2]+distance*math.sin(el)]
        elif mode=='dolly':
            scale=math.exp(-dx*.13);p=[t[i]+delta[i]*scale for i in range(3)]
        else:
            if mode=='pan':shift=[-right[i]*dx*distance*.0015+(1 if i==2 else 0)*dy*distance*.0015 for i in range(3)]
            elif mode=='rise':shift=[0,0,dy*max(.1,distance*.04)]
            else:shift=[(right[i]*dx+forward[i]*dy)*max(.1,distance*.04) for i in range(3)]
            p=[p[i]+shift[i] for i in range(3)];t=[t[i]+shift[i] for i in range(3)]
        self.command('camera.set',{'patch':{'position':p,'target':t}})

    def _input_owner_changed(self,text):
        if not hasattr(self,'service'):return
        mode={'Authoring':'authoring','Observer':'observer','ManualPlay':'play'}[text]
        try:
            self.service.call('session.mode',{'mode':mode})
            self.inspector_tabs.setEnabled(mode!='play');self.navigation_mode.setEnabled(mode=='authoring')
            self.statusBar().showMessage(text+' input active',4000);self.preview_timer.start(100)
        except Exception as exc:
            with QSignalBlocker(self.input_owner):self.input_owner.setCurrentText('Authoring')
            self.report_error('Input mode',exc)

    def changeEvent(self,event):
        super().changeEvent(event)
        if event.type()==QEvent.WindowStateChange and hasattr(self,'preview_timer'):
            if self.isMinimized():
                self.preview_timer.stop()
                self.play_timer.stop()
            elif self.isVisible():
                if self.playing:
                    self._play_start=time.monotonic()-self.playhead
                    self.play_timer.start()
                elif self.live.isChecked():self.preview_timer.start(250)

    def frame_selection(self):
        e=next((e for e in self.store.source['entities'] if e['id']==self._selected_id),None)
        if not e:self.statusBar().showMessage('Select an object to frame.',5000);return
        self.navigation_mode.setCurrentText('Fly')
        center=e['position'];size=e.get('params',{}).get('size',[2,2,2]);size=size if isinstance(size,list) else [size]*3;radius=max([float(v) for v in size]+[2*e.get('params',{}).get('radius',.5)])*max(e.get('scale',[1,1,1]));distance=max(.5,radius*1.9)
        old=self.store.source['camera'];direction=[old['position'][i]-old['target'][i] for i in range(3)];length=math.sqrt(sum(v*v for v in direction)) or 1;position=[center[i]+direction[i]/length*distance for i in range(3)]
        self.command('camera.set',{'patch':{'position':position,'target':center,'focus_distance':distance}})

    def run_console(self):
        try:
            data=json.loads(self.command_input.toPlainText());assert isinstance(data,dict),'Command must be a JSON object';name=data.get('name') or data.get('command');assert name,'Command needs a name'
            if name in COMMANDS:result=self.command(name,data.get('args',{}),data.get('expected_revision'))
            else:
                from .service import StudioService
                if name in BACKGROUND_COMMANDS:
                    result={'job_id':self.start_export(name,data.get('args',{}))}
                else:result=self.service.call(name,data.get('args',{}))
            self.log(result)
        except Exception as exc:self.report_error('Run command',exc)

    def show_commands(self):self.log(COMMANDS)

    def _load_presets(self):
        self.preset_combo.clear();self.preset_combo.addItem('Scene presets',None)
        try:
            from .recipes import list_presets
            for p in list_presets():self.preset_combo.addItem(p['name'],p['id'])
            self.preset_button.setEnabled(self.preset_combo.count()>1)
        except ImportError:self.preset_button.setEnabled(False)

    def create_preset(self):
        key=self.preset_combo.currentData()
        if not key:return
        path=QFileDialog.getExistingDirectory(self,'Choose a parent folder for the new scene',str(self.store.project_dir.parent))
        if not path:return
        target=Path(path)/(key+'_'+time.strftime('%Y%m%d_%H%M%S'));self.statusBar().showMessage('Creating scene and importing its source assets…')
        def work():
            try:
                from .recipes import create_preset
                store=create_preset(key,target);self.bridge.importFinished.emit({'ok':True,'kind':'project','store':store})
            except Exception as exc:self.bridge.importFinished.emit({'ok':False,'error':str(exc)})
        threading.Thread(target=work,daemon=True).start()

    def new_project(self):
        name,ok=QInputDialog.getText(self,'New project','Project name')
        if not ok or not name.strip():return
        parent=QFileDialog.getExistingDirectory(self,'Choose project parent folder',str(self.store.project_dir.parent))
        if not parent:return
        safe=''.join(c if c.isalnum() or c in '-_' else '_' for c in name.strip());path=Path(parent)/(safe+'_'+time.strftime('%Y%m%d_%H%M%S'))
        try:self.replace_store(ProjectStore.create(path,name.strip()))
        except Exception as exc:self.report_error('New project',exc)

    def open_project(self):
        path,_=QFileDialog.getOpenFileName(self,'Open project',str(self.store.project_dir.parent),'Imaginery project (project.json);;JSON (*.json)')
        if path:
            try:self.replace_store(ProjectStore.open(Path(path).parent))
            except Exception as exc:self.report_error('Open project',exc)

    def replace_store(self,store):
        self.preview_timer.stop();self.play_timer.stop();self.playing=False;self.play_button.setText('Play');self._bind_store(store);self.preview_job=None;self.playhead=store.source.get('timeline',{}).get('time',0);self._timeline_preview=bool(store.source.get('timeline',{}).get('evaluate',False));self._selected_id=None;self._selected_kind=None;self.frame_record=None;self.frame_snapshot=None;self.viewport.clear();self._sync();self._load_retained_frame();self._refresh_jobs();self._reset_recipe_editor()
        if self.frame_record is None:self.render_scene('preview')

    def import_model(self):
        path,_=QFileDialog.getOpenFileName(self,'Import source model','','3D models (*.glb *.gltf *.obj *.OBJ *.ply);;All files (*)')
        if not path:return
        project_dir=self.store.project_dir;project_id=self.store.source['id'];self.statusBar().showMessage('Importing model with its material and geometry dependencies…')
        def work():
            try:
                from .assets import import_model
                result=import_model(path,project_dir);self.bridge.importFinished.emit({'ok':True,'kind':'model','result':result,'project_id':project_id})
            except Exception as exc:self.bridge.importFinished.emit({'ok':False,'error':str(exc)})
        threading.Thread(target=work,daemon=True).start()

    def _import_finished(self,payload):
        if not payload.get('ok'):self.report_error('Import',payload.get('error'));return
        if payload['kind']=='project':self.replace_store(payload['store']);return
        if payload.get('project_id')!=self.store.source['id']:self.log('Imported files belong to the previous project. Reopen that project to apply them.');return
        data=payload['result'];live=self.live.isChecked();self.live.setChecked(False)
        result=self.command('source.merge',{'entities':data.get('entities',[]),'materials':data.get('materials',{}),'assets':data.get('assets',[]),'metadata':data.get('metadata',{})})
        ids=[e['id'] for e in data.get('entities',[])] if result.get('ok') else []
        if ids:self.command('selection.set',{'ids':[ids[0]]})
        self.live.setChecked(live)
        if live:self.preview_timer.start(500)
        self.log({'imported_objects':len(ids),'metadata':data.get('metadata',{})})

    def add_reference(self):
        path,_=QFileDialog.getOpenFileName(self,'Add reference image','','Images (*.png *.jpg *.jpeg *.webp)')
        if path:
            try:local=self.store.import_file(path,'references');self.command('reference.add',{'path':local,'name':Path(path).name})
            except Exception as exc:self.report_error('Add reference',exc)

    def _reference_selected(self,row):
        item=self.reference_list.item(row)
        if not item:return
        ref=item.data(Qt.UserRole);p=self.store.resolve(ref['path']);pix=QPixmap(str(p))
        if pix.isNull():self.reference_image.setText('Reference image could not be decoded.');return
        self.reference_image.setPixmap(pix.scaled(max(200,self.reference_image.width()-16),max(80,self.reference_image.height()-10),Qt.KeepAspectRatio,Qt.SmoothTransformation));self.reference_image.setToolTip('REFERENCE · '+ref.get('name',p.name))

    def export_frame(self,key):
        if not self.frame_record:self.statusBar().showMessage('Render a frame before exporting.',6000);return
        source=self._resolve_frame_path(self.frame_record,key)
        if source is None:self.statusBar().showMessage('The retained job has no '+key+' output.',6000);return
        ext=source.suffix;path,_=QFileDialog.getSaveFileName(self,'Save retained output',str(self.store.project_dir/(self.store.source['name'].replace(' ','_')+ext)),f'{ext[1:].upper()} (*{ext})')
        if path:
            try:shutil.copy2(source,path);self.statusBar().showMessage('Saved '+str(path),6000)
            except Exception as exc:self.report_error('Save output',exc)

    def export_glb(self):
        path,_=QFileDialog.getSaveFileName(self,'Export scene GLB',str(self.store.project_dir/'scene.glb'),'GLB (*.glb)')
        if not path:return
        self.start_export('export.glb',{'path':path})

    def bundle_project(self):
        path,_=QFileDialog.getSaveFileName(self,'Package project',str(self.store.project_dir.parent/(self.store.project_dir.name+'.zip')),'ZIP (*.zip)')
        if not path:return
        self.start_export('project.bundle',{'path':path})

    def export_video(self):
        path,_=QFileDialog.getSaveFileName(self,'Export timeline MP4',str(self.store.project_dir/'exports/timeline.mp4'),'MP4 (*.mp4)')
        if not path:return
        source=self.store.snapshot();output=source.get('exports',{});settings={k:source['render'][k] for k in ['backend','device','denoise','integrator','max_depth','batch_spp','tile_size'] if k in source['render']}
        settings.update({key:output.get('video_'+key,EXPORT_DEFAULTS['video_'+key]) for key in ['width','height','spp']})
        settings.update(fps=output.get('fps',EXPORT_DEFAULTS['fps']),duration=output.get('duration',EXPORT_DEFAULTS['duration']))
        settings.update(reconstruction=output.get('video_reconstruction','r2'),temporal_samples=output.get('video_temporal_samples',4),
                        warmup_frames=output.get('video_warmup_frames',4))
        self.start_export('export.video',{'path':path,'settings':settings})

    def start_export(self,name,args):
        """Isolated export process keeps native rendering off the GUI thread."""
        if name=='export.video':
            from .service import StudioService
            result=self.service.call(name,{**copy.deepcopy(args),'wait':False})
            jid=result['id'];self.export_jobs[jid]={**result,'_shared_service':True}
            self.bottom_tabs.setCurrentIndex(1);self.statusBar().showMessage('Started '+name+' · '+jid)
            self._refresh_jobs();return jid
        from .provenance import source_basis
        from .jobs import _process_identity
        requested_source=self.store.snapshot();basis=source_basis(requested_source,self.store.project_dir)
        jid=new_id('export');out=self.store.project_dir/'exports'/jid;out.mkdir(parents=True,exist_ok=True)
        request=copy.deepcopy(args);request.update(cancel_path=str(out/'cancel.request'),expected_revision=requested_source['revision'],expected_basis=basis['fingerprint']);atomic_json(out/'args.json',request)
        job={'id':jid,'kind':name,'status':'queued','revision':requested_source['revision'],'requested_revision':requested_source['revision'],'source_id':requested_source['id'],'basis':basis,'input_basis':basis,'owner_pid':os.getpid(),'owner_identity':_process_identity(os.getpid()),'project_dir':str(self.store.project_dir),'output_dir':str(out),'created_at':time.time(),'started_at':None,'finished_at':None,'settings':request.get('settings',{}),'result':None,'error':None,'request':request}
        atomic_json(out/'job.json',job)
        self.export_jobs[jid]=job;self.bottom_tabs.setCurrentIndex(1);self.statusBar().showMessage('Started '+name+' · '+jid)
        def work():
            acquired=False
            try:
                while not job.get('cancel_requested'):
                    acquired=self.manager.begin_external_job(blocking=False)
                    if acquired:break
                    time.sleep(.05)
                if job.get('cancel_requested'):
                    self.bridge.exportFinished.emit({'id':jid,'status':'cancelled','error':None,'result':None});return
                current=json.loads(read_text(Path(job['project_dir'])/'project.json'))
                if source_basis(current,job['project_dir'])['fingerprint']!=job['input_basis']['fingerprint']:
                    raise RuntimeError('Queued export source changed; expected captured revision and asset basis')
                job['status']='running';job['started_at']=time.time();atomic_json(out/'job.json',{k:v for k,v in job.items() if not k.startswith('_')})
                env=dict(os.environ);env['PYTHONPATH']=os.pathsep.join(dict.fromkeys([str(Path(__file__).resolve().parents[1])]+[p for p in sys.path if p]))
                with (out/'worker.log').open('w') as log:
                    process=subprocess.Popen([sys.executable,'-X','utf8','-m','imaginery.cli','--project',job['project_dir'],'command',name,'--file',str(out/'args.json')],stdout=log,stderr=subprocess.STDOUT,env=env,**process_group_options())
                    job['_process']=process
                    if job.get('cancel_requested') and name not in ['export.video','recipe.run']:terminate_process_tree(process)
                    code=process.wait()
                raw=(out/'worker.log').read_text(encoding='utf-8')
                try:result=service_result_from_output(raw)
                except ValueError:
                    if code==0:raise
                    result={'log':raw[-8000:]}
                cancelled=job.get('cancel_requested') or result.get('status')=='cancelled'
                reported=result.get('status')
                succeeded=code==0 and result.get('ok',True) is not False and reported not in {'failed','validation_failed','needs_repair','requires_implementation'}
                if cancelled:status='cancelled'
                elif code==2:status='completed_stale' if reported in {'completed_stale','stale'} else 'candidate'
                elif code==3:status='needs_repair'
                elif succeeded:status='candidate' if reported=='candidate' or result.get('goal_status')=='candidate' else 'completed'
                else:status='validation_failed' if reported=='validation_failed' else 'failed'
                self.bridge.exportFinished.emit({'id':jid,'status':status,'result':result,'error':None if succeeded or cancelled or code in {2,3} else raw[-4000:]})
            except Exception as exc:self.bridge.exportFinished.emit({'id':jid,'status':'failed','error':str(exc),'result':None})
            finally:
                if acquired:self.manager.end_external_job()
        worker=threading.Thread(target=work,daemon=True);job['_thread']=worker;worker.start();self._refresh_jobs();return jid

    def _poll_exports(self):
        for job in self.export_jobs.values():
            if not self._job_in_current_project(job):continue
            if job.get('_shared_service'):
                fresh=self.manager.status(job['id']);was_terminal=job['status'] in TERMINAL
                job.update(fresh)
                if job['status'] in TERMINAL and not was_terminal:
                    self.bridge.exportFinished.emit({k:v for k,v in fresh.items() if k in {'id','status','error','result'}})
                event=job.get('progress',{});total=event.get('total',0)
                if total:self.progress.setValue(round(event.get('completed',0)/max(1,total)*1000))
                continue
            if job['status'] not in ['running','cancelling'] or job['kind']!='export.video':continue
            path=Path(job['request'].get('path',''));report=path.parent/(path.stem+'-frames')/'sequence.json'
            if report.is_file():
                try:
                    record=json.loads(read_text(report));job['progress']=record;total=record.get('frame_count',1);self.progress.setValue(round(record.get('completed_frames',0)/max(1,total)*1000));self.progress.setFormat(f'{record.get("completed_frames",0)} / {total} video frames')
                except (ValueError,OSError):pass

    def _export_finished(self,payload):
        job=self.export_jobs[payload['id']];job.update(payload);job['finished_at']=time.time();job.pop('_process',None)
        result=payload.get('result') or {};actual_revision=result.get('source_revision',result.get('revision'))
        if actual_revision is not None:job['actual_source_revision']=actual_revision
        if result.get('goal_status'):job['goal_status']=result['goal_status']
        if not job.get('_shared_service'):atomic_json(Path(job['output_dir'])/'job.json',{k:v for k,v in job.items() if not k.startswith('_')})
        if not self._job_in_current_project(job):return
        goal_pending=job['status']=='candidate' or job.get('goal_status')=='candidate'
        self.progress.setFormat('Media complete · goal incomplete' if goal_pending and result.get('media_status')=='completed' else 'Goal incomplete' if goal_pending else '%p%')
        self.progress.setValue(1000 if job['status']=='completed' and not goal_pending else 0);self._refresh_jobs();self.log({'export':job['kind'],'status':job['status'],'result':result})
        if job['kind']=='recipe.run':
            self.store.refresh();self.recipe_status.setText('Recipe '+job['status']+' · '+str(result.get('revision',self.store.source['revision'])))
        elif job['kind'] in BACKGROUND_COMMANDS:self.store.refresh()
        if job['status'] in ['failed','validation_failed']:self.report_error(job['kind'],job.get('error'))
        else:self.statusBar().showMessage(job['kind']+(' candidate · goal incomplete' if goal_pending else ' '+job['status']),10000)

    def cancel_export(self,jid):
        job=self.export_jobs[jid]
        if job['status'] in TERMINAL:return
        if job.get('_shared_service'):
            job.update(self.manager.cancel(jid));self._refresh_jobs();return
        job['cancel_requested']=True;job['status']='cancelling';Path(job['request']['cancel_path']).write_text('cancel')
        if job['kind'] not in ['export.video','recipe.run']:
            process=job.get('_process')
            if process and process.poll() is None:terminate_process_tree(process)
        self._refresh_jobs()

    def _walk_navigation(self,mode,dx,dy):
        if self._walk_pending:return
        camera=copy.deepcopy(self.store.source['camera']);p=camera['position'];t=camera['target'];direction=[t[i]-p[i] for i in range(3)];distance=max(.02,math.sqrt(sum(v*v for v in direction)))
        if mode=='orbit':
            yaw=math.atan2(direction[1],direction[0])-dx*.006;pitch=max(-1.45,min(1.45,math.asin(max(-1,min(1,direction[2]/distance)))-dy*.006))
            target=[p[0]+distance*math.cos(pitch)*math.cos(yaw),p[1]+distance*math.cos(pitch)*math.sin(yaw),p[2]+distance*math.sin(pitch)]
            self.command('camera.set',{'patch':{'target':target}});return
        if mode=='rise':self.statusBar().showMessage('Walk keeps eye height. Fly provides vertical movement.',4000);return
        norm=math.hypot(direction[0],direction[1]) or 1;forward=[direction[0]/norm,direction[1]/norm,0];right=[forward[1],-forward[0],0]
        if mode=='dolly':shift=[v*dx*.22 for v in forward]
        elif mode=='pan':shift=[-right[i]*dx*.008-forward[i]*dy*.008 for i in range(3)]
        else:shift=[(right[i]*dx+forward[i]*dy)*.22 for i in range(3)]
        source=self.store.snapshot();revision=source['revision'];project_dir=self.store.project_dir;project_id=source['id'];at=self.playhead if self._timeline_preview else None;evaluated=evaluate_timeline(source,at) if at is not None else source;key=digest({'project_dir':str(project_dir),'entities':evaluated['entities'],'seed':source.get('seed',0)});start=[p[0],p[1],p[2]-1.65+.002];end=[start[i]+shift[i] for i in range(3)];self._walk_pending=True
        self.statusBar().showMessage('Checking walking capsule against source geometry…')
        def work():
            try:
                if self._walk_key!=key:
                    from .snapshot import prepare_snapshot
                    from .physics import CollisionWorld
                    with self.manager.external_job():
                        compiled=prepare_snapshot(source,project_dir,time=at);self._walk_world=CollisionWorld(compiled,project_dir);self._walk_key=key
                result=self._walk_world.sweep_capsule(start,end,radius=.22,height=1.75,max_step=.02)
                newp=[result['position'][0],result['position'][1],result['position'][2]+1.65-.002];translation=[newp[i]-p[i] for i in range(3)]
                self.bridge.walkFinished.emit({'ok':True,'revision':revision,'project_id':project_id,'result':result,'patch':{'position':newp,'target':[t[i]+translation[i] for i in range(3)]}})
            except Exception as exc:self.bridge.walkFinished.emit({'ok':False,'error':str(exc)})
        threading.Thread(target=work,daemon=True).start()

    def _walk_finished(self,payload):
        self._walk_pending=False
        if not payload.get('ok'):self.report_error('Walk',payload.get('error'));return
        if payload.get('project_id')!=self.store.source['id']:return
        self.last_walk=payload['result'];result=self.command('camera.set',{'patch':payload['patch']},expected_revision=payload['revision'])
        if result.get('ok'):
            hits=', '.join(h['entity_id'] for h in payload['result'].get('hits',[]));self.statusBar().showMessage('Walk blocked by '+hits if hits else 'Walk · capsule sweep clear',4000)

    def _finish_smoke(self):
        path=Path(self._smoke_path);path.parent.mkdir(parents=True,exist_ok=True);self.grab().save(str(path));result=self._smoke_result or {};path.with_suffix('.json').write_text(json.dumps({'screenshot':str(path),'job_id':result.get('id'),'job_status':result.get('status'),'frame_path':self.viewport.frame_path,'revision':self.store.source['revision'],'qt_platform':QApplication.platformName()},indent=2));QApplication.instance().exit(0 if result.get('status') in ['completed','completed_stale'] else 1)

    def shutdown(self):
        if getattr(self,'_shutdown_failure',None):raise RuntimeError(self._shutdown_failure)
        if getattr(self,'_shutdown_complete',False):return
        self.poll_timer.stop();self.play_timer.stop();self.preview_timer.stop()
        self._query_cancel.set()
        self.service.session.close()
        if self.service.recording.status().get('status')=='recording':self.service.recording.stop()
        for job in self.manager.jobs.values():
            if not job.get('detached') and job['status'] not in TERMINAL:self.manager.cancel(job['id'])
        failure=None
        for job in self.export_jobs.values():
            if job['status'] not in TERMINAL and not job.get('_shared_service'):
                self.cancel_export(job['id']);process=job.get('_process')
                if process and process.poll() is None:
                    if job['kind']=='recipe.run':
                        try:process.wait(timeout=3)
                        except subprocess.TimeoutExpired:terminate_process_tree(process)
                    else:terminate_process_tree(process)
            worker=job.get('_thread')
            if worker is not None and worker is not threading.current_thread():
                worker.join(timeout=15)
                if worker.is_alive():failure=failure or RuntimeError('Background operation did not retire: '+job['id'])
        try:self.manager.close()
        except Exception as exc:failure=failure or exc
        for worker in self._query_threads:
            if worker is not threading.current_thread():
                worker.join(timeout=15)
                if worker.is_alive():failure=failure or RuntimeError('Native selection operation did not retire')
        if failure is not None:
            # A Qt closeEvent exception must remain visible when main's
            # finally runs; it cannot turn a failed child exit into success.
            self._shutdown_failure=str(failure)
            raise failure
        self._shutdown_complete=True

    def closeEvent(self,event):
        self.shutdown();event.accept()


def main(argv=None):
    parser=argparse.ArgumentParser(description='Imaginery Studio native desktop')
    parser.add_argument('--project',type=Path,default=Path(os.environ.get('IMAGINERY_DEFAULT_PROJECT',ROOT/'projects/01_hallway')))
    parser.add_argument('--offscreen',action='store_true');parser.add_argument('--smoke',type=Path)
    parser.add_argument('--no-auto-render',action='store_true');args=parser.parse_args(argv)
    if args.offscreen or args.smoke:os.environ['QT_QPA_PLATFORM']='offscreen'
    window=None
    try:
        app=QApplication.instance() or QApplication([sys.argv[0]]);app.setApplicationName('Imaginery Studio');app.setOrganizationName('Imaginery');app.setStyle('Fusion')
        for font in (ROOT/'assets/fonts').glob('DejaVuSans*.ttf'):QFontDatabase.addApplicationFont(str(font))
        path=args.project.parent if args.project.is_file() else args.project
        store=ProjectStore.open(path) if (path/'project.json').is_file() else ProjectStore.create(path,'Untitled scene')
        window=StudioWindow(store,auto_render=not args.no_auto_render and not args.smoke);window.show()
        if args.smoke:
            window._smoke_path=args.smoke
            if window.frame_record:
                window._smoke_result=window.frame_record;QTimer.singleShot(150,window._finish_smoke)
            else:QTimer.singleShot(100,lambda:window.render_scene('preview'))
            QTimer.singleShot(240000,lambda:app.exit(2))
        return app.exec()
    finally:
        try:
            if window is not None:window.shutdown()
        finally:
            from .renderer import release_native_resources
            release_native_resources()


if __name__=='__main__':raise SystemExit(main())
