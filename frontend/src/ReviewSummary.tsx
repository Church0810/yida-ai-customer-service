import {Select} from 'antd'
import type {Conversation, Decision, Fact, Item, Product, Message, Result} from './api'
import {consultationItemLabel} from './display'

const FIELDS:Record<string,string>={height_cm:'身高（厘米）',weight_kg:'体重（公斤）',chest_cm:'胸围（厘米）',waist_cm:'腰围（厘米）',hip_cm:'臀围（厘米）',preference:'穿着偏好',reason:'售后原因',days_since_delivery:'签收天数',tag_intact:'吊牌状态',worn:'穿着状态',wash_label_removed:'洗标状态',washed:'洗涤状态',original_condition:'商品原状',purchase_policy_known:'购买时适用政策',damage:'破损',stain:'污渍',seam_open:'开线',category:'商品品类',is_inner_wear:'内搭类别',tried_on:'试穿状态',packaging_intact:'包装状态',has_clear_photo:'清晰照片'}
const BOOL:Record<string,[string,string]>={tag_intact:['吊牌不完整','吊牌完整'],wash_label_removed:['洗标未拆','洗标已拆'],washed:['未下水','已下水洗涤'],worn:['未穿过','已穿过'],original_condition:['未保持原样','保持原样'],tried_on:['未试穿','已试穿'],packaging_intact:['包装不完整','包装完整'],purchase_policy_known:['未核实购买时政策','购买时政策已核实']}
const VALUES:Record<string,string>={size_mismatch:'尺码不合',damage:'破损',stain:'污渍',seam_open:'开线',no_reason:'无理由',slim:'修身',regular:'合身',loose:'宽松',any:'无特别偏好'}
const QUESTIONS:Record<string,string>={worn:'是否穿过',days_since_delivery:'签收至今多少天',tag_intact:'吊牌是否完整',wash_label_removed:'洗标是否拆除',washed:'是否下水洗涤',original_condition:'是否保持原样、不影响二次销售',purchase_policy_known:'购买时适用的政策版本',damage:'补充可辨识破损的近照',stain:'补充可辨识污渍的近照',seam_open:'补充可辨识开线的近照',has_clear_photo:'补充清晰照片',tried_on:'是否试穿',packaging_intact:'包装是否完整',reason:'具体售后原因'}
export const DECISION_LABELS:Record<string,string>={answered:'已答复',eligible:'符合条件',ineligible:'不符合当前条件',need_info:'待补充信息',human_review:'待人工核实',failed:'服务异常'}
export const CHECK_LABELS:Record<string,string>={met:'满足',not_met:'不满足',unknown:'待确认',conflict:'信息冲突'}
export const factLabel=(key:string)=>FIELDS[key]??'其他记录'
const sourceLabel:Record<string,string>={user:'买家自述',image:'图片观察',admin:'坐席录入'}
const visibleFields=new Set(['damage','stain','seam_open','has_clear_photo'])
export function factValue(key:string,f:Fact){
 if(f.conflict)return '信息冲突'
 if(f.value==null)return '待确认'
 if(typeof f.value==='boolean')return BOOL[key]?.[Number(f.value)]??(f.value?'是':'否')
 if(key==='days_since_delivery')return `签收 ${f.value} 天`
 return VALUES[String(f.value)]??String(f.value)
}
export function ReviewFact({field,fact,detail,item}:{field:string;fact:Fact;detail:Conversation;item:Item}){
 const message=fact.source==='user'?detail.messages.find(m=>m.role==='user'&&(m.id===fact.source_id||m.request_id===fact.source_id)&&(!m.items||m.items.some(i=>i.item_id===item.item_id))):undefined
 const attachment=fact.source==='image'?detail.attachments.find(a=>a.id===fact.source_id&&a.bindings.some(b=>b.item_id===item.item_id)):undefined
 return <details className="review-fact"><summary>{factLabel(field)}：{factValue(field,fact)} <small>· {sourceLabel[fact.source]}</small></summary>
  {message?.text?<blockquote>{message.text}</blockquote>:attachment?<a href={'/api/attachments/'+attachment.id} target="_blank" rel="noreferrer">查看本项原始材料</a>:<p className="muted">无法定位本项原始记录</p>}
  {fact.source==='image'&&<small>仅为可见观察，不替代穿着、洗涤或购买政策核实。</small>}
 </details>
}

