"""Bounded xlsx preview and atomic idempotent draft confirmation."""
from datetime import datetime
from io import BytesIO
from zipfile import ZipFile,BadZipFile
import json
from openpyxl import Workbook,load_workbook
from pydantic import ValidationError
from fastapi import HTTPException
from sqlalchemy import select
from app import storage as s
from app.contracts import KnowledgeDraft
from app.knowledge import validate_knowledge,save_knowledge
from app.security import fail

LEGACY_COLUMNS=['knowledge_id','kind','title','sku','body','source','question','synonyms','effective_at','expires_at','scene','variables']
COLUMNS=LEGACY_COLUMNS+['policy_json','tone','trigger_json','banned','fallback']
MAX_BYTES=5*1024*1024

def workbook_bytes(rows=()):
    workbook=Workbook();sheet=workbook.active;sheet.title='knowledge'
    sheet.append(COLUMNS)
    for row in rows: sheet.append([row.get(k,'') for k in COLUMNS])
    sheet.freeze_panes='A2';sheet.auto_filter.ref=sheet.dimensions
    for column in sheet.columns:
        sheet.column_dimensions[column[0].column_letter].width=24
        for cell in column:
            if isinstance(cell.value,str): cell.data_type='s'
    buffer=BytesIO();workbook.save(buffer);return buffer.getvalue()

def preview(db,filename,content):
    if not filename or not filename.lower().endswith('.xlsx'): fail('xlsx_required',422)
    if len(content)>MAX_BYTES: fail('import_too_large',413)
    try:
        with ZipFile(BytesIO(content)) as archive:
            members=archive.infolist()
            if len(members)>200 or sum(i.file_size for i in members)>30*1024*1024 or any(i.flag_bits&1 for i in members):
                fail('xlsx_container_invalid',422)
            if any(i.filename.endswith('vbaProject.bin') or i.filename.startswith('xl/externalLinks/') for i in members):
                fail('xlsx_active_content_forbidden',422)
        workbook=load_workbook(BytesIO(content),read_only=True,data_only=False,keep_links=False)
    except HTTPException: raise
    except Exception: fail('xlsx_invalid_or_encrypted',422)
    try:
        if workbook.sheetnames!=['knowledge']: fail('xlsx_sheet_invalid',422)
        sheet=workbook['knowledge']
        iterator=sheet.iter_rows()
        columns=[cell.value for cell in next(iterator,[])]
        if columns not in (COLUMNS,LEGACY_COLUMNS): fail('E_TEMPLATE_MISSING',422)
        with db.transaction() as c:
            products={r['sku']:r['id'] for r in c.execute(select(s.products)).mappings()}
            existing={r['id']:dict(r) for r in c.execute(select(s.knowledge)).mappings()}
        rows=[];seen_ids=set();seen_signatures=set()
        for number,cells in enumerate(iterator,2):
            if number>1001: fail('import_too_many_rows',413)
            if not any(c.value is not None for c in cells): continue
            values=[c.value for c in cells]
            row={'row_number':number,'status':'valid','operation':'new','error':None}
            try:
                if any(c.data_type=='f' for c in cells): raise ValueError('formula_forbidden')
                if len(values)!=len(columns) or any(v is not None and not isinstance(v,(str,datetime)) for v in values): raise ValueError('invalid_cell_type')
                data={**dict.fromkeys(COLUMNS,''),**dict(zip(columns,[v.isoformat() if isinstance(v,datetime) else (v or '') for v in values]))}
                id=data['knowledge_id'] or None
                if id and id in seen_ids: raise ValueError('duplicate_knowledge_id')
                if id: seen_ids.add(id)
                if id and id not in existing: raise ValueError('unknown_knowledge_id')
                if data['sku'] and data['sku'] not in products: raise ValueError('unknown_product_sku')
                body=dict(kind=data['kind'],title=data['title'],body=data['body'],source=data['source'],product_id=products.get(data['sku']),question=data['question'] or None,synonyms=[v.strip() for v in data['synonyms'].split('|') if v.strip()],effective_at=data['effective_at'],expires_at=data['expires_at'] or None)
                if body['kind']=='policy' and data['policy_json']:body['policy']=json.loads(data['policy_json'])
                if body['kind']=='script': body['script']=dict(scene=data['scene'],variables=[v.strip() for v in data['variables'].split('|') if v.strip()],tone=data['tone'] or None,trigger=json.loads(data['trigger_json']) if data['trigger_json'] else {},forbidden_promises=[v.strip() for v in data['banned'].split('|') if v.strip()],fallback=data['fallback'])
                draft=validate_knowledge(KnowledgeDraft.model_validate(body))
                if draft.kind=='policy' and not draft.policy:raise ValueError('E_POLICY_NO_CONDITION')
                signature=(draft.title.strip(),draft.product_id,draft.body.strip())
                duplicate=signature in seen_signatures or any((v['payload']['title'].strip(),v['payload'].get('product_id'),v['payload']['body'].strip())==signature for k,v in existing.items() if k!=id)
                seen_signatures.add(signature)
                row.update(knowledge_id=id,expected_version=existing[id]['draft_version'] if id else None,draft=draft.model_dump(mode='json'),operation='update' if id else 'new')
                if duplicate: row.update(status='conflict',error='possible_duplicate_skip_or_edit')
            except (ValueError,ValidationError,HTTPException) as exc:
                reason=exc.detail if isinstance(exc,HTTPException) else (str(exc) if not isinstance(exc,ValidationError) else 'invalid_fields_or_date')
                row.update(status='error',error=reason[:200])
            rows.append(row)
    finally: workbook.close()
    payload={'rows':rows,'counts':{key:sum(r['status']==key for r in rows) for key in ('valid','error','conflict')},'result':None}
    with db.transaction() as c: task=s.insert(c,s.imports,state='preview',payload=payload)
    return {'id':task['id'],**payload}

