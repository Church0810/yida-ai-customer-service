"""Owned attachments, clean raster copies and explicit product-region bindings."""
import base64
import hashlib
from io import BytesIO
from pathlib import Path
import re
import warnings
from PIL import Image,ImageOps,UnidentifiedImageError
from sqlalchemy import select
from starlette.responses import JSONResponse
from fastapi import HTTPException
from app import storage as s
from app.security import fail

MAX_IMAGE_BYTES=10_000_000
MAX_PIXELS=25_000_000
FORM_OVERHEAD=128*1024
MAX_VIDEO_BYTES=20_000_000

class BodyLimitMiddleware:
    def __init__(self,app):self.app=app
    async def __call__(self,scope,receive,send):
        if scope['type']!='http' or scope['method'] not in ('POST','PUT','PATCH'):
            return await self.app(scope,receive,send)
        path=scope['path']
        product_photo=bool(re.fullmatch(r'/api/admin/products/[^/]+/photos',path))
        limit=(MAX_IMAGE_BYTES+FORM_OVERHEAD if product_photo else (MAX_VIDEO_BYTES+FORM_OVERHEAD if path in ('/api/videos','/api/attachments') else (2*1024*1024+FORM_OVERHEAD if path=='/api/admin/product-images' else (5*1024*1024+FORM_OVERHEAD if path=='/api/admin/imports' else 1024*1024))))
        headers=dict(scope['headers'])
        try:length=int(headers.get(b'content-length',b'0'))
        except ValueError:
            return await JSONResponse({'error':'content_length_invalid','detail':'请求长度无效'},status_code=400)(scope,receive,send)
        if length>limit:
            return await JSONResponse({'error':'product_photo_too_large' if product_photo else 'video_too_large' if path=='/api/videos' else 'request_too_large','detail':'视频仅支持MP4，最多20MB、30秒' if path=='/api/videos' else '请求超过大小限制'},status_code=413)(scope,receive,send)
        # Drain with a hard bound even for endpoints that do not consume a body.
        # Checking only receive() calls from the handler leaves body-less routes open.
        total=0;parts=[];disconnected=False
        while True:
            message=await receive()
            if message['type']=='http.disconnect':disconnected=True;break
            chunk=message.get('body',b'');total+=len(chunk)
            if total>limit:
                return await JSONResponse({'error':'product_photo_too_large' if product_photo else 'video_too_large' if path=='/api/videos' else 'request_too_large','detail':'视频仅支持MP4，最多20MB、30秒' if path=='/api/videos' else '请求超过大小限制'},status_code=413)(scope,receive,send)
            parts.append(chunk)
            if not message.get('more_body',False):break
        pending=True
        async def replay():
            nonlocal pending
            if pending:
                pending=False
                if disconnected:return {'type':'http.disconnect'}
                return {'type':'http.request','body':b''.join(parts),'more_body':False}
            return await receive()
        return await self.app(scope,replay,send)

def clean_photo(filename,content_type,content):
    if len(content)>MAX_IMAGE_BYTES:fail('image_too_large',413)
    suffix=Path(filename or '').suffix.lower()
    expected={'.png':'PNG','.jpg':'JPEG','.jpeg':'JPEG','.webp':'WEBP'}.get(suffix)
    if not expected:fail('image_extension_invalid',422)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error',Image.DecompressionBombWarning)
            with Image.open(BytesIO(content)) as source:
                if source.format!=expected:fail('image_format_mismatch',422)
                if source.width*source.height>MAX_PIXELS or getattr(source,'n_frames',1)!=1:fail('image_pixels_or_frames_invalid',422)
                mime={'PNG':'image/png','JPEG':'image/jpeg','WEBP':'image/webp'}[source.format]
                if content_type and content_type not in (mime,'application/octet-stream'):fail('image_mime_mismatch',422)
                source.verify()
            with Image.open(BytesIO(content)) as source:
                oriented=ImageOps.exif_transpose(source);oriented.load()
                cleaned=Image.new('RGB',oriented.size,'white')
                if 'A' in oriented.getbands():cleaned.paste(oriented.convert('RGB'),mask=oriented.getchannel('A'))
                else:cleaned.paste(oriented.convert('RGB'))
                buffer=BytesIO();cleaned.save(buffer,format='PNG');raw=buffer.getvalue()
                if len(raw)>20*1024*1024:fail('image_processed_too_large',413)
                return raw,cleaned.width,cleaned.height
    except HTTPException:raise
    except Exception:fail('image_invalid',422)

def storage_path(settings,id,extension='.png'):
    if not re.fullmatch(r'[a-f0-9]{32}',id):fail('attachment_not_found',404)
    if extension not in ('.png','.jpg','.mp4','.mov'):fail('attachment_not_found',404)
    root=settings.attachments_dir.resolve();target=(root/(id+extension)).resolve()
    if target.parent!=root:fail('attachment_not_found',404)
    return target


def attachment_path(settings,attachment):
    return storage_path(settings,attachment['id'],attachment['payload'].get('storage_extension','.png'))

