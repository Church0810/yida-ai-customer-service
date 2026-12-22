"""Business router; features are added only after their numbered specification."""
from fastapi import APIRouter, Request, Response, Header, UploadFile, File, Form,Body,Query
from fastapi.responses import FileResponse
from starlette.responses import Response as BinaryResponse

from app import storage as s
from app.contracts import Login, ProductDraft, KnowledgeDraft, ImportConfirm,ItemsUpdate,AttachmentBindings,Question
from app.jobs import conversation_view
from app.contracts import ReviewRequest,HumanReply,Feedback,AdminTest
from app import human
from app import attachments as photos
from app import product_images as catalogue_images
from app.context import update_context
from app import imports as excel
from app.products import list_products, read_product, save_product
from app.knowledge import list_knowledge, save_knowledge, disable_knowledge
from app.publication import publish, activate_due
from app.security import Security, fail
from app.contracts import AccountCreate,ShopUpdate,ModerationTerm
from app import administration as admin_config
from app import ingestion
from app.contracts import IngestRequest
from app.adapters import Deadline
from app import workbench,metric_service
from app.contracts import WorkbenchMetadata,NoticePreferences,QCEntry,EndConversation

def router(db,settings,services):
    api=APIRouter(prefix='/api')
    security=Security(db,settings)
    from app.orders import router as demo_orders_router
    api.include_router(demo_orders_router(db,security))
    from app.refunds import router as demo_refunds_router
    api.include_router(demo_refunds_router(db,security))
    from app.trace import router as trace_router
    api.include_router(trace_router(db,security))
    from app.operations import router as operations_router
    api.include_router(operations_router(db,security))
    from app.knowledge_slices import router as slices_router
    api.include_router(slices_router(db,security,services))

    def staff_actor(request,conversation_id=None):
        actor=security.staff(request)
        if conversation_id is not None:security.staff_conversation(request,conversation_id)
        return security.identity(actor)['account_id']

    @api.put('/admin/staff/presence')
    def presence(request:Request,online:bool=Body(...,embed=True)):
        actor=security.identity(security.staff(request))
        return admin_config.staff_presence(db,actor,online,settings.staff_max_concurrent)

    @api.get('/admin/staff')
    def staff_load(request:Request):
        security.manager(request)
        return admin_config.staff_load(db,settings.staff_max_concurrent)

    @api.post('/admin/staff/reassign/{conversation_id}')
    def reassign(conversation_id:str,request:Request,account_id:str=Body(...,embed=True,min_length=1)):
        actor=security.identity(security.manager(request))
        return human.reassign(db,conversation_id,account_id,actor,settings.staff_max_concurrent)

    from app.model_controls import ModelControls

    @api.get('/admin/model-controls')
    def model_controls_read(request:Request):
        security.admin(request)
        from app.model_controls import read
        return {**read(db),'cloud_calls_enabled':settings.cloud_calls_enabled}

    @api.put('/admin/model-controls')
    def model_controls_write(body:ModelControls,request:Request):
        actor=security.identity(security.admin(request))['account_id']
        from app.model_controls import save
        return {**save(db,body,actor),'cloud_calls_enabled':settings.cloud_calls_enabled}

    @api.get('/admin/workbench/summary')
    def workbench_summary(request:Request):
        actor=staff_actor(request)
        from app.workbench import list_work
        rows=list_work(db,actor)
        return {'waiting_human':sum(r['state']=='waiting_human' for r in rows),'human':sum(r['state']=='human' for r in rows),'timeout':sum(bool(r['timeout']) for r in rows)}

    @api.get('/admin/moderation/terms')
    def moderation_terms(request:Request):
        security.admin(request)
        from app.moderation import list_terms
        return list_terms(db)

    @api.post('/admin/moderation/terms',status_code=201)
    def moderation_add(body:ModerationTerm,request:Request):
        actor=security.identity(security.admin(request))['account_id']
        from app.moderation import add_term
        return add_term(db,body,actor)

    @api.delete('/admin/moderation/terms/{id}')
    def moderation_delete(id:str,request:Request):
        actor=security.identity(security.admin(request))['account_id']
        from app.moderation import delete_term
        return delete_term(db,id,actor)

    @api.get('/admin/costs')
    def cost_report(request:Request):
        security.admin(request)
        from app.costs import report
        return report(db,settings)

    @api.get('/admin/workbench/knowledge')
    def reply_knowledge(request:Request,conversation_id:str):
        security.staff_conversation(request,conversation_id)
        from app.publication import active_knowledge
        with db.transaction() as c:cv=s.get(c,s.conversations,conversation_id)
        if not cv:fail('conversation_not_found',404)
        products={i['product_id'] for i in cv['payload'].get('items',[])}
        return list({r['id']:r for product in products|{None} for r in active_knowledge(db,product_id=product) if r['kind']!='script'}.values())

    @api.post('/admin/regressions/compare')
    def compare_regression(request:Request,body:dict):
        from app.regression import compare
        actor=staff_actor(request)
        if not isinstance(body.get('before'),dict) or not isinstance(body.get('after'),dict):fail('regression_rows_invalid',422)
        return compare(db,body['before'],body['after'],actor)

    @api.get('/admin/metrics')
    def metric_report(request:Request,start:str|None=None,end:str|None=None,days:int=1,demo:bool=False,actor:str|None=None):
        security.manager(request)
        return metric_service.report(db,start,end,days,demo,actor=actor)

    @api.get('/admin/metrics/export')
    def metric_export(request:Request,start:str|None=None,end:str|None=None,days:int=1,demo:bool=False,actor:str|None=None):
        security.manager(request)
        return BinaryResponse(metric_service.csv_bytes(metric_service.report(db,start,end,days,demo,actor=actor)),media_type='text/csv; charset=utf-8',headers={'Content-Disposition':'attachment; filename=yida-metrics.csv'})

    @api.get('/admin/metrics/snapshots')
    def metric_snapshots(request:Request):
        security.manager(request);return metric_service.snapshots(db)

    @api.post('/admin/metrics/snapshots')
    def metric_snapshot(request:Request,body:dict=Body(default={})):
        actor=security.manager(request)
        security.audit(actor,'metrics_snapshot','manual')
        return metric_service.snapshot(db,hour=body.get('hour'),demo=bool(body.get('demo',False)))

    @api.get('/admin/workbench/list')
    def work_list(request:Request,state:str|None=None,query:str|None=None,tag:str|None=None,product_id:str|None=None,from_at:str|None=None,to_at:str|None=None,assigned_actor:str|None=None,verdict:str|None=None):
        return workbench.list_work(db,staff_actor(request),state=state,query=query,tag=tag,product_id=product_id,from_at=from_at,to_at=to_at,assigned_actor=assigned_actor,verdict=verdict)

    @api.put('/admin/workbench/{id}/metadata')
    def work_metadata(id:str,body:WorkbenchMetadata,request:Request):return workbench.metadata(db,id,body,staff_actor(request,id))

    @api.post('/admin/workbench/{id}/read')
    def work_read(id:str,request:Request,body:dict=Body(default={})):return workbench.mark_read(db,id,staff_actor(request,id),body.get('last_message_id'))

    @api.get('/admin/notifications/preferences')
    def notice_preferences(request:Request):return workbench.preferences(db,staff_actor(request))

    @api.put('/admin/notifications/preferences')
    def notice_save_preferences(body:NoticePreferences,request:Request):return workbench.preferences(db,staff_actor(request),body)

    @api.get('/admin/notifications')
    def notices(request:Request):return workbench.notices(db,staff_actor(request),max_concurrent=settings.staff_max_concurrent)

    @api.post('/admin/workbench/{id}/qc')
    def qc(id:str,body:QCEntry,request:Request):return workbench.qc(db,id,body,staff_actor(request,id))

    @api.get('/admin/knowledge-gaps')
    def gaps(request:Request):security.staff(request);return workbench.gaps(db,staff_actor(request))

    @api.post('/admin/knowledge-gaps/{id}/draft')
    def gap_draft(id:str,request:Request):
        actor=security.admin(request)
        return workbench.gap_to_draft(db,id,security.identity(actor)['account_id'])

    @api.get('/admin/policy-templates')
    def policy_templates(request:Request):
        security.staff(request)
        from app.policy_templates import templates
        return {'status':'draft_requires_review','rows':templates()}

    @api.post('/admin/ingest')
    def ingest_batch(body:IngestRequest,request:Request):
        security.admin(request)
        return ingestion.ingest(db,body,services.index_builder)

    @api.get('/admin/ingest/{batch_id}')
    def ingest_read(batch_id:str,request:Request):
        security.admin(request)
        return ingestion.read(db,batch_id)

    @api.post('/admin/ingest/{batch_id}/retry')
    def ingest_retry(batch_id:str,request:Request):
        security.admin(request)
        batch=ingestion.read(db,batch_id)
        return ingestion.ingest(db,IngestRequest.model_validate(batch['request']),services.index_builder,retry=True)

    @api.post('/admin/ingest/{batch_id}/publish')
    def ingest_publish(batch_id:str,request:Request):
        actor=security.admin(request)
        return ingestion.publish_batch(db,batch_id,security.identity(actor)['account_id'])

    @api.get('/admin/knowledge/{knowledge_id}/chunks')
    def knowledge_chunks(knowledge_id:str,request:Request):
        security.staff(request)
        return ingestion.chunks(db,knowledge_id)

    @api.post('/admin/knowledge/{knowledge_id}/rollback')
    def knowledge_rollback(knowledge_id:str,request:Request):
        actor=security.admin(request)
        return ingestion.rollback(db,knowledge_id,security.identity(actor)['account_id'])

    @api.post('/admin/retrieval/debug')
    def retrieval_debug(request:Request,body:dict):
        security.admin(request)
        query=body.get('query');product_id=body.get('product_id');kind=body.get('kind')
        if not isinstance(query,str) or not 1<=len(query)<=4000 or kind not in (None,'faq','material','policy'):fail('validation_error',422)
        if product_id is not None and not isinstance(product_id,str):fail('validation_error',422)
        result=services.retriever.retrieve(query,product_id,Deadline(20),kind=kind)
        candidates=services.index.candidates(query,product_id,Deadline(20),kind=kind) if not result.debug.get('injection_blocked') else {'keyword':[],'semantic':[]}
        return {'no_answer':result.mode=='no_match','mode':result.mode,'debug':result.debug,
                'citations':[c.model_dump(mode='json') for c in result.citations],
                'candidates':{channel:[{'knowledge_id':c['record']['id'],'version':c['record']['version'],'chunk_index':c['chunk_index'],'score':c['score'],'semantic_score':c.get('semantic_score')} for c in candidates[channel]] for channel in ('keyword','semantic')},
                'hits':[{k:v for k,v in g.items() if k!='record'} for g in result.groups]}

    @api.get('/admin/accounts')
    def accounts(request:Request):
        security.admin(request)
        return admin_config.accounts(db)

    @api.post('/admin/accounts',status_code=201)
    def create_account(body:AccountCreate,request:Request):
        actor=security.admin(request)
        result=admin_config.create_account(db,body)
        security.audit(actor,'account_create',result['id'])
        return result

    @api.post('/admin/accounts/{account_id}/disable')
    def disable_account(account_id:str,request:Request):
        actor=security.admin(request)
        result=admin_config.disable_account(db,account_id)
        security.audit(actor,'account_disable',account_id)
        return result

    @api.get('/shop')
    def shop():return admin_config.read_shop(db)

    @api.put('/admin/shop')
    def edit_shop(body:ShopUpdate,request:Request):
        actor=security.admin(request)
        result=admin_config.save_shop(db,body)
        security.audit(actor,'shop_update','yida')
        return result

    @api.get('/admin/config')
    def runtime_config(request:Request):
        security.admin(request)
        return admin_config.runtime_summary(settings)

    @api.post('/admin/demo/catalogue')
    def demo_catalogue(request:Request):
        actor=security.admin(request)
        result=admin_config.demo_catalogue(db)
        security.audit(actor,'demo_catalogue','six_skus')
        return result

    def test_session(request,id):
        actor=security.admin(request)
        with db.transaction() as c:cv=s.get(c,s.conversations,id)
        if not cv or not cv['payload'].get('admin_test') or cv['visitor_id']!='admin_'+actor:fail('test_conversation_not_found',404)
        return cv

    @api.post('/admin/tests/sessions')
    def create_test_session(request:Request):
        actor=security.admin(request)
        with db.transaction() as c:cv=s.insert(c,s.conversations,visitor_id='admin_'+actor,payload={'admin_test':True})
        return human.admin_view(db,cv['id'])

    @api.get('/admin/tests/{conversation_id}')
    def test_detail(conversation_id:str,request:Request):
        test_session(request,conversation_id)
        return human.admin_view(db,conversation_id)

    @api.put('/admin/tests/{conversation_id}/items')
    def test_items(conversation_id:str,body:ItemsUpdate,request:Request):
        test_session(request,conversation_id)
        return update_context(db,conversation_id,body)

    @api.post('/admin/tests',status_code=202)
    def test_ask(body:AdminTest,request:Request):
        test_session(request,body.conversation_id)
        services.jobs.submit(body.conversation_id,body.question)
        return {'conversation_id':body.conversation_id,**services.jobs.read(body.conversation_id,str(body.question.request_id),admin=True)}

    @api.get('/admin/tests/{conversation_id}/requests/{request_id}')
    def test_result(conversation_id:str,request_id:str,request:Request):
        test_session(request,conversation_id)
        return services.jobs.read(conversation_id,request_id,admin=True)

    @api.post('/conversations/{conversation_id}/review')
    def review(conversation_id:str,body:ReviewRequest,request:Request):
        security.conversation(request,conversation_id,write=True)
        return human.transition(db,conversation_id,'review','visitor',body,max_concurrent=settings.staff_max_concurrent)

    @api.post('/conversations/{conversation_id}/end')
    def end(conversation_id:str,request:Request):
        security.conversation(request,conversation_id,write=True)
        return human.transition(db,conversation_id,'end','visitor')

    @api.post('/conversations/{conversation_id}/feedback')
    def feedback(conversation_id:str,body:Feedback,request:Request):
        security.conversation(request,conversation_id,write=True)
        return human.feedback(db,conversation_id,body)

    @api.get('/admin/conversations')
    def review_list(request:Request,state:str|None=None):
        actor=staff_actor(request)
        return human.list_conversations(db,state,actor)

    @api.get('/admin/conversations/{conversation_id}')
    def review_detail(conversation_id:str,request:Request):
        security.staff_conversation(request,conversation_id)
        return human.admin_view(db,conversation_id)

    @api.post('/admin/conversations/{conversation_id}/reply')
    def manual_reply(conversation_id:str,body:HumanReply,request:Request):
        actor=staff_actor(request,conversation_id)
        return human.human_reply(db,conversation_id,body,actor)

    @api.post('/admin/conversations/{conversation_id}/{action}')
    def action(conversation_id:str,action:str,request:Request,body:dict=Body(default={})):
        actor=staff_actor(request,conversation_id)
        if action not in ('takeover','resume','end'):fail('unknown_action',404)
        reason=None
        if action=='end':
            if body.get('reason') not in ('resolved','unresolved','invalid','other'):fail('end_reason_required',422)
            reason=body['reason']
        if action=='resume' and body.get('confirm') is not True:fail('resume_confirmation_required',422)
        return human.transition(db,conversation_id,action,actor,end_reason=reason,max_concurrent=settings.staff_max_concurrent)

    @api.post('/attachments')
    async def upload_attachment(request:Request,conversation_id:str=Form(...),item_id:str|None=Form(None),file:UploadFile=File(...)):
        security.conversation(request,conversation_id,write=True,allow_admin=True)
        is_video=file.content_type in ('video/mp4','video/quicktime') or (file.filename or '').lower().endswith(('.mp4','.mov'))
        content=await file.read((settings.video_max_bytes if is_video else settings.max_image_bytes)+1);await file.close()
        from starlette.concurrency import run_in_threadpool
        return await run_in_threadpool(photos.save_attachment,db,settings,conversation_id,item_id,file.filename,file.content_type,content)

    @api.post('/videos')
    async def upload_video(request:Request,conversation_id:str=Form(...),file:UploadFile=File(...)):
        security.conversation(request,conversation_id,write=True,allow_admin=True)
        content=await file.read(settings.video_max_bytes+1)
        await file.close()
        from app.video import save_video_frames
        from starlette.concurrency import run_in_threadpool
        return await run_in_threadpool(save_video_frames,db,settings,conversation_id,file.filename,file.content_type,content)

    @api.put('/attachments/{attachment_id}/bindings')
    def bind_photo(attachment_id:str,body:AttachmentBindings,request:Request):
        attachment=security.attachment(request,attachment_id,allow_admin=True)
        security.conversation(request,attachment['conversation_id'],write=True,allow_admin=True)
        return photos.bind_attachment(db,attachment_id,body)

    @api.get('/capabilities')
    def capabilities():
        return {'text':services.models.capability('text'),'vision':services.models.capability('vision'),'semantic_search':services.embedding.capability()}

    @api.get('/admin/imports/template')
    def import_template(request:Request):
        security.admin(request)
        return BinaryResponse(excel.workbook_bytes(),media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',headers={'Content-Disposition':'attachment; filename=knowledge-template.xlsx'})

    @api.post('/admin/imports')
    async def import_preview(request:Request,file:UploadFile=File(...)):
        security.admin(request)
        content=await file.read(excel.MAX_BYTES+1)
        await file.close()
        return excel.preview(db,file.filename,content)

    @api.get('/admin/imports/{import_id}')
    def import_read(import_id:str,request:Request):
        security.admin(request)
        return excel.read_import(db,import_id)

    @api.post('/admin/imports/{import_id}/confirm')
    def import_confirm(import_id:str,body:ImportConfirm,request:Request):
        security.admin(request)
        return excel.confirm(db,import_id,body.row_numbers)

    @api.get('/admin/imports/{import_id}/errors')
    def import_errors(import_id:str,request:Request):
        security.admin(request)
        return BinaryResponse(excel.error_workbook(excel.read_import(db,import_id)),media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',headers={'Content-Disposition':'attachment; filename=import-errors.xlsx'})

    @api.get('/admin/knowledge')
    def knowledge(request:Request,kind:str|None=None,product_id:str|None=None,status:str|None=None):
        security.staff(request)
        activate_due(db)
        return list_knowledge(db,kind,product_id,status)

    @api.post('/admin/knowledge/{knowledge_id}/publish')
    def publish_knowledge(knowledge_id:str,request:Request):
        actor=security.admin(request)
        with db.transaction() as c:row=s.get(c,s.knowledge,knowledge_id)
        if not row:fail('knowledge_not_found',404)
        from app.knowledge_slices import latest
        with db.transaction() as c:prepared=latest(c,knowledge_id,row['draft_version'])
        if prepared and prepared['payload'].get('slice_edit'):
            if not prepared['payload'].get('ready'):fail('index_prepare_failed',503)
            result=publish(db,knowledge_id,lambda *args:prepared['payload'])
            security.audit(actor,'knowledge_publish',knowledge_id)
            return result
        batch_id='form_'+knowledge_id+'_'+str(row['draft_version'])
        batch=ingestion.ingest(db,IngestRequest.model_validate({'batch_id':batch_id,'rows':[{'row_no':1,'knowledge_id':knowledge_id,'expected_version':row['draft_version'],'data':row['payload']}]}),services.index_builder,retry=True)
        if batch['state']=='failed':
            code=batch.get('error')
            if code=='batch_validation_failed':fail(batch['items'][0].get('error_code') or 'E_FIELD_REQUIRED',422)
            fail('index_prepare_failed',503)
        ingestion.publish_batch(db,batch_id,security.identity(actor)['account_id'])
        with db.transaction() as c:
            current=s.get(c,s.knowledge,knowledge_id)
        return {'id':knowledge_id,'version':current['draft_version'],'status':'published' if current['online_version']==current['draft_version'] else 'scheduled'}

    @api.post('/admin/knowledge')
    def create_knowledge(body:KnowledgeDraft,request:Request):
        actor=security.admin(request)
        result=save_knowledge(db,body)
        security.audit(actor,'knowledge_create',result['id'])
        return result

    @api.put('/admin/knowledge/{knowledge_id}')
    def edit_knowledge(knowledge_id:str,body:KnowledgeDraft,request:Request,if_match:int=Header(...)):
        actor=security.admin(request)
        result=save_knowledge(db,body,knowledge_id,if_match)
        security.audit(actor,'knowledge_edit',knowledge_id)
        return result

    @api.post('/admin/knowledge/{knowledge_id}/disable')
    def disable(knowledge_id:str,request:Request):
        actor=security.admin(request)
        result=disable_knowledge(db,knowledge_id)
        security.audit(actor,'knowledge_disable',knowledge_id)
        return result

    @api.get('/products')
    def products():
        return list_products(db)

    @api.post('/admin/product-images')
    async def upload_product_image(request:Request,file:UploadFile=File(...)):
        security.admin(request)
        content=await file.read(catalogue_images.MAX_BYTES+1)
        await file.close()
        return catalogue_images.store_image(db,file.filename,file.content_type,content)

    @api.get('/products/{product_id}/images/{image_id}')
    def product_image(product_id:str,image_id:str,request:Request,conversation_id:str|None=None,original:bool=False):
        visitor=security.session(request,'visitor',required=False)
        administrator=security.session(request,'admin',required=False)
        if not visitor and not administrator:fail('authentication_required',401)
        if original:
            security.staff(request)
        if conversation_id is not None:
            # A merchant cookie cannot bypass a visitor's conversation ownership.
            security.conversation(request,conversation_id)
        elif not administrator:
            fail('product_image_conversation_required',403)
        product=read_product(db,product_id)
        if not administrator and not product['active']:fail('product_not_found',404)
        if image_id=='demo' and not original:
            path,mime=catalogue_images.demo_media_path(product['sku']),'image/webp'
        else:
            if not any(image['id']==image_id for image in product.get('images',[])):
                fail('product_image_not_found',404)
            path,mime=catalogue_images.media_path(db,image_id,original=original)
        return FileResponse(path,media_type=mime,headers={'Cache-Control':'private, no-store','X-Content-Type-Options':'nosniff'})

    @api.post('/admin/products/{product_id}/photos')
    async def replace_product_photo(product_id:str,request:Request,file:UploadFile=File(...),
                                    source:str=Form(...),if_match:int=Header(...)):
        actor=security.identity(security.admin(request))['account_id']
        from app.product_photos import replace
        try:
            content=await file.read(catalogue_images.PHOTO_MAX_BYTES+1)
        finally:
            await file.close()
        return replace(db,product_id,if_match,file.filename,file.content_type,content,source,actor)

    @api.get('/admin/products/{product_id}/photos/versions')
    def product_photo_versions(product_id:str,request:Request):
        security.admin(request)
        from app.product_photos import history
        return history(db,product_id)

    @api.post('/admin/products/{product_id}/photos/rollback')
    def rollback_product_photo(product_id:str,request:Request,version:int=Body(...,embed=True,ge=1),
                               if_match:int=Header(...)):
        actor=security.identity(security.admin(request))['account_id']
        from app.product_photos import rollback
        return rollback(db,product_id,version,if_match,actor)

    @api.get('/admin/product-images/{image_id}')
    def admin_product_image(image_id:str,request:Request):
        security.staff(request)
        path,mime=catalogue_images.media_path(db,image_id)
        return FileResponse(path,media_type=mime,headers={'Cache-Control':'private, no-store','X-Content-Type-Options':'nosniff'})

    @api.get('/products/{product_id}')
    def product(product_id:str):
        # Existing owners can still inspect an off-shelf product's chart.
        return read_product(db,product_id)

    @api.get('/admin/products/{product_id}/size-rule-coverage')
    def size_rule_coverage(product_id:str,request:Request):
        security.admin(request)
        from app.size_coverage import analyze_product
        return analyze_product(read_product(db,product_id))

    @api.get('/admin/products')
    def admin_products(request:Request):
        security.staff(request)
        return list_products(db,include_inactive=True)

    @api.post('/admin/products')
    def create_product(body:ProductDraft,request:Request):
        security.admin(request)
        return save_product(db,body)

    @api.put('/admin/products/{product_id}')
    def edit_product(product_id:str,body:ProductDraft,request:Request,if_match:int=Header(...)):
        actor=security.admin(request)
        result=save_product(db,body,product_id,if_match)
        security.audit(actor,'product_edit',product_id)
        return result

    @api.post('/admin/login')
    def login(body:Login,request:Request,response:Response):
        return security.login(request,response,body.password,body.username)

    @api.post('/admin/logout')
    def logout(request:Request,response:Response):
        id=security.staff(request)
        admin_config.staff_presence(db,security.identity(id),False,settings.staff_max_concurrent)
        with db.transaction() as c: c.execute(s.sessions.delete().where(s.sessions.c.id==id))
        response.delete_cookie('yida_admin',path='/')
        return {'authenticated':False}

    @api.get('/admin/session')
    def session(request:Request):
        actor=security.staff(request)
        return {'authenticated':True,**security.identity(actor)}

    @api.post('/conversations')
    def create_conversation(request:Request,response:Response):
        security.origin(request)
        visitor=security.session(request,'visitor',required=False) or security.issue(response,'visitor')
        with db.transaction() as c: row=s.insert(c,s.conversations,visitor_id=visitor)
        return {'id':row['id'],'state':'ai','context_version':1,'items':[],'messages':[]}

    @api.get('/conversations/{conversation_id}')
    def read_conversation(conversation_id:str,request:Request,message_limit:int|None=Query(default=None,ge=1,le=100)):
        row=security.conversation(request,conversation_id)
        return conversation_view(db,conversation_id,message_limit=message_limit)

    @api.get('/conversations/{conversation_id}/messages')
    def read_messages(conversation_id:str,request:Request,before:str|None=None,limit:int=Query(default=30,ge=1,le=100)):
        security.conversation(request,conversation_id)
        from app.jobs import message_page
        return message_page(db,conversation_id,before,limit)

    @api.post('/conversations/{conversation_id}/questions',status_code=202)
    def ask(conversation_id:str,body:Question,request:Request,response:Response):
        security.conversation(request,conversation_id,write=True)
        if not body.items:response.status_code=200
        return services.jobs.submit(conversation_id,body)

    @api.get('/conversations/{conversation_id}/requests/{request_id}')
    def question_state(conversation_id:str,request_id:str,request:Request):
        security.conversation(request,conversation_id)
        return services.jobs.read(conversation_id,request_id)

    @api.put('/conversations/{conversation_id}/items')
    def edit_items(conversation_id:str,body:ItemsUpdate,request:Request):
        security.conversation(request,conversation_id,write=True)
        return update_context(db,conversation_id,body)

    @api.get('/attachments/{attachment_id}')
    def read_attachment(attachment_id:str,request:Request):
        attachment=security.attachment(request,attachment_id,allow_admin=True)
        from app.video import ensure_frame_available
        ensure_frame_available(settings,attachment)
        path=photos.attachment_path(settings,attachment)
        if not path.is_file():fail('attachment_content_missing',404)
        return FileResponse(path,media_type=attachment['payload'].get('content_type','image/png'),headers={'Cache-Control':'private, no-store','X-Content-Type-Options':'nosniff'})

    return api
