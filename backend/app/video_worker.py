"""Local-only ffprobe/ffmpeg decoding in a killable bounded child process."""
import json
from pathlib import Path
import subprocess
import sys


def frame_times(duration,max_frames=5):
    count=min(3 if duration<=10 else 5,max_frames,5)
    return [duration*(i+.5)/count for i in range(count)]


def _probe_with_av(source):
    """ffprobe-free metadata read; PyAV is a locked runtime dependency."""
    import av
    with av.open(str(source)) as container:
        streams=[s for s in container.streams if s.type=='video']
        if len(streams)!=1:return {'streams':[]}
        stream=streams[0]
        duration=container.duration/av.time_base if container.duration else (
            stream.duration*stream.time_base if stream.duration else 0)
        context=stream.codec_context
        return {'format':{'duration':duration},
            'streams':[{'codec_type':'video','width':context.width,'height':context.height}]}


def _probe(source,ffprobe):
    try:
        probe=subprocess.run([ffprobe,'-v','error','-protocol_whitelist','file',
            '-show_entries','format=duration:stream=codec_type,width,height,duration',
            '-of','json',str(source)],capture_output=True,check=True,encoding='utf-8',timeout=5)
        return json.loads(probe.stdout)
    except (OSError,subprocess.SubprocessError,ValueError):
        return _probe_with_av(source)


def extract(source,directory,max_seconds,max_frames,max_side,ffmpeg='ffmpeg',ffprobe='ffprobe'):
    metadata=_probe(source,ffprobe)
    streams=[v for v in metadata.get('streams',[]) if v.get('codec_type')=='video']
    if len(streams)!=1:raise ValueError('video_unreadable')
    stream=streams[0]
    duration=float(metadata.get('format',{}).get('duration') or stream.get('duration') or 0)
    if not 0<duration<=max_seconds:raise ValueError('video_too_long' if duration>max_seconds else 'video_unreadable')
    if not 0<stream['width']*stream['height']<=25_000_000:raise ValueError('video_unreadable')
    frames=[]
    for index,target in enumerate(frame_times(duration,max_frames)):
        filename=f'frame-{index}.jpg'
        scale=f"scale=w='min({min(max_side,800)},iw)':h='min({min(max_side,800)},ih)':force_original_aspect_ratio=decrease"
        subprocess.run([ffmpeg,'-nostdin','-v','error','-protocol_whitelist','file',
            '-threads','1','-ss',str(target),'-i',str(source),'-map','0:v:0',
            '-frames:v','1','-vf',scale,'-q:v','3','-threads','1',str(directory/filename)],
            capture_output=True,check=True,timeout=5)
        from PIL import Image
        with Image.open(directory/filename) as image:width,height=image.size
        frames.append({'file':filename,'timestamp_seconds':round(target,6),'width':width,'height':height})
    return {'duration_seconds':duration,'frames':frames}


if __name__=='__main__':
    try:
        result=extract(Path(sys.argv[1]),Path(sys.argv[2]),int(sys.argv[3]),int(sys.argv[4]),int(sys.argv[5]),*sys.argv[6:8])
    except Exception as exc:
        result={'error':'video_too_long' if str(exc)=='video_too_long' else 'video_unreadable'}
    print(json.dumps(result,ensure_ascii=False))

