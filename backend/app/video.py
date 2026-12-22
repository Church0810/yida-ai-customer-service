"""Owned original MP4/MOV plus private JPEG children, decoded without cloud calls."""
from datetime import datetime,timedelta,timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from sqlalchemy import select
from app import storage as s
from app.attachments import attachment_path,storage_path
from fastapi import HTTPException

UNREADABLE='视频暂时无法解析，请补充清晰照片'
ERRORS={'video_too_large':('视频支持MP4/MOV，最多20MB、30秒',413),
    'video_too_long':('视频超过30秒，请裁剪后重传（最多20MB）',422),
    'video_format_invalid':('仅支持MP4/MOV视频，最多20MB、30秒',422),
    'video_unreadable':(UNREADABLE,422)}


def reject(code):
    message,status=ERRORS[code]
    raise HTTPException(status,detail=message,headers={'X-Video-Error':code})


def ensure_frame_available(settings,attachment):
    expires=attachment['payload'].get('expires_at')
    if attachment['payload'].get('source_kind')=='video_frame' and expires and datetime.fromisoformat(expires)<=datetime.now(timezone.utc):
        attachment_path(settings,attachment).unlink(missing_ok=True)
        raise HTTPException(404,'video_frame_expired')


def purge_expired_frames(db,settings):
    with db.transaction() as c:rows=c.execute(select(s.attachments)).mappings().all()
    for row in rows:
        try:ensure_frame_available(settings,row)
        except HTTPException:pass


def _save_file(db,settings,conversation_id,id,extension,content,metadata):
    path=storage_path(settings,id,extension);path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_suffix('.tmp')
    try:
        temporary.write_bytes(content);temporary.replace(path)
        with db.transaction() as c:
            conversation=s.get(c,s.conversations,conversation_id)
            if not conversation or conversation['state']=='ended':
                from app.security import fail
                fail('conversation_not_writable',409)
            payload={'bytes':len(content),'sha256':hashlib.sha256(content).hexdigest(),
                'storage_extension':extension,'bindings':[],**metadata}
            s.insert(c,s.attachments,id=id,conversation_id=conversation_id,payload=payload)
    except BaseException:
        temporary.unlink(missing_ok=True);path.unlink(missing_ok=True);raise
    return {'id':id,'url':'/api/attachments/'+id,**payload}


def save_video_frames(db,settings,conversation_id,filename,mime,content):
    if len(content)>settings.video_max_bytes:reject('video_too_large')
    extension=Path(filename or '').suffix.lower()
    expected={'.mp4':'video/mp4','.mov':'video/quicktime'}.get(extension)
    if not expected or mime not in (expected,'application/octet-stream'):reject('video_format_invalid')
    if len(content)<16 or content[4:8]!=b'ftyp':reject('video_unreadable')
    purge_expired_frames(db,settings)
    started=time.monotonic();video_id=s.new_id();saved=[];original=None
    work=Path(db.path).parent/'video-work';work.mkdir(parents=True,exist_ok=True)
    try:
        original=_save_file(db,settings,conversation_id,video_id,extension,content,
            {'source_kind':'video','content_type':expected,'extraction_state':'extracting','frame_ids':[]})
        with TemporaryDirectory(prefix='decode-',dir=work) as temporary:
            directory=Path(temporary)
            command=[sys.executable,'-X','utf8',str(Path(__file__).with_name('video_worker.py')),
                str(storage_path(settings,video_id,extension)),str(directory),
                str(settings.video_max_duration_seconds),str(settings.video_max_frames),
                str(settings.video_frame_max_side),settings.ffmpeg_path,settings.ffprobe_path]
            try:
                completed=subprocess.run(command,capture_output=True,timeout=settings.video_extract_timeout_seconds,check=False,encoding='utf-8')
                result=json.loads(completed.stdout)
            except (subprocess.TimeoutExpired,ValueError,OSError):result={'error':'video_unreadable'}
            if result.get('error')=='video_too_long':reject('video_too_long')
            error=result.get('error')
            if not error:
                expires=(datetime.now(timezone.utc)+timedelta(days=settings.video_retention_days)).isoformat()
                for frame in result['frames'][:5]:
                    saved.append(_save_file(db,settings,conversation_id,s.new_id(),'.jpg',
                        (directory/frame['file']).read_bytes(),{'source_kind':'video_frame',
                        'video_id':video_id,'parent_attachment_id':video_id,
                        'timestamp_seconds':frame['timestamp_seconds'],'expires_at':expires,
                        'width':frame['width'],'height':frame['height'],'content_type':'image/jpeg'}))
        fields={'frame_ids':[f['id'] for f in saved],'extraction_state':'failed' if error else 'ready',
            'extraction_error':'video_unreadable' if error else None,
            'duration_seconds':result.get('duration_seconds'),
            'extraction_seconds':round(time.monotonic()-started,3)}
        with db.transaction() as c:s.update(c,s.attachments,video_id,payload={**{k:v for k,v in original.items() if k not in ('id','url')},**fields})
        return {**original,**fields,'video_id':video_id,'frames':saved,'frame_count':len(saved),
            'elapsed_seconds':fields['extraction_seconds'],'original_deleted':False,
            'status':'need_info' if error else 'ready',
            'notice':UNREADABLE if error else f'已抽取{len(saved)}帧，请确认视频对应的商品及区域；仅观察关键帧，不覆盖全片。',
            'retention_days':settings.video_retention_days}
    except BaseException:
        for row in saved+([original] if original else []):
            storage_path(settings,row['id'],row['storage_extension']).unlink(missing_ok=True)
            with db.transaction() as c:c.execute(s.attachments.delete().where(s.attachments.c.id==row['id']))
        raise

