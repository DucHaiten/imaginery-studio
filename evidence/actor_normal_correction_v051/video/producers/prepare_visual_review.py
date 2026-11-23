from pathlib import Path
from fractions import Fraction
import hashlib,json,subprocess
from PIL import Image,ImageDraw,ImageFont
from consume_oral_media_v051 import decoded_video,record,executable
OUT=Path(__file__).resolve().parent
VIDEO=OUT/'native-oblique-speech-review.mp4'
FRAMES=OUT/'decoded-frames';SHEETS=OUT/'contact-sheets'
if FRAMES.exists() or SHEETS.exists(): raise ValueError('Preserve existing decoded review outputs')
FRAMES.mkdir();SHEETS.mkdir()
command=[executable('ffmpeg'),'-v','error','-i',str(VIDEO),'-map','0:v:0','-vsync','0','-start_number','0',str(FRAMES/'frame_%06d.png')]
subprocess.run(command,check=True,capture_output=True,timeout=120)
media=decoded_video(VIDEO); records=[]
for index,data in enumerate(media['frames']):
 path=FRAMES/f'frame_{index:06d}.png'
 with Image.open(path) as im:
  rgb=im.convert('RGB');pixelsha=hashlib.sha256(rgb.tobytes()).hexdigest()
 if pixelsha!=data['rgb_sha256']:raise AssertionError('PNG decoded pixels differ from independently decoded raw video')
 records.append({'frame_index':index,'file':str(path),**record(path),'pts':data['pts'],'time_base':data['time_base'],'time_seconds':data['time_seconds'],'decoded_rgb_sha256':pixelsha})
font_path=Path('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf')
font=ImageFont.truetype(str(font_path),16) if font_path.exists() else ImageFont.load_default()
cell=320;label=27;gap=7;columns=3;rows=3;per_sheet=columns*rows;sheets=[]
for begin in range(0,len(records),per_sheet):
 subset=records[begin:begin+per_sheet]
 canvas=Image.new('RGB',(columns*cell+(columns+1)*gap,rows*(cell+label)+(rows+1)*gap),(22,25,31));draw=ImageDraw.Draw(canvas)
 for slot,item in enumerate(subset):
  x=gap+(slot%columns)*(cell+gap);y=gap+(slot//columns)*(cell+label+gap)
  with Image.open(item['file']) as image:
   canvas.paste(image.convert('RGB').resize((cell,cell),Image.Resampling.LANCZOS),(x,y+label))
  draw.text((x+4,y+3),f"Frame {item['frame_index']:02d}   t = {item['time_seconds']:.6f} s",font=font,fill=(239,242,247))
 path=SHEETS/f'sheet_{begin//per_sheet:02d}.png';canvas.save(path)
 sheets.append({'sheet_index':begin//per_sheet,**record(path),'frame_indices':[item['frame_index'] for item in subset],'view_tile_dimensions':[cell,cell],'native_dimensions':[media['width'],media['height']],'view_only_resampling':'Lanczos; original decoded PNGs unchanged'})
(OUT/'visual-review-manifest.json').write_text(json.dumps({'schema':'imaginery.corrected-normal-video-observation-input.v1','video':record(VIDEO),'decode_command':command,'frame_count':len(records),'every_decoded_png_matches_raw_rgb_hash':True,'frames':records,'sheets':sheets,'actual_visual_review':'pending observer','normal_speed_playback_observed':False,'audio_listened':False},indent=2)+'\n')
print(json.dumps({'frames':len(records),'sheets':[s['path'] for s in sheets]}))
