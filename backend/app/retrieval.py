"""FAQ shortcut, rank fusion and independent complete applicable-policy catalogue."""
from dataclasses import dataclass,field
import re
import math
from app.adapters import ModelError
from app.contracts import Citation
from app.publication import active_knowledge,citation_of
from app.retrieval_topics import supported,requested_topics
from app.injection import is_injection
from app.capability_boundaries import shipping_question,shipping_policy_question,shipping_faq,boundary_category,priority_boundary_category
from app.intent import NO_REASON_RETURN

def normalized(text):return re.sub(r'[\W_]+','',text.lower())
def rule_intent(query):return bool(re.search('尺码|选码|身高|胸围|腰围|臀围|换货|退货|退款|破损|污渍|破洞|买小|买大',query))

def process_question(query):
    """Procedural guidance is separate from a buyer's eligibility decision."""
    return bool(re.search(r'流程|步骤|(?:怎么|如何)申请|(?:怎么|如何)(?:退货|换货|退换)',query)) and not bool(re.search(r'条件|资格|能不能|可不可以|(?:能|可以).{0,4}(?:退|换)',query))

def citation_purpose(query):
    if process_question(query):return 'process'
    if re.search(r'七天|7天|无理由|退换.{0,4}(?:政策|条件)|(?:能|可以|支持).{0,6}(?:退|换)|(?:退|换).{0,6}(?:条件|政策)',query):return 'conditions'
    return None

def matches_purpose(record,purpose):
    if purpose=='conditions':return record.get('kind')=='policy'
    if purpose=='process':
        text=' '.join([record.get('title',''),record.get('question') or '',*record.get('synonyms',[])])
        return record.get('kind')=='faq' and bool(re.search(r'流程|步骤|(?:怎么|如何)申请|(?:怎么|如何)(?:退货|换货|退换)',text))
    return True

@dataclass
class RetrievalResult:
    mode: str
    answer: str | None = None
    citations: list[Citation] = field(default_factory=list)
    groups: list[dict] = field(default_factory=list)
    policies: list[dict] = field(default_factory=list)
    debug: dict = field(default_factory=dict)

