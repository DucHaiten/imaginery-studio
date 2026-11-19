#!/usr/bin/env python3
"""Re-encode saved small QA videos from their retained PNG inputs.

Known-invalid originals are archived. No source, frame PNG or native render is
changed. This records a later encoding repair, never a new original test pass.
"""
from pathlib import Path
import hashlib,json,os,runpy,shutil,subprocess,sys,time

ROOT=Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT/'launch.py'),run_name='encoded_evidence_repair_bootstrap')
import numpy as np
from PIL import Image


def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def main():
    encoder=ROOT/'runtime/bin/ffmpeg';decoder=Path('/usr/bin/ffmpeg')
    assert decoder.is_file(),'The independent decoder is required for this repair audit'
    out=ROOT/'evidence/release/encoder-color';out.mkdir(parents=True,exist_ok=True)
    archive=ROOT/'diagnostics/encoder-simd-failure';records=[]
    candidates=[p for p in sorted((ROOT/'evidence').rglob('*.mp4'))
                if not p.is_relative_to(ROOT/'evidence/review')
                and not p.is_relative_to(ROOT/'evidence/video/05_coast')
                and 'functional-walkthrough' not in p.name
                and not p.name.endswith('.repaired.mp4')]
    for path in candidates:
        metadata_path=path.with_suffix('.json')
        if not metadata_path.is_file():metadata_path=path.parent/'video.json'
        if not metadata_path.is_file():raise FileNotFoundError('No frame metadata for '+str(path))
        metadata=json.loads(metadata_path.read_text())
        frames=path.parent/(path.stem+'-frames')
        if not frames.is_dir():
            if metadata.get('encoder_repair',{}).get('source_png_directory'):frames=Path(metadata['encoder_repair']['source_png_directory'])
            else:
                original_output=Path(metadata['output_path']);frames=original_output.parent/(original_output.stem+'-frames')
        count=int(metadata['frame_count']);fps=float(metadata['fps']);width,height=metadata['dimensions']
        pngs=[frames/f'frame_{i:06d}.png' for i in range(count)]
        assert all(p.is_file() for p in pngs),(path,frames)
        old_hash=sha(path);temporary=path.with_name(path.stem+'.repaired.mp4')
        command=[str(encoder),'-hide_banner','-loglevel','error','-y','-framerate',str(fps),'-i',str(frames/'frame_%06d.png'),'-frames:v',str(count),'-c:v','libx264','-crf','18','-pix_fmt','yuv420p','-threads','2','-movflags','+faststart',str(temporary)]
        encoded=subprocess.run(command,capture_output=True,timeout=120)
        assert encoded.returncode==0,encoded.stderr.decode(errors='replace')
        decoded=subprocess.run([str(decoder),'-hide_banner','-loglevel','error','-i',str(temporary),'-pix_fmt','rgb24','-f','rawvideo','pipe:1'],capture_output=True,timeout=120)
        assert decoded.returncode==0,decoded.stderr.decode(errors='replace')
        assert len(decoded.stdout)==count*width*height*3
        rgb=np.frombuffer(decoded.stdout,dtype=np.uint8).reshape(count,height,width,3).astype(np.int16)
        errors=[]
        for image,png in zip(rgb,pngs):
            source=np.asarray(Image.open(png).convert('RGB'),dtype=np.int16)
            assert source.shape==(height,width,3)
            errors.append(float(np.mean(np.abs(image-source))))
        assert max(errors)<=16,(path,errors)
        archived=archive/path.relative_to(ROOT);archived.parent.mkdir(parents=True,exist_ok=True)
        if not archived.exists():shutil.copy2(path,archived)
        old_metadata=archive/metadata_path.relative_to(ROOT);old_metadata.parent.mkdir(parents=True,exist_ok=True)
        if not old_metadata.exists():shutil.copy2(metadata_path,old_metadata)
        os.replace(temporary,path)
        record={'status':'color_verified_reencode','scope':'Later encoding repair from retained PNG inputs; no new native render or retroactive original test claim','path':str(path.relative_to(ROOT)),'archived_invalid_mp4':str(archived.relative_to(ROOT)),'original_sha256':old_hash,'sha256':sha(path),'encoder_sha256':sha(encoder),'decoder_sha256':sha(decoder),'dimensions':[width,height],'frame_count':count,'fps':fps,'source_png_directory':str(frames),'source_png_sha256':[sha(p) for p in pngs],'frame_mae_255':errors,'maximum_frame_mae_255':max(errors),'command':command}
        metadata.update(output_path=str(path),bytes=path.stat().st_size,sha256=record['sha256'],encoder_repair=record)
        metadata_path.write_text(json.dumps(metadata,indent=2));records.append(record)
        print('REPAIRED',record['path'],'max MAE',record['maximum_frame_mae_255'],flush=True)
    report={'status':'passed','scope':'Saved small regression clips repaired from native PNG inputs; originals remain labeled diagnostics','encoder_sha256':sha(encoder),'video_count':len(records),'maximum_frame_mae_255':max(r['maximum_frame_mae_255'] for r in records),'records':records}
    (out/'reencoded-evidence.json').write_text(json.dumps(report,indent=2));print('PASS',len(records),'videos',flush=True)


if __name__=='__main__':main()