type Snapshot={result:Result;message:Message;version:number}
export function reviewSnapshots(detail:Conversation|undefined,item:Item|undefined):Snapshot[]{
 if(!detail||!item)return []
 return detail.messages.flatMap(message=>{
  const result=message.answer?.items.find(i=>i.item_id===item.item_id)
  return result&&message.answer?[{result,message,version:message.answer.context_version}]:[]
 })
}
const ACTIONS=[['退货','return_goods'],['换货','exchange']] as const
export function reviewDecisions(snapshots:Snapshot[]){
 return ACTIONS.flatMap(([label,key])=>{
  const snapshot=snapshots.filter(s=>s.result[key]).at(-1)
  const decision=snapshot?.result[key]
  return snapshot&&decision?[{label,snapshot,decision}]:[]
 })
}
function relatedMessage(message:Message,detail:Conversation,item:Item|undefined){
 if(message.role!=='user')return false
 return item?(message.items?.length===1&&message.items[0].item_id===item.item_id)||Object.values(item.facts).some(f=>f.source==='user'&&(f.source_id===message.id||f.source_id===message.request_id))||detail.attachments.some(a=>message.attachment_ids?.includes(a.id)&&a.bindings.some(b=>b.item_id===item.item_id))||(!message.items&&detail.items.length===1):!message.items?.length
}
function supplementsAfter(detail:Conversation,item:Item|undefined,message:Message|undefined){
 const index=message?detail.messages.indexOf(message):-1
 return detail.messages.slice(index+1).filter(m=>relatedMessage(m,detail,item))
}
export function isHistorical(detail:Conversation,item:Item|undefined,snapshot:Snapshot){
 return Object.values(item?.facts??{}).some(f=>f.context_version>snapshot.version)||supplementsAfter(detail,item,snapshot.message).length>0
}
function nextStep(item:Item,decisions:{decision:Decision;snapshot:Snapshot}[]){
 const prompts=new Map<string,string>()
 const fields=decisions.flatMap(({decision})=>decision.checks.filter(c=>c.result==='conflict'||(c.result==='unknown'&&['need_info','human_review'].includes(decision.status))))
 for(const [field,fact] of Object.entries(item.facts))if(fact.conflict&&QUESTIONS[field])prompts.set(field,'核实冲突：'+factLabel(field))
 for(const check of fields){
  const field=check.field,fact=item.facts[field]
  if(!QUESTIONS[field]||prompts.has(field))continue
  if(fact?.value!=null&&(field!=='purchase_policy_known'||fact.value===true)&&(!visibleFields.has(field)||fact.source==='image')&&(fact.source!=='image'||visibleFields.has(field)))continue
  prompts.set(field,check.result==='conflict'?'核实冲突：'+factLabel(field):QUESTIONS[field])
 }
 return [...prompts.values()]
}
export function ReviewSummary({detail,item,products,snapshots,onSelect}:{detail:Conversation;item:Item|undefined;products:Product[];snapshots:Snapshot[];onSelect:(id:string)=>void}){
 const decisions=reviewDecisions(snapshots),last=snapshots.at(-1)
 const latest=last?supplementsAfter(detail,item,last.message).at(-1):undefined
 const steps=item?nextStep(item,decisions):[]
 const reason=item?detail.review[item.item_id]:detail.review.general??Object.values(detail.review)[0]
 const multiple=detail.items.length>1
 if(!multiple&&!reason&&!steps.length&&!decisions.length&&!latest)return null
 return <section className="review-summary review-brief" aria-label="接待摘要">
  <div className="review-brief-top"><h2>接待摘要</h2>{multiple&&<Select size="small" aria-label="摘要咨询项" value={item?.item_id} options={detail.items.map(i=>({value:i.item_id,label:consultationItemLabel(i,detail.items,products)}))} onChange={onSelect}/>}</div>
  {reason&&<p><strong>复核原因：</strong>{reason}</p>}
  {!!steps.length&&<p className="review-next"><strong>待核实：</strong>{steps.join('；')}</p>}
  {!!decisions.length&&<div className="review-summary-results">{decisions.map(({label,snapshot,decision})=><span key={label}><strong>{label}：</strong>{DECISION_LABELS[decision.status]??'待核实'}{isHistorical(detail,item,snapshot)&&<small>（历史判定，新增材料待核实）</small>}</span>)}</div>}
  {latest&&<p className="review-latest"><strong>最新补充：</strong>{latest.text||'买家补充材料'}</p>}
 </section>
}