class Retriever:
    def __init__(self,db,index,semantic_floor=.45,semantic_window=.18,attribute_floor=None):
        if not math.isfinite(semantic_floor) or not -1<=semantic_floor<=1:raise ValueError('invalid_semantic_floor')
        if semantic_window is not None and (not math.isfinite(semantic_window) or semantic_window<0):raise ValueError('invalid_semantic_window')
        if attribute_floor is not None and (not math.isfinite(attribute_floor) or not -1<=attribute_floor<=semantic_floor):raise ValueError('invalid_attribute_floor')
        self.db=db;self.index=index;self.semantic_floor=semantic_floor;self.semantic_window=semantic_window;self.attribute_floor=attribute_floor
    def policies(self,product_id,action=None):
        if self._off_shelf(product_id):return []
        records=active_knowledge(self.db,product_id,'policy')
        return [r for r in records if not action or (r.get('policy') and r['policy']['action']==action)]
    def retrieve(self,query,product_id,deadline,intent='knowledge',kind=None):
        deadline.remaining()
        if self._off_shelf(product_id):
            return RetrievalResult(mode='no_match',debug={'product_inactive':True})
        if is_injection(query):
            return RetrievalResult(mode='no_match',debug={'injection_blocked':True})
        if priority_boundary_category(query):
            return RetrievalResult(mode='no_match',debug={'capability_boundary':True})
        # A delivery-time query cannot be answered by return/exchange clauses.
        # Explicit after-sales evaluation keeps its independent policy catalogue.
        explicit_after_sales=bool(NO_REASON_RETURN.search(query) or re.search(r'退(?![色缩步后让烧])|换(?![季班])|破损|污渍|破洞|下水|吊牌|洗标',query))
        if shipping_question(query) and not (shipping_policy_question(query) and shipping_faq(self.db,product_id)) and not (intent=='after_sales' and explicit_after_sales):
            return RetrievalResult(mode='no_match',debug={'capability_boundary':True})
        if boundary_category(query) in ('inventory','invoice','freight','price','authenticity','compensation','refund_channel','payment','color') and not (intent=='after_sales' and explicit_after_sales):
            return RetrievalResult(mode='no_match',debug={'capability_boundary':True})
        # Queries about unsupported transactions are not answered by adjacent
        # policy words such as “退款” or generic product dimensions.
        if re.search(r'(?:退款|赔偿).{0,8}(?:到账|多少|金额|时间)|库存|快递单号|物流轨迹|(?:正品|真伪).{0,6}(?:鉴定|判断)|鉴定.{0,6}(?:正品|真伪)|运费.{0,8}(?:谁|承担)',query):
            return RetrievalResult(mode='no_match',debug={'capability_boundary':True})
        search_query=re.sub(r'(?i)t[恤桖]|t-shirt','短袖',query).replace('机冼','机洗')
        purpose=citation_purpose(query) if intent=='knowledge' and kind is None else None
        policies=self.policies(product_id) if intent=='after_sales' else []
        if intent=='knowledge' and not rule_intent(query) and kind in (None,'faq'):
            for record in active_knowledge(self.db,product_id,'faq'):
                if matches_purpose(record,purpose) and supported(query,record) and normalized(query) and normalized(query) in {normalized(q) for q in [record.get('question') or '',*record.get('synonyms',[])]}:
                    return RetrievalResult(mode='faq',answer=record['body'],citations=[citation_of(record)],debug={'match':'reviewed_exact_or_synonym'})
        candidates=self.index.candidates(search_query,product_id,deadline,kind=kind)
        keyword=candidates['keyword'][:20];semantic=candidates['semantic'][:20]
        # BM25's negative rank score is not a relevance score. Require a finite
        # cosine for both channels; a common query token alone cannot bypass it.
        relevance={c['key']:c['score'] for c in semantic}
        relevance.update({c['key']:c['semantic_score'] for c in keyword if 'semantic_score' in c})
        relevance={key:value for key,value in relevance.items() if isinstance(value,(int,float)) and math.isfinite(value)}
        cutoff=self.semantic_floor
        if self.semantic_window is not None and relevance:cutoff=max(cutoff,max(relevance.values())-self.semantic_window)
        accepted={key for key,value in relevance.items() if value>=cutoff}
        topics=requested_topics(search_query)
        if self.attribute_floor is not None and topics:
            for candidate in keyword+semantic:
                # Attribute gate must positively establish all requested topics;
                # cosine remains a measured real-model score.
                if supported(search_query,candidate['record']) and relevance.get(candidate['key'],-1)>=self.attribute_floor and not re.search(r'退|换|政策|尺码|选码|胸围|腰围|身高|体重',search_query):
                    accepted.add(candidate['key'])
        scores={};by_key={}
        for ranked in (keyword,semantic):
            for rank,candidate in enumerate(ranked,1):
                key=candidate['key'];by_key[key]=candidate
                scores[key]=scores.get(key,0)+1/(60+rank)
        # Collapse sibling chunks to one knowledge/version group before the context cap.
        groups={}
        for key in sorted(accepted,key=lambda k:(-scores[k],k)):
            candidate=by_key[key];record=candidate['record'];group_key=(record['id'],record['version'])
            if not matches_purpose(record,purpose):continue
            if not supported(search_query,record):continue
            if group_key not in groups:
                groups[group_key]={'knowledge_id':record['id'],'version':record['version'],'record':record,'score':scores[key],'chunks':[]}
            groups[group_key]['chunks'].append({'text':candidate['text'],'chunk_index':candidate['chunk_index']})
            if record.get('kind')=='policy':groups[group_key]['related_context']=record['body']
        selected=[group for group in groups.values() if group['record'].get('kind')!='script'][:8]
        return RetrievalResult(mode='rag' if selected else 'no_match',groups=selected,citations=[citation_of(g['record']) for g in selected[:2]],policies=policies,debug={'keyword_candidates':len(keyword),'semantic_candidates':len(semantic),'rrf_constant':60,'initial_context_groups':len(selected),'citation_limit':2,'citation_purpose':purpose,'complete_policy_count':len(policies),'semantic_floor':self.semantic_floor,'semantic_window':self.semantic_window,'relevance_cutoff':cutoff,'relevance_rejected':len(set(c['key'] for c in keyword+semantic)-accepted)})

    def _off_shelf(self,product_id):
        from app import storage as s
        with self.db.transaction() as connection:
            product=s.get(connection,s.products,product_id)
        return bool(product and not product['payload'].get('active',False))