def read_import(db,id):
    with db.transaction() as c: row=s.get(c,s.imports,id)
    if not row: fail('import_not_found',404)
    return {'id':id,'state':row['state'],**row['payload']}

def confirm(db,id,row_numbers):
    if len(row_numbers)!=len(set(row_numbers)): fail('duplicate_row_selection',422)
    with db.transaction() as c:
        # Acquire the write reservation before inspecting the idempotency state.
        c.exec_driver_sql('BEGIN IMMEDIATE')
        task=s.get(c,s.imports,id)
        if not task: fail('import_not_found',404)
        if task['state']=='confirmed': return task['payload']['result']
        rows={r['row_number']:r for r in task['payload']['rows']}
        if any(r['status']!='valid' for r in rows.values()) or set(row_numbers)!=set(rows):fail('import_batch_incomplete',409)
        if any(n not in rows or rows[n]['status']!='valid' for n in row_numbers): fail('import_unresolved_rows',409)
        # A second valid preview may have been confirmed since this preview.
        # Check the final signatures under the same write reservation as saves.
        replacing={r['knowledge_id'] for r in rows.values() if r['knowledge_id']}
        signatures=set()
        for current in c.execute(select(s.knowledge)).mappings():
            if current['id'] not in replacing:
                data=current['payload']
                signatures.add((data['title'].strip(),data.get('product_id'),data['body'].strip()))
        for row in rows.values():
            data=row['draft'];signature=(data['title'].strip(),data.get('product_id'),data['body'].strip())
            if signature in signatures:fail('import_duplicate_conflict',409)
            signatures.add(signature)
        result={'new':0,'updated':0,'skipped':len(rows)-len(row_numbers),'failed':0,'knowledge_ids':[]}
        for number in row_numbers:
            row=rows[number]
            saved=save_knowledge(db,KnowledgeDraft.model_validate(row['draft']),row['knowledge_id'],row['expected_version'],connection=c)
            result['updated' if row['knowledge_id'] else 'new']+=1
            result['knowledge_ids'].append(saved['id'])
        payload={**task['payload'],'result':result}
        s.update(c,s.imports,id,state='confirmed',payload=payload)
    return result

def error_workbook(task):
    workbook=Workbook();sheet=workbook.active;sheet.title='errors'
    sheet.append(['row_number','status','error'])
    for row in task['rows']:
        if row['status']!='valid': sheet.append([row['row_number'],row['status'],row['error']])
    for row in sheet:
        for cell in row:
            if isinstance(cell.value,str): cell.data_type='s'
    buffer=BytesIO();workbook.save(buffer);return buffer.getvalue()
