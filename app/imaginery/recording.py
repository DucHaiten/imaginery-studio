"""Record an actual Studio task lifecycle, including command and native evidence.

The service provider records a live operation dashboard with the latest actual
native render.  The Qt provider captures the application's widget pixels on its
GUI thread.  Neither provider invents a replay or substitutes a turntable.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid

from .file_lock import exclusive_file_lock
from .file_io import open_shared, read_text
from .provenance import file_sha256, source_basis
from .store import atomic_json, digest


def canonical_provider(provider):
    provider = {'service_timeline': 'service', 'qt_window': 'qt_widget'}.get(provider, provider)
    if provider not in {'service', 'qt_widget'}:
        raise ValueError('Recording provider must be service or qt_widget')
    return provider


def _safe_value(value):
    """Preserve JSON values and describe non-JSON API objects explicitly."""
    if isinstance(value,dict):return {key:('[redacted]' if str(key).lower() in {'token','authkey','password','secret','api_key','authorization'} else _safe_value(item)) for key,item in value.items()}
    if isinstance(value,(list,tuple)):return [_safe_value(item) for item in value]
    try:
        return json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False))
    except (TypeError, ValueError):
        return {'python_type': type(value).__name__, 'repr': repr(value)[:4000]}


class RecordingSession:
    def __init__(self, store):
        self.store = store
        self.root = store.project_dir / 'recordings'
        self.root.mkdir(parents=True, exist_ok=True)
        self._timer = None
        self._widget = None
        self._manager = None
        self._last_job_event = {}

    def _folder(self, session_id):
        if not re.fullmatch(r'recording_[a-f0-9]{12}', str(session_id)):
            raise ValueError('Invalid recording session ID')
        return self.root / session_id

    def _active_id(self):
        try:
            return json.loads(read_text(self.root/'active.json'))['session_id']
        except FileNotFoundError:
            return None

    def _state(self, session_id):
        return json.loads(read_text(self._folder(session_id)/'session.json'))

    def _captures(self, session_id):
        path=self._folder(session_id)/'captures.jsonl'
        return [json.loads(line) for line in read_text(path).splitlines()] if path.is_file() else []

    def start(self, request=None):
        from .jobs import _process_identity
        from .process_utils import process_group_options
        request = dict(request or {})
        provider = canonical_provider(request.get('provider', 'qt_widget' if self._widget is not None else 'service'))
        if provider == 'qt_widget' and self._widget is None:
            raise ValueError('Qt recording requires an attached application widget')
        fps = request.get('fps', 2)
        if isinstance(fps, bool) or not isinstance(fps, (int, float)) or not math.isfinite(fps) or not .2 <= fps <= 30:
            raise ValueError('Recording fps must be between 0.2 and 30')
        width, height = int(request.get('width', 960)), int(request.get('height', 640))
        if width < 160 or height < 120 or width % 2 or height % 2:
            raise ValueError('Recording dimensions must be even and at least 160 by 120')
        with exclusive_file_lock(self.root/'lifecycle.lock'):
            active = self._active_id()
            if active:
                state = self._state(active)
                if state['status'] in {'recording', 'finalizing'}:
                    if 'provider' in request and state['provider'] != provider:
                        raise ValueError('Active recording uses another provider')
                    return self.status(active)
            self.store.refresh()
            source = self.store.snapshot()
            session_id = 'recording_' + uuid.uuid4().hex[:12]
            folder = self._folder(session_id)
            (folder/'captures').mkdir(parents=True)
            (folder/'source-states').mkdir()
            state = {'schema_version': 1, 'id': session_id, 'status': 'recording', 'project_dir': str(self.store.project_dir),
                     'provider': provider, 'scope': 'actual Studio service commands, state changes and native frame progress' if provider=='service' else 'actual Qt application widget pixels and recorded Studio commands',
                     'fps': float(fps), 'width': width, 'height': height, 'started_at': time.time(),
                     'started_monotonic_ns': time.monotonic_ns(), 'stopped_at': None, 'stopped_elapsed': None,
                     'source_id': source['id'], 'start_revision': source['revision'], 'start_basis': source_basis(source, self.store.project_dir),
                     'owner_pid': None, 'owner_identity': None, 'capture_count': 0, 'capture_chain': '0'*64,
                     'gaps': [], 'event_count': 0,
                     'event_chain': '0'*64, 'last_event': None, 'open_operations': {}, 'native_frames': [],
                     'max_gap_seconds': float(request.get('max_gap_seconds', max(2.0, 3.0/float(fps)))),
                     'requested_start': request.get('requested_start'), 'error': None}
            if not math.isfinite(state['max_gap_seconds']) or state['max_gap_seconds'] <= 1/float(fps):
                raise ValueError('max_gap_seconds must exceed one capture interval')
            atomic_json(folder/'session.json', state)
            atomic_json(self.root/'active.json', {'session_id': session_id})
            self._append(session_id, 'session.start', {'provider': provider, 'scope': state['scope']}, source=source)
            if provider == 'service':
                # Establish the beginning on the caller's actual timeline,
                # before a detached interpreter has finished starting.
                self._dashboard_capture(session_id)
                env = dict(os.environ)
                env['PYTHONPATH'] = os.pathsep.join(dict.fromkeys([str(Path(__file__).parents[1])] + [p for p in sys.path if p]))
                with (folder/'owner.log').open('w') as log:
                    child = subprocess.Popen([sys.executable, '-m', 'imaginery.recording', '--capture', str(folder)],
                                             stdin=subprocess.DEVNULL, stdout=log, stderr=log, env=env, **process_group_options())
                with exclusive_file_lock(folder/'session.lock'):
                    state = self._state(session_id)
                    state.update(owner_pid=child.pid, owner_identity=_process_identity(child.pid))
                    atomic_json(folder/'session.json', state)
                (folder/'start.request').touch()
            else:
                with exclusive_file_lock(folder/'session.lock'):
                    state = self._state(session_id)
                    state.update(owner_pid=os.getpid(), owner_identity=_process_identity(os.getpid()))
                    atomic_json(folder/'session.json', state)
                if self._widget is not None:
                    self._start_qt_timer(session_id)
        return self.status(session_id)

    def _append(self, session_id, kind, payload, *, source=None):
        folder = self._folder(session_id)
        with exclusive_file_lock(folder/'session.lock'):
            state = self._state(session_id)
            if state['status'] not in {'recording', 'finalizing'}:
                return None
            elapsed = max(0.0, (time.monotonic_ns()-state['started_monotonic_ns'])/1e9)
            record = {'sequence': state['event_count'], 'event': kind, 'elapsed_seconds': elapsed,
                      'wall_time': time.time(), 'payload': _safe_value(payload), 'previous_hash': state['event_chain']}
            if source is not None:
                source_hash = digest(source)
                path = folder/'source-states'/(source_hash+'.json')
                if not path.is_file(): atomic_json(path, source)
                record.update(source_id=source['id'], revision=source['revision'], source_hash=source_hash,
                              source_path=str(path), source_file_sha256=file_sha256(path))
            record['hash'] = digest(record)
            with (folder/'events.jsonl').open('a', encoding='utf-8') as stream:
                stream.write(json.dumps(record, ensure_ascii=False, allow_nan=False)+'\n')
                stream.flush(); os.fsync(stream.fileno())
            state.update(event_count=state['event_count']+1, event_chain=record['hash'], last_event=record)
            if kind == 'operation.begin':
                state['open_operations'][payload['operation_id']] = {'name': payload['name'], 'started_elapsed': elapsed}
            elif kind == 'operation.end':
                state['open_operations'].pop(payload['operation_id'], None)
            atomic_json(folder/'session.json', state)
            return record

    def begin_operation(self, name, args=None, *, source=None):
        session_id = self._active_id()
        if not session_id or self._state(session_id)['status'] != 'recording':
            return None
        operation_id = 'operation_' + uuid.uuid4().hex[:12]
        self._append(session_id, 'operation.begin', {'operation_id': operation_id, 'name': name, 'arguments': _safe_value(args or {})}, source=source or self.store.snapshot())
        return {'session_id': session_id, 'operation_id': operation_id, 'name': name}

    def end_operation(self, token, result=None, error=None, *, source=None):
        if not token:
            return
        payload = {**token, 'result': _safe_value(result), 'error': str(error) if error is not None else None,
                   'outcome': 'failed' if error is not None else 'returned'}
        return self._append(token['session_id'], 'operation.end', payload, source=source or self.store.snapshot())

    def record_operation(self, name, args=None, result=None, error=None, before=None, after=None):
        """For already completed callers; begin/end hooks preserve durations."""
        token = self.begin_operation(name, args, source=before)
        return self.end_operation(token, result, error, source=after)

    def record_state_change(self, event=None):
        session_id = self._active_id()
        if session_id:
            return self._append(session_id, 'source.change', _safe_value(event or {}), source=self.store.snapshot())

    def attach_manager(self, manager):
        if self._manager is manager:
            return
        self._manager = manager
        def changed(job):
            session_id = self._active_id()
            if not session_id:
                return
            key = (job.get('status'), job.get('progress', {}).get('completed'), job.get('finished_at'))
            if self._last_job_event.get(job['id']) == key:
                return
            self._last_job_event[job['id']] = key
            self._append(session_id, 'native.job', {k:job.get(k) for k in ('id','status','revision','progress','output_dir','error','started_at','finished_at')})
        manager.subscribe(changed)

    def attach_widget(self, widget):
        """Call on the Qt GUI thread; the QTimer captures actual widget pixels."""
        self._widget = widget
        session_id = self._active_id()
        if session_id and self._state(session_id)['provider'] == 'qt_widget' and self._state(session_id)['status']=='recording':
            self._start_qt_timer(session_id)

    def _start_qt_timer(self, session_id):
        from PySide6.QtCore import QTimer
        if self._timer is not None:
            self._timer.stop(); self._timer.deleteLater()
        timer = QTimer(self._widget)
        self._timer = timer
        state = self._state(session_id)
        def capture():
            if self._state(session_id)['status'] != 'recording':
                timer.stop(); return
            image = self._widget.grab().toImage()
            from PySide6.QtCore import QBuffer, QIODevice
            buffer = QBuffer(); buffer.open(QIODevice.WriteOnly)
            if not image.save(buffer, 'PNG'):
                raise RuntimeError('Qt widget capture failed')
            from PIL import Image
            import io
            self._save_capture(session_id, Image.open(io.BytesIO(bytes(buffer.data()))).convert('RGB'), {'kind':'qt_widget','widget_class':type(self._widget).__name__})
        timer.timeout.connect(capture)
        timer.start(max(1, round(1000/state['fps'])))
        capture()

    def _save_capture(self, session_id, image, provenance):
        from PIL import Image, ImageOps
        folder = self._folder(session_id)
        with exclusive_file_lock(folder/'session.lock'):
            state = self._state(session_id)
            if state['status'] != 'recording':
                return
            elapsed = max(0.0, (time.monotonic_ns()-state['started_monotonic_ns'])/1e9)
            image = ImageOps.pad(image.convert('RGB'), (state['width'],state['height']), method=Image.Resampling.LANCZOS, color=(17,20,26))
            path = folder/'captures'/('capture_%08d.png' % state['capture_count'])
            image.save(path)
            record = {'index': state['capture_count'], 'elapsed_seconds': elapsed, 'path':str(path),
                      'sha256':file_sha256(path),'event_sequence':state['event_count']-1, 'event_chain':state['event_chain'],
                      'provenance':provenance,'previous_hash':state['capture_chain']}
            record['hash']=digest(record)
            with (folder/'captures.jsonl').open('a',encoding='utf-8') as stream:
                stream.write(json.dumps(record,ensure_ascii=False,allow_nan=False)+'\n')
                stream.flush();os.fsync(stream.fileno())
            state['capture_count']+=1
            state['capture_chain']=record['hash']
            state['last_capture_at'] = time.time()
            atomic_json(folder/'session.json', state)

    def _dashboard_capture(self, session_id):
        import io
        from PIL import Image, ImageDraw, ImageOps
        state = self._state(session_id)
        width, height = state['width'], state['height']
        image = Image.new('RGB', (width,height), (17,20,26))
        draw = ImageDraw.Draw(image)
        elapsed = (time.monotonic_ns()-state['started_monotonic_ns'])/1e9
        draw.text((16,12), 'IMAGINERY STUDIO | ACTUAL SERVICE SESSION', fill=(232,238,246))
        draw.text((16,32), f"Elapsed {elapsed:.2f} s | Events {state['event_count']} | Project {state['source_id']}", fill=(156,173,194))
        latest_job = None
        for path in (self.store.project_dir/'renders').glob('*/job.json'):
            try:
                job = json.loads(read_text(path))
                if job.get('created_at',0) < state['started_at']:
                    continue
                if latest_job is None or job.get('created_at',0)>latest_job.get('created_at',0):
                    latest_job = job
            except (ValueError,OSError):
                continue
        provenance = {'kind':'live_service_dashboard','last_event_sequence':state['event_count']-1,
                      'native_frame':None,'native_job':None}
        if latest_job:
            path = Path(latest_job['output_dir'])/'preview.png'
            final = Path(latest_job['output_dir'])/'frame.png'
            if latest_job.get('status') in {'completed','completed_stale'} and final.is_file(): path=final
            provenance['native_job'] = {k:latest_job.get(k) for k in ('id','status','revision','progress','created_at')}
            draw.text((16,52), f"Native job {latest_job['id']} | {latest_job['status']} | revision {latest_job['revision']}", fill=(114,203,178))
            if path.is_file():
                try:
                    with open_shared(path, 'rb') as stream:
                        encoded = stream.read()
                        modified = os.fstat(stream.fileno()).st_mtime
                    with Image.open(io.BytesIO(encoded)) as native:
                        viewport=ImageOps.contain(native.convert('RGB'), (width-32,height-180), Image.Resampling.LANCZOS)
                    image.paste(viewport, ((width-viewport.width)//2,80+(height-180-viewport.height)//2))
                    provenance['native_frame']={'path':str(path),'sha256':hashlib.sha256(encoded).hexdigest(),'mtime':modified}
                except OSError:
                    draw.text((16,90), 'Native frame write in progress', fill=(156,173,194))
            else:
                draw.text((16,90), 'Native producer has not emitted a frame yet', fill=(156,173,194))
        else:
            draw.text((16,85), 'No native frame has been produced during this session yet.', fill=(156,173,194))
        event=state.get('last_event') or {}
        payload=event.get('payload',{})
        draw.text((16,height-88), f"Observed event: {event.get('event','')} | {payload.get('name','')}", fill=(232,238,246))
        detail=json.dumps(payload,ensure_ascii=True,separators=(',',':'))
        columns=max(20,(width-32)//6)
        for row in range(3): draw.text((16,height-67+row*16),detail[row*columns:(row+1)*columns],fill=(156,173,194))
        self._save_capture(session_id,image,provenance)

    def status(self, session_id=None, *, include_captures=False):
        from .jobs import owner_alive
        session_id = session_id or self._active_id()
        if not session_id:
            return {'status':'inactive'}
        state=self._state(session_id)
        state['owner_alive']=owner_alive(state)
        if state['status'] in {'recording','finalizing'} and state.get('owner_pid') and state['owner_alive'] is False:
            state['status']='interrupted'
        state['manifest_path']=str(self._folder(session_id)/'session.json')
        state['captures_path']=str(self._folder(session_id)/'captures.jsonl')
        if include_captures:state['captures']=self._captures(session_id)
        return state

    def stop(self, session_id=None, *, timeout=120):
        session_id=session_id or self._active_id()
        if not session_id: return {'status':'inactive'}
        folder=self._folder(session_id)
        state=self.status(session_id)
        if state['status'] in {'completed','partial','failed'}:
            return self.status(session_id,include_captures=True)
        if self._timer is not None:
            self._timer.stop()
        self.store.refresh()
        final_source=self.store.snapshot()
        self._append(session_id,'session.stop',{'source_basis':source_basis(final_source,self.store.project_dir)},source=final_source)
        with exclusive_file_lock(folder/'session.lock'):
            state=self._state(session_id)
            if state.get('stopped_elapsed') is None:
                state.update(stopped_at=time.time(),stopped_elapsed=(time.monotonic_ns()-state['started_monotonic_ns'])/1e9)
                atomic_json(folder/'session.json',state)
        (folder/'stop.request').touch()
        if state['provider']=='qt_widget' or self.status(session_id)['owner_alive'] is False:
            return self._finalize(session_id)
        deadline=time.monotonic()+timeout
        while time.monotonic()<deadline:
            result=self.status(session_id)
            if result['status'] not in {'recording','finalizing'}: return self.status(session_id,include_captures=True)
            time.sleep(.05)
        raise TimeoutError('Recording finalization is still running; read recording.status')

    def _finalize(self, session_id):
        from PIL import Image
        from .video import validate_encoded_video
        folder=self._folder(session_id)
        with exclusive_file_lock(folder/'finalize.lock'):
            state=self._state(session_id)
            if state['status'] in {'completed','partial','failed'}: return state
            try:
                with exclusive_file_lock(folder/'session.lock'):
                    state=self._state(session_id)
                    if state.get('stopped_elapsed') is None:
                        state.update(stopped_at=time.time(),stopped_elapsed=(time.monotonic_ns()-state['started_monotonic_ns'])/1e9)
                    state['status']='finalizing';atomic_json(folder/'session.json',state)
                captures=self._captures(session_id)
                if not captures: raise ValueError('Recording has no actual captured frames')
                end=state['stopped_elapsed']
                points=[0.0]+[c['elapsed_seconds'] for c in captures]+[end]
                gaps=copy.deepcopy(state.get('gaps', []))
                gaps += [{'start_seconds':a,'end_seconds':b,'duration_seconds':b-a,'reason':'capture interval exceeded declared maximum'}
                      for a,b in zip(points,points[1:]) if b-a>state['max_gap_seconds']]
                if state.get('requested_start') is not None and float(state['requested_start'])<state['started_at']:
                    gaps.insert(0,{'start_wall_time':float(state['requested_start']),'end_wall_time':state['started_at'],
                                   'duration_seconds':state['started_at']-float(state['requested_start']),'reason':'capture started after the requested interval'})
                frames=folder/'encoded-frames';frames.mkdir(exist_ok=True)
                count=max(1,math.ceil(end*state['fps']))
                cursor=0;retained=[];mapping=[]
                for i in range(count):
                    t=i/state['fps']
                    while cursor+1<len(captures) and captures[cursor+1]['elapsed_seconds']<=t: cursor+=1
                    capture=captures[cursor]
                    if file_sha256(capture['path'])!=capture['sha256']: raise ValueError('Captured image bytes changed')
                    target=frames/('frame_%06d.png'%i)
                    shutil.copyfile(capture['path'],target)
                    retained.append(capture['sha256'])
                    mapping.append({'frame':i,'pts_seconds':t,'capture_index':cursor,'capture_elapsed_seconds':capture['elapsed_seconds']})
                ffmpeg=os.environ.get('IMAGINERY_FFMPEG') or shutil.which('ffmpeg')
                if not ffmpeg: raise RuntimeError('FFmpeg is required to finalize the recording')
                candidate=folder/'session.candidate.mp4'
                command=[ffmpeg,'-hide_banner','-loglevel','error','-y','-framerate',str(state['fps']),'-i',str(frames/'frame_%06d.png'),
                         '-c:v','libx264','-threads','1','-preset','fast','-crf','18','-pix_fmt','yuv420p','-movflags','+faststart',str(candidate)]
                result=subprocess.run(command,capture_output=True,text=True,timeout=600)
                if result.returncode: raise RuntimeError('Recording encoder failed: '+result.stderr[-2000:])
                report=validate_encoded_video(candidate,frames,count,state['width'],state['height'],state['fps'],ffmpeg,expected_hashes=retained)
                final=folder/'session.mp4';os.replace(candidate,final)
                state.update(status='partial' if gaps or state['open_operations'] else 'completed',gaps=gaps,
                             media={'path':str(final),'sha256':file_sha256(final),'validation':report,'frame_mapping':mapping},
                             captured_duration_seconds=end,finished_at=time.time(),error=None)
                state['audio']={'present':False,'reason':'Neither configured capture provider supplies audio; this is a silent task recording'}
            except Exception as exc:
                state.update(status='failed',error=str(exc),finished_at=time.time())
            # Event callbacks may continue while the encoder owns the closed
            # capture set. Do not overwrite their committed hash-chain tail
            # with the manifest read before encoding. Only finalization fields
            # belong to this writer; the event/capture counters remain owned by
            # the corresponding append transactions.
            final_fields = ('status', 'media', 'captured_duration_seconds',
                            'finished_at', 'error', 'audio', 'stopped_at',
                            'stopped_elapsed')
            outcome = {key: state[key] for key in final_fields if key in state}
            with exclusive_file_lock(folder/'session.lock'):
                current = self._state(session_id)
                current.update(outcome)
                current['gaps'] = list(current.get('gaps', []))
                for gap in state.get('gaps', []):
                    if gap not in current['gaps']:
                        current['gaps'].append(gap)
                if current['status'] == 'completed' and (current['gaps'] or current['open_operations']):
                    current['status'] = 'partial'
                atomic_json(folder/'session.json',current)
            return self.status(session_id,include_captures=True)

    def verify(self, session_id, *, required_provider=None, required_source_id=None, minimum_revision=None,
               required_content_fingerprint=None):
        """Verify recorded events, source states, image hashes and decoded media."""
        from .video import validate_encoded_video
        if required_provider is not None:required_provider=canonical_provider(required_provider)
        state=self.status(session_id);folder=self._folder(session_id)
        previous='0'*64;events=[];open_operations={}
        for line in read_text(folder/'events.jsonl').splitlines():
            event=json.loads(line);expected=event.pop('hash')
            if event['previous_hash']!=previous or digest(event)!=expected or event['sequence']!=len(events):
                raise ValueError('Recording event sequence or hash chain was altered')
            if events and event['elapsed_seconds']<events[-1]['elapsed_seconds']:
                raise ValueError('Recording timestamps moved backwards')
            if event.get('source_path'):
                path=Path(event['source_path'])
                if file_sha256(path)!=event['source_file_sha256'] or digest(json.loads(read_text(path)))!=event['source_hash']:
                    raise ValueError('Recording source-state bytes changed')
            if event['event']=='operation.begin':open_operations[event['payload']['operation_id']]=event
            if event['event']=='operation.end':
                operation_id=event['payload']['operation_id']
                if operation_id not in open_operations:raise ValueError('Operation end has no recorded begin')
                open_operations.pop(operation_id)
            previous=expected;event['hash']=expected;events.append(event)
        if len(events)!=state['event_count'] or previous!=state['event_chain']:
            raise ValueError('Recording event tail is missing or changed')
        captures=self._captures(session_id)
        previous_capture='0'*64
        if any(b['elapsed_seconds']<a['elapsed_seconds'] for a,b in zip(captures,captures[1:])):
            raise ValueError('Capture timestamps moved backwards')
        for capture in captures:
            claimed=capture['hash'];payload={k:v for k,v in capture.items() if k!='hash'}
            if capture['previous_hash']!=previous_capture or digest(payload)!=claimed:
                raise ValueError('Recording capture sequence or hash chain was altered')
            previous_capture=claimed
            if file_sha256(capture['path'])!=capture['sha256']:
                raise ValueError('Recording capture pixels changed')
            seq=capture['event_sequence']
            if seq>=0 and (seq>=len(events) or events[seq]['hash']!=capture['event_chain']):
                raise ValueError('Capture does not refer to its actual event prefix')
        if len(captures)!=state['capture_count'] or previous_capture!=state['capture_chain']:
            raise ValueError('Recording capture tail is missing or changed')
        reasons=[]
        if state['status']!='completed':reasons.append('session_'+state['status'])
        if state.get('gaps'):reasons.append('capture_gaps')
        if state.get('stopped_elapsed') is not None:
            points=[0.0]+[c['elapsed_seconds'] for c in captures]+[state['stopped_elapsed']]
            if any(b-a>state['max_gap_seconds'] for a,b in zip(points,points[1:])) and 'capture_gaps' not in reasons:
                reasons.append('capture_gaps')
            if state.get('requested_start') is not None and float(state['requested_start'])<state['started_at'] and 'capture_gaps' not in reasons:
                reasons.append('capture_gaps')
        if open_operations:reasons.append('unfinished_operations')
        if required_provider and required_provider!=state['provider']:reasons.append('provider_mismatch')
        if required_source_id and required_source_id!=state['source_id']:reasons.append('project_mismatch')
        observed_revisions=[event['revision'] for event in events if event.get('source_id')==state['source_id'] and 'revision' in event]
        if minimum_revision is not None and (not observed_revisions or max(observed_revisions)<minimum_revision):reasons.append('required_revision_not_recorded')
        stopped_events=[event for event in events if event['event']=='session.stop']
        final_basis=stopped_events[-1]['payload'].get('source_basis') if stopped_events else None
        if required_content_fingerprint is not None and (not final_basis or final_basis.get('content_fingerprint')!=required_content_fingerprint):
            reasons.append('required_content_not_recorded')
        media=state.get('media')
        if not media:reasons.append('no_media')
        elif file_sha256(media['path'])!=media['sha256']:
            raise ValueError('Recording media bytes changed')
        else:
            validation=media['validation']
            hashes=[captures[item['capture_index']]['sha256'] for item in media['frame_mapping']]
            validate_encoded_video(media['path'],folder/'encoded-frames',len(hashes),state['width'],state['height'],state['fps'],validation['decoder'],expected_hashes=hashes)
        return {'status':'PASS' if not reasons else 'FAIL','passed':not reasons,'session_id':session_id,
                'provider':state['provider'],'scope':state['scope'],'source_id':state['source_id'],
                'final_source_basis':final_basis,
                'revision_range':[min(observed_revisions),max(observed_revisions)] if observed_revisions else None,
                'event_count':len(events),'captured_frames':len(captures),'gaps':state.get('gaps',[]),
                'reasons':reasons,'manifest_path':str(folder/'session.json'),'video_path':media.get('path') if media else None}


def _capture_service(folder):
    from .store import ProjectStore
    folder=Path(folder).resolve();state=json.loads(read_text(folder/'session.json'))
    deadline=time.monotonic()+30
    while not (folder/'start.request').exists():
        if time.monotonic()>deadline:raise RuntimeError('Recording owner handoff did not complete')
        time.sleep(.02)
    session=RecordingSession(ProjectStore.open(state['project_dir']))
    next_capture=time.monotonic()
    try:
        while not (folder/'stop.request').exists():
            session._dashboard_capture(state['id'])
            next_capture+=1/state['fps']
            while time.monotonic()<next_capture and not (folder/'stop.request').exists():
                time.sleep(min(.05,max(0,next_capture-time.monotonic())))
        session._dashboard_capture(state['id'])
    except Exception as exc:
        session._append(state['id'],'capture.error',{'error':str(exc)})
        with exclusive_file_lock(folder/'session.lock'):
            state=session._state(state['id']);state['gaps'].append({'reason':'capture process error','error':str(exc)})
            atomic_json(folder/'session.json',state)
    result=session._finalize(state['id'])
    print(json.dumps({'id':result['id'],'status':result['status']}))


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--capture',required=True)
    _capture_service(parser.parse_args().capture)
