"""Observe owned, explicitly bound photos, then request supplementation or review."""
from dataclasses import dataclass,field
from sqlalchemy import select
from app import storage as s
from app.contracts import Fact,Observation,VideoDefect
from app.adapters import ModelError
from app.attachments import image_for_item

@dataclass
class VisionAssessment:
    status: str
    reason: str
    observations: list[Observation] = field(default_factory=list)
    facts: dict[str,Fact] = field(default_factory=dict)
    video_defects: list[VideoDefect] = field(default_factory=list)


def deduplicate_defects(observations):
    """Keep raw frame observations; count one defect per type and location."""
    unique={}
    for observation in observations:
        if observation.timestamp_seconds is None or observation.needs_more_images or observation.conflict:continue
        for finding in observation.findings:
            if finding not in ('damage','stain'):continue
            key=(finding,''.join(observation.location.split()))
            defect=unique.setdefault(key,VideoDefect(finding=finding,location=observation.location))
            if observation.timestamp_seconds not in defect.timestamps:defect.timestamps.append(observation.timestamp_seconds)
    return list(unique.values())

def validate_question_images(db,conversation_id,question):
    """No access by foreign IDs. Unknown associations require clarification."""
    unassigned=[]
    with db.transaction() as c:
        for id in question.attachment_ids:
            attachment=s.get(c,s.attachments,id)
            if not attachment or attachment['conversation_id']!=conversation_id:raise ModelError('attachment_not_found')
            confirmed={b['item_id'] for b in attachment['payload'].get('bindings',[])}
            requested={i.item_id for i in question.items if id in i.attachment_ids}
            if not requested or not requested<=confirmed:unassigned.append(id)
    return unassigned

def _current(c,conversation_id,request_id,context_version):
    conversation=s.get(c,s.conversations,conversation_id);request=s.get(c,s.requests,request_id)
    if not conversation or not request or request['conversation_id']!=conversation_id:raise ModelError('request_not_found')
    if conversation['state']!='ai' or conversation['context_version']!=context_version or request['context_version']!=context_version or request['state'] not in ('queued','running'):
        raise ModelError('stale_result_discarded')
    return conversation

