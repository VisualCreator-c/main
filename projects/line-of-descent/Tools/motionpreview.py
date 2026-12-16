# Assemble game frames with the in-game music in Blender 5.
from pathlib import Path
import bpy
src=Path(__file__).resolve().parents[1]
frames=sorted((src/'playtest'/'motion').glob('clip????.jpg'))
if len(frames)!=498: raise RuntimeError(f"Expected 498 frames, got {len(frames)}")
# Cut before the camera passes behind the camp lighting and a rock.
frames=frames[:419]+frames[433:487]
bpy.ops.wm.read_factory_settings(use_empty=True)
sc=bpy.context.scene
sc.render.resolution_x=1280
sc.render.resolution_y=720
sc.render.resolution_percentage=100
sc.render.fps=30
sc.frame_start=1
sc.frame_end=len(frames)
sc.view_settings.view_transform='Standard'
sc.render.image_settings.media_type='VIDEO'
sc.render.ffmpeg.format='MPEG4'
sc.render.ffmpeg.codec='H264'
sc.render.ffmpeg.constant_rate_factor='HIGH'
sc.render.ffmpeg.ffmpeg_preset='GOOD'
sc.render.ffmpeg.audio_codec='AAC'
sc.render.ffmpeg.audio_bitrate=192
sc.render.filepath=str(src/'DescentLine-2.3.mp4')
sc.render.use_file_extension=True
sequencer=sc.sequence_editor_create()
seq=sequencer.strips.new_image("Игровые кадры",str(frames[0]),channel=1,frame_start=1)
for frame in frames[1:]:
    seq.elements.append(frame.name)
music=sequencer.strips.new_sound("Summit",str(src/'Unity'/'Assets'/'Resources'/'sndSummit.wav'),channel=2,frame_start=1)
for frame,level in [(1,.04),(16,.64),(426,.64),(len(frames),0.)]:
    music.volume=level
    music.keyframe_insert(data_path='volume',frame=frame)
sc.render.use_sequencer=True
bpy.ops.render.render(animation=True)
print('OUTPUT',sc.render.filepath)

