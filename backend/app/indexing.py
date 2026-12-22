"""Actual local BGE vectors, jieba FTS5 tokens, and immutable publication artifacts."""
import hashlib
import json
import logging
import re
import warnings
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError
with warnings.catch_warnings():
    warnings.simplefilter('ignore',DeprecationWarning)
    import jieba
jieba.setLogLevel(logging.ERROR)
from app import storage as s
from app.adapters import Deadline,ModelError
from app.publication import active_knowledge
from app.chunker import chunk_text
from app.body_measurements import measurement_tokens, unit_of
from app.retrieval_synonyms import SYNONYMS

def tokenize(text):
    return ' '.join(token for token in jieba.cut(text.lower()) if re.fullmatch(r'[\w\u4e00-\u9fff]+',token))


def expand_query(query):
    """Expand only the search input; preserve original message and indexed source."""
    additions = {canonical for alias, canonical in SYNONYMS.items() if alias.lower() in query.lower()}
    for match, value in measurement_tokens(query)[:2]:
        if not unit_of(match):
            if 150 <= value <= 220:
                additions.add(f'{value:g}cm')
                additions.add('身高')
            elif 30 <= value <= 150:
                additions.add(f'{value:g}kg')
                additions.add('体重')
        elif unit_of(match) in ('kg', '公斤', '千克'):
            additions.add('体重')
        elif unit_of(match) in ('cm', '厘米'):
            additions.add('身高')
    if additions & {'身高', '体重'}:
        additions.add('尺码')
    return query + (' ' + ' '.join(sorted(additions)) if additions else '')


def keyword_expression(query):
    terms = set(tokenize(query).split())
    expanded = set(terms)
    for term in terms:
        if re.fullmatch(r'[\u4e00-\u9fff]{2,}', term):
            expanded.update(term[i:i+2] for i in range(len(term)-1))
    return ' OR '.join('"' + term.replace('"', '""') + '"' +
        ('*' if re.fullmatch(r'[\u4e00-\u9fff]{2,}', term) else '') for term in sorted(expanded))

def install_fts(connection,publication_id,id,version,artifact):
    if artifact.get('index_mode')!='bge_fts5':return
    connection.exec_driver_sql('DELETE FROM knowledge_fts WHERE publication_id=?',(publication_id,))
    for index,chunk in enumerate(artifact['chunks']):
        connection.exec_driver_sql('INSERT INTO knowledge_fts VALUES (?,?,?,?,?)',(publication_id,id,version,index,chunk['tokens']))