def observe_item(db,settings,models,conversation_id,request_id,context_version,item,product,deadline,allowance):
    from app.model_controls import read as read_model_controls
    if not read_model_controls(db)['vision_enabled']:
        return VisionAssessment('unavailable','暂时无法识图，请补充文字信息或申请人工复核。')
    with db.transaction() as c:
        _current(c,conversation_id,request_id,context_version)
        stored=c.execute(select(s.items).where(s.items.c.conversation_id==conversation_id,s.items.c.item_key==item.item_id)).mappings().first()
        if not stored or stored['product_id']!=item.product_id:raise ModelError('item_not_found')
        previous=stored['payload'].get('image_assessment',{})
        attachments=[]
        for id in item.attachment_ids:
            attachment=s.get(c,s.attachments,id)
            if not attachment or attachment['conversation_id']!=conversation_id:raise ModelError('attachment_not_found')
            attachments.append(attachment)
    if not attachments:return VisionAssessment('need_info','请上传问题位置的清晰近照。')
    images={};hashes=[];sources={};has_video=False
    from app.video import UNREADABLE,ensure_frame_available
    expanded=[]
    charged=getattr(deadline,'decoded_videos',set())
    for attachment in attachments:
        if attachment['payload'].get('source_kind')!='video':
            expanded.append(attachment);continue
        has_video=True
        payload=attachment['payload']
        if payload.get('extraction_state')!='ready':return VisionAssessment('unavailable',UNREADABLE)
        # Upload and recognition share one budget; never grant a new 40 seconds
        # just because extraction happened before question submission.
        if attachment['id'] not in charged:
            deadline.expires-=payload.get('extraction_seconds',0)
            charged.add(attachment['id']);deadline.decoded_videos=charged
        with db.transaction() as c:
            for frame_id in payload.get('frame_ids',[]):
                frame=s.get(c,s.attachments,frame_id)
                if not frame or frame['conversation_id']!=conversation_id or frame['payload'].get('parent_attachment_id')!=attachment['id']:
                    return VisionAssessment('unavailable',UNREADABLE)
                # Bindings come only from the owned parent, never client input.
                frame={**frame,'payload':{**frame['payload'],'bindings':payload.get('bindings',[])}}
                expanded.append(frame);sources[frame_id]=attachment['id']
    truncated=False
    for attachment in expanded:
        if has_video and len(images)>=5:truncated=True;break
        try:ensure_frame_available(settings,attachment)
        except Exception:
            if has_video:return VisionAssessment('unavailable',UNREADABLE)
            raise
        photo=image_for_item(settings,attachment,item.item_id)
        if not photo:return VisionAssessment('need_info','请先确认照片对应的商品及区域。')
        images[attachment['id']]=photo[0];hashes.append(photo[1])
    if not images:return VisionAssessment('unavailable',UNREADABLE)
    if not has_video and len(images)>3:raise ModelError('image_count_invalid')
    if previous.get('unclear') and not (set(hashes)-set(previous.get('hashes',[]))):
        return VisionAssessment('need_info','这些图片已查看过，请补充不同角度或更清晰的近照。')
    try:
        observations=[]
        groups=[{id:value} for id,value in images.items()] if has_video else [images]
        for group in groups:
            if getattr(deadline,'vision_calls',0)>=5:truncated=True;break
            deadline.remaining()
            deadline.vision_calls=getattr(deadline,'vision_calls',0)+1
            current=models.vision(group,deadline,allowance,expected_product={'name':product['name'],'category':product['category']})
            deadline.remaining()
            if len(current)!=len(group) or {o.image_id for o in current}!=set(group):raise ModelError('response_image_mismatch')
            observations.extend(current)
    except ModelError as exc:
        return VisionAssessment('failed',('video_'+exc.code) if has_video else exc.code)
    if not observations:return VisionAssessment('unavailable','已按前 5 帧处理；本商品视频未获观察，请补充清晰照片。')
    deadline.remaining()
    frames={a['id']:a for a in expanded}
    observations=[o.model_copy(update={'item_id':item.item_id,
        **({'image_id':sources[o.image_id],'video_frame_id':o.image_id,
            'timestamp_seconds':frames[o.image_id]['payload']['timestamp_seconds']} if o.image_id in sources else {})}) for o in observations]
    contradictory=any(o.conflict for o in observations)
    positive={v for o in observations if not o.needs_more_images and not o.conflict for v in o.findings if v in ('damage','stain')}
    if positive and any('no_clear_defect' in o.findings for o in observations):contradictory=True
    unclear=contradictory or not positive
    supplemented=bool(previous.get('unclear') and set(hashes)-set(previous.get('hashes',[])))
    video_frames=has_video or any(a['payload'].get('source_kind')=='video_frame' for a in attachments)
    status=('human_review' if supplemented or (contradictory and video_frames) else 'need_info') if unclear else 'answered'
    reason=('补充图片后仍不能可靠判断，需要人工复核。' if supplemented else '请补充问题位置的清晰近照，并确认商品对应关系。') if unclear else '本次照片存在可辨识现象，仍需结合有效政策判断。'
    if contradictory and video_frames:reason='视频关键帧观察冲突，需人工复核；不能据此判断缺陷或退换资格。'
    if truncated:reason+=' 已按前 5 帧处理，其余帧未识别，不代表全片无其他问题。'
    facts={}
    with db.transaction() as c:
        conversation=_current(c,conversation_id,request_id,context_version)
        fresh=s.get(c,s.items,stored['id'])
        for observation in observations:
            record=s.insert(c,s.observations,attachment_id=observation.video_frame_id or observation.image_id,request_id=request_id,payload=observation.model_dump(mode='json'))
            if not unclear:
                for finding in observation.findings:
                    if finding in positive:facts[finding]=Fact(value=True,source='image',source_id=record['id'],context_version=context_version)
                if any(f in positive for f in observation.findings):
                    facts['has_clear_photo']=Fact(value=True,source='image',source_id=record['id'],context_version=context_version)
                    if 'damage' in positive and '开线' in observation.description:
                        facts['seam_open']=Fact(value=True,source='image',source_id=record['id'],context_version=context_version)
        assessment={'unclear':unclear,'hashes':sorted(set(previous.get('hashes',[]))|set(hashes)),'supplement_round':1 if supplemented else previous.get('supplement_round',0),'status':status}
        raw={**fresh['payload'],'image_assessment':assessment,'supplement_round':assessment['supplement_round']}
        raw['facts']={k:v for k,v in raw.get('facts',{}).items() if v['source']!='image'}
        raw['facts'].update({k:v.model_dump(mode='json') for k,v in facts.items()})
        s.update(c,s.items,stored['id'],payload=raw)
        public_items=[]
        for selected in conversation['payload'].get('items',[]):
            if selected['item_id']==item.item_id:
                selected={**selected,'facts':raw['facts'],'supplement_round':assessment['supplement_round']}
            public_items.append(selected)
        s.update(c,s.conversations,conversation_id,payload={**conversation['payload'],'items':public_items})
    return VisionAssessment(status,reason,observations,facts,deduplicate_defects(observations))