def save_attachment(db,settings,conversation_id,item_key,filename,content_type,content):
    if content_type in ('video/mp4','video/quicktime') or Path(filename or '').suffix.lower() in ('.mp4','.mov'):
        from app.video import save_video_frames
        result=save_video_frames(db,settings,conversation_id,filename,content_type,content)
        if item_key:
            from app.contracts import AttachmentBindings
            with db.transaction() as c:version=s.get(c,s.conversations,conversation_id)['context_version']
            bound=bind_attachment(db,result['id'],AttachmentBindings(context_version=version,bindings=[{'item_id':item_key,'box':None}]))
            result.update(bound)
        return result
    if len(content)>settings.max_image_bytes:fail('image_too_large',413)
    clean,width,height=clean_photo(filename,content_type,content)
    id=s.new_id();path=storage_path(settings,id);path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_suffix('.tmp')
    try:
        temporary.write_bytes(clean);temporary.replace(path)
        with db.transaction() as c:
            conversation=s.get(c,s.conversations,conversation_id)
            if not conversation or conversation['state']=='ended':fail('conversation_not_writable',409)
            item=None
            if item_key:
                item=c.execute(select(s.items).where(s.items.c.conversation_id==conversation_id,s.items.c.item_key==item_key)).mappings().first()
                if not item or item_key not in {i['item_id'] for i in conversation['payload'].get('items',[])}:fail('item_not_found',422)
            payload={'width':width,'height':height,'bytes':len(clean),'sha256':hashlib.sha256(clean).hexdigest(),'bindings':[{'item_id':item_key,'box':None}] if item else []}
            row=s.insert(c,s.attachments,id=id,conversation_id=conversation_id,item_id=item['id'] if item else None,payload=payload)
    except BaseException:
        temporary.unlink(missing_ok=True);path.unlink(missing_ok=True);raise
    return {'id':id,'url':'/api/attachments/'+id,**payload}

def bind_attachment(db,attachment_id,body):
    with db.transaction() as c:
        c.exec_driver_sql('BEGIN IMMEDIATE')
        attachment=s.get(c,s.attachments,attachment_id)
        if not attachment:fail('attachment_not_found',404)
        if attachment['payload'].get('source_kind')=='video_frame' and attachment['payload'].get('parent_attachment_id'):
            fail('bind_parent_video_required',422)
        conversation=s.get(c,s.conversations,attachment['conversation_id'])
        if conversation['state']=='ended':fail('conversation_ended',409)
        if conversation['context_version']!=body.context_version:fail('context_version_conflict',409)
        active={i['item_id']:i for i in conversation['payload'].get('items',[])}
        if not set(b.item_id for b in body.bindings)<=set(active):fail('item_not_found',422)
        bindings=[b.model_dump(mode='json') for b in body.bindings]
        if bindings==attachment['payload'].get('bindings'):return {'context_version':body.context_version,'bindings':bindings}
        version=body.context_version+1
        target_ids={b.item_id for b in body.bindings}
        previous_ids={b['item_id'] for b in attachment['payload'].get('bindings',[])}
        for key,item in active.items():
            if key not in (target_ids|previous_ids):continue
            refs=[a for a in item['attachment_ids'] if a!=attachment_id]
            if key in target_ids:refs.append(attachment_id)
            if len(refs)>3:fail('item_image_count_invalid',422)
            item['attachment_ids']=refs
            item['facts']={k:v for k,v in item.get('facts',{}).items() if v['source']!='image'}
            stored=c.execute(select(s.items).where(s.items.c.conversation_id==conversation['id'],s.items.c.item_key==key)).mappings().one()
            s.update(c,s.items,stored['id'],payload={**stored['payload'],**item})
        s.update(c,s.attachments,attachment_id,payload={**attachment['payload'],'bindings':bindings})
        s.update(c,s.conversations,conversation['id'],context_version=version,payload={**conversation['payload'],'items':list(active.values())})
        c.execute(s.requests.update().where(s.requests.c.conversation_id==conversation['id'],s.requests.c.state.in_(['queued','running'])).values(state='cancelled'))
    return {'context_version':version,'bindings':bindings}

def image_for_item(settings,attachment,item_id):
    from app.video import ensure_frame_available
    ensure_frame_available(settings,attachment)
    binding=next((b for b in attachment['payload'].get('bindings',[]) if b['item_id']==item_id),None)
    if not binding:return None
    path=attachment_path(settings,attachment)
    if not path.is_file():fail('attachment_content_missing',404)
    with Image.open(path) as image:
        if binding.get('box'):
            x0,y0,x1,y1=binding['box']
            box=(int(x0*image.width),int(y0*image.height),int(x1*image.width),int(y1*image.height))
            if box[2]<=box[0] or box[3]<=box[1]:fail('image_region_too_small',422)
            image=image.crop(box)
        fmt='JPEG' if attachment['payload'].get('source_kind')=='video_frame' else 'PNG'
        buffer=BytesIO();image.save(buffer,format=fmt);raw=buffer.getvalue()
    return 'data:image/'+('jpeg' if fmt=='JPEG' else 'png')+';base64,'+base64.b64encode(raw).decode(),hashlib.sha256(raw).hexdigest()