class IndexService:
    def __init__(self,db,embedding):self.db=db;self.embedding=embedding
    def prepare(self,id,version,data):
        deadline=Deadline(120)
        prefix='\n'.join([data['title'],data.get('question') or '',' '.join(data.get('synonyms',[]))])+'\n'
        source=prefix+data['body']
        # Retrieval sees a short human sentence, never the raw condition JSON: the
        # 53-84 character policy body used to be buried inside 650-730 characters
        # of field names, which split a policy mid-JSON and duplicated chunk tails.
        summary=(data.get('policy') or {}).get('summary') or ''
        if summary:source+='\n审核条件：'+summary
        spans=chunk_text(source,id,data['kind'])
        # Token-aware secondary split also warms the real local encoder. Never truncate.
        token_spans=[]
        for span in spans:
            offset=span['char_start']
            for part in self.embedding.chunks(span['text'],deadline):
                token_spans.append({**span,'text':part,'char_start':offset,'char_end':offset+len(part)})
                offset+=len(part)
        spans=token_spans
        parts=[span['text'] for span in spans]
        fingerprint=self.embedding.fingerprint
        vectors=[];cache_hits=0
        for part in parts:
            key=hashlib.sha256((fingerprint+'\n'+part).encode()).hexdigest()
            with self.db.transaction() as c:cached=s.get(c,s.embedding_cache,key)
            if cached:
                vector=cached['payload']['vector'];cache_hits+=1
            else:
                vector=self.embedding.encode([part],deadline)[0].tolist()
                self._valid_vectors([vector])
                with self.db.transaction() as c:
                    # Another publisher may already have cached the same content.
                    c.execute(s.embedding_cache.insert().prefix_with('OR IGNORE').values(id=key,payload={'fingerprint':fingerprint,'vector':vector},created_at=s.now()))
            self._valid_vectors([vector]);vectors.append(vector)
        if not parts or ''.join(parts)!=source:raise ModelError('index_source_incomplete')
        chunks=[]
        for i,(span,vector) in enumerate(zip(spans,vectors)):
            body_start=max(0,min(len(data['body']),span['char_start']-len(prefix)))
            body_end=max(0,min(len(data['body']),span['char_end']-len(prefix)))
            chunks.append({**span,'seq':i,'tokens':tokenize(span['text']),'vector':vector,'parent_id':id,
                           'version':version,'chunk_index':i,'source_field':'search_source','vector_state':'ready',
                           'body_char_start':body_start,'body_char_end':body_end,'body_excerpt':data['body'][body_start:body_end]})
        return {'ready':True,'artifact_version':2,'index_mode':'bge_fts5','fingerprint':fingerprint,'revision':self.embedding.manifest['revision'],'dimensions':512,'normalized':True,'source':source,'content_hash':hashlib.sha256(source.encode()).hexdigest(),'source_length':len(source),'policy_parent':id if data['kind']=='policy' else None,'chunks':chunks,'cache_hits':cache_hits,'warnings':[{'chunk':i,'warn':span['warn']} for i,span in enumerate(spans) if span['warn']]}
    def _valid_vectors(self,values):
        import numpy as np
        a=np.asarray(values,dtype='float32')
        if a.ndim!=2 or a.shape[1]!=512 or not np.isfinite(a).all() or not np.allclose(np.linalg.norm(a,axis=1),1,atol=1e-4):raise ModelError('index_vector_invalid')
        return a
    def candidates(self,query,product_id,deadline,kind=None):
        records=[r for r in active_knowledge(self.db,product_id,kind) if r['kind']!='script']
        if not records:return {'records':[],'keyword':[],'semantic':[]}
        query=expand_query(query)
        query_vector=self.embedding.encode([query],deadline,query=True)[0]
        import numpy as np
        chunks=[];publication_ids=[]
        with self.db.transaction() as c:
            for record in records:
                row=c.execute(select(s.publications).where(s.publications.c.knowledge_id==record['id'],s.publications.c.version==record['version'],s.publications.c.state=='published').order_by(s.publications.c.created_at.desc())).mappings().first()
                if not row or row['payload'].get('index_mode')!='bge_fts5':raise ModelError('knowledge_index_not_ready')
                artifact=row['payload']
                if artifact['fingerprint']!=self.embedding.fingerprint:raise ModelError('index_rebuild_required')
                for chunk in artifact['chunks']:
                    chunks.append({**chunk,'key':f'{row["id"]}:{chunk["chunk_index"]}','publication_id':row['id'],'record':record})
                publication_ids.append(row['id'])
        vectors=self._valid_vectors([chunk['vector'] for chunk in chunks])
        scores=vectors@query_vector
        # Keep cosine relevance on every chunk, including keyword hits outside top20.
        scored=[{**chunk,'semantic_score':float(score)} for chunk,score in zip(chunks,scores)]
        semantic=sorted([{**chunk,'score':chunk['semantic_score']} for chunk in scored],key=lambda v:(-v['score'],v['key']))[:20]
        expression=keyword_expression(query)
        keyword=[]
        if expression:
            placeholders=','.join('?' for _ in publication_ids)
            try:
                with self.db.transaction() as c:
                    rows=c.exec_driver_sql(f'SELECT publication_id,chunk_index,bm25(knowledge_fts) AS score FROM knowledge_fts WHERE knowledge_fts MATCH ? AND publication_id IN ({placeholders}) ORDER BY score ASC LIMIT 20',(expression,*publication_ids)).mappings().all()
                by_key={v['key']:v for v in scored}
                keyword=[{**by_key[f'{r["publication_id"]}:{r["chunk_index"]}'],'score':float(r['score'])} for r in rows]
            except DBAPIError:raise ModelError('keyword_index_failed') from None
        deadline.remaining()
        return {'records':records,'keyword':keyword,'semantic':semantic}
