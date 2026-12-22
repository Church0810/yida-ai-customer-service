import {useEffect,useState} from 'react'
import {Alert,Button,Drawer,Empty,Input,Spin,Table} from 'antd'
import {AdminLayout} from '../AdminLayout'
import {api,errorText,type Conversation,type Fact,type Item} from '../api'

type Customer={id:string;nickname_masked:string;phone_masked:string;demo:number;conversation_ids:string[]}
type CustomerRow={id:string;name:string;phone:string;demo:number;conversation_ids:string[]}
type Consultation={id:string;created_at:string;items:Item[]}
type Detail={id:string;conversation?:Conversation;error?:string}
const PREFERENCE:Record<string,string>={fitted:'合身',relaxed:'宽松'}
const CONCLUSION:Record<string,string>={eligible:'符合条件',ineligible:'不符合当前条件',need_info:'待补充信息',human_review:'待人工核实'}
function maskName(value:string){const first=Array.from(value?.trim()??'')[0];return first&&!/[*＊]/.test(first)?first+'**':'—'}
function maskPhone(value:string){const text=value?.trim()??'';if(/^1\d{10}$/.test(text))return text.slice(0,3)+'****'+text.slice(-4);if(/^\d{3}[*＊]+\d{4}$/.test(text))return text.slice(0,3)+'****'+text.slice(-4);return /^[*＊]+\d{4}$/.test(text)?'****'+text.slice(-4):'—'}
function dateText(value?:string){if(!value)return '—';const date=new Date(value);return Number.isNaN(date.getTime())?'—':date.toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false})}
function measurement(fact?:Fact){return fact&&!fact.conflict&&typeof fact.value==='number'&&Number.isFinite(fact.value)?fact.value:undefined}
function BodyFacts({item}:{item:Item}){
 const fields:[string,string|number|undefined][]=[['身高（厘米）',measurement(item.facts.height_cm)],['体重（公斤）',measurement(item.facts.weight_kg)],['胸围（厘米）',measurement(item.facts.chest_cm)],['腰围（厘米）',measurement(item.facts.waist_cm)],['臀围（厘米）',measurement(item.facts.hip_cm)],['穿着偏好',item.facts.preference&&!item.facts.preference.conflict?PREFERENCE[String(item.facts.preference.value)]:undefined]]
 const present=fields.filter(([,value])=>value!==undefined)
 return present.length?<dl className="customers-facts">{present.map(([label,value])=><div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>:<p className="customers-missing">—</p>
}
function AfterSales({conversation}:{conversation:Conversation}){
 const results=conversation.messages.flatMap(message=>(message.answer?.items??[]).flatMap(item=>[
  ...(item.exchange?[{key:message.id+item.item_id+'exchange',label:'换货',status:item.exchange.status}]:[]),
  ...(item.return_goods?[{key:message.id+item.item_id+'return',label:'退货',status:item.return_goods.status}]:[])
 ]))
 return <div className="customers-aftersales"><h4>退换记录</h4>{results.length?<ul>{results.map(result=><li key={result.key}><span className="customers-conclusion"><svg width="12" height="12" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" aria-hidden="true"><circle cx="8" cy="8" r="6"/>{result.status==='eligible'?<path d="m5 8 2 2 4-4"/>:result.status==='ineligible'?<path d="m6 6 4 4m-4 0 4-4"/>:<path d="M8 4.5v4m0 2v1"/>}</svg>{result.label} · {CONCLUSION[result.status]??'待人工核实'}</span></li>)}</ul>:<p className="customers-missing">—</p>}</div>
}
export default function Customers(){
 const [rows,setRows]=useState<CustomerRow[]>([]),[consultations,setConsultations]=useState<Consultation[]>([]),[query,setQuery]=useState(''),[loaded,setLoaded]=useState(false),[error,setError]=useState(''),[historyError,setHistoryError]=useState('')
 const [selected,setSelected]=useState<CustomerRow>(),[details,setDetails]=useState<Detail[]>([]),[detailLoading,setDetailLoading]=useState(false)
 useEffect(()=>{let current=true;void api<{customers:Customer[]}>('/admin/customers').then(async result=>{
  if(!current)return
  const customers=result.customers.map(row=>({id:row.id,name:maskName(row.nickname_masked),phone:maskPhone(row.phone_masked),demo:row.demo,conversation_ids:[...new Set(row.conversation_ids)]}))
  setRows(customers);setLoaded(true)
  if(customers.some(row=>row.conversation_ids.length))try{const list=await api<Consultation[]>('/admin/conversations');if(current)setConsultations(list)}catch(e){if(current)setHistoryError(errorText(e))}
 }).catch(e=>{if(current){setError(errorText(e));setLoaded(true)}});return()=>{current=false}},[])
 function history(row:CustomerRow){return consultations.filter(conversation=>row.conversation_ids.includes(conversation.id)).sort((a,b)=>b.created_at.localeCompare(a.created_at))}
 useEffect(()=>{let current=true;setDetails([]);if(!selected)return
  const known=history(selected).map(conversation=>conversation.id),ids=[...known,...selected.conversation_ids.filter(id=>!known.includes(id))].slice(0,5)
  if(!ids.length){setDetailLoading(false);return}
  if(selected.conversation_ids.length>5&&known.length!==selected.conversation_ids.length){setDetailLoading(false);return}
  setDetailLoading(true)
  void Promise.all(ids.map(async id=>{try{return {id,conversation:await api<Conversation>('/admin/conversations/'+encodeURIComponent(id))}}catch(e){return {id,error:errorText(e)}}})).then(result=>{if(current){setDetails(result);setDetailLoading(false)}})
  return()=>{current=false}
 },[selected,consultations])
 const filtered=rows.filter(row=>[row.name,row.phone].some(value=>value.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase())))
 return <AdminLayout title="客户资料"><div className="customers-page">
  <header className="customers-heading"><div className="customers-heading-copy"><h1>客户资料</h1><p>{loaded&&!error?'共 '+rows.length+' 位客户':'—'}</p></div><Input className="customers-search" aria-label="搜索客户" placeholder="搜索脱敏姓名或手机号" allowClear value={query} onChange={event=>setQuery(event.target.value)} prefix={<svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden="true"><circle cx="6.5" cy="6.5" r="4.5"/><path d="m10 10 4 4"/></svg>}/></header>
  {error&&<Alert role="alert" type="error" title={error}/>}{historyError&&<Alert role="alert" type="warning" title={historyError}/>}
  <p className="customers-demo" role="status"><svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden="true"><path d="m8 1.5 5.5 2v4c0 3.5-5.5 7-5.5 7s-5.5-3.5-5.5-7v-4Z"/><path d="m5.5 8 1.5 1.5 3-3"/></svg>全部为演示数据</p>
  <section className="table-card customers-table-card" aria-label="客户资料台账"><Table className="customers-table" tableLayout="fixed" rowKey="id" dataSource={filtered} loading={!loaded} pagination={{pageSize:20,hideOnSinglePage:true,showSizeChanger:false}} locale={{emptyText:<div className="customers-empty"><Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={error?error:query?'暂无匹配客户':'暂无客户资料'}/></div>}} columns={[
   {title:'客户',dataIndex:'name',width:120},{title:'手机号',dataIndex:'phone',width:160,className:'customers-number'},
   {title:'会话数',width:100,render:(_,row:CustomerRow)=>new Set(row.conversation_ids).size},
   {title:'最近咨询',render:(_,row:CustomerRow)=>dateText(history(row)[0]?.created_at)},
   {title:'主要尺码',width:120,render:()=>'—'},
   {title:'操作',width:100,render:(_,row:CustomerRow)=><Button type="text" size="small" aria-label={'查看客户 '+row.name} onClick={()=>setSelected(row)}>查看</Button>}
  ]}/></section>
  <p className="customers-footnote">仅显示脱敏资料；跳转后仍按当前账号会话权限校验。</p>
  <Drawer rootClassName="customers-drawer" title="客户详情" open={!!selected} onClose={()=>setSelected(undefined)} size="min(480px, 40vw)" footer={<Button onClick={()=>setSelected(undefined)}>关闭</Button>}>{selected&&<>
   <p className="customers-demo" role="status">全部为演示数据</p>
   <section className="customers-section" aria-label="基本画像"><h2>基本画像</h2><dl className="customers-facts"><div><dt>客户</dt><dd>{selected.name}</dd></div><div><dt>手机号</dt><dd className="customers-number">{selected.phone}</dd></div><div><dt>会话数</dt><dd>{new Set(selected.conversation_ids).size}</dd></div><div><dt>最近咨询</dt><dd>{dateText(history(selected)[0]?.created_at)}</dd></div><div><dt>主要尺码</dt><dd>—</dd></div></dl></section>
   <section className="customers-section" aria-label="身体与尺码偏好"><h2>身体与尺码偏好</h2>{detailLoading?<Spin size="small"/>:details.length?details.map((detail,index)=><div className="customers-body-session" key={detail.id}><h3>会话 {index+1} · {dateText(consultations.find(row=>row.id===detail.id)?.created_at)}</h3>{detail.error?<Alert role="alert" type="error" title={detail.error}/>:detail.conversation?.items.length?detail.conversation.items.map((item,itemIndex)=><div key={item.item_id}><h4>咨询项 {itemIndex+1} · 穿着者 {detail.conversation!.items.findIndex(candidate=>candidate.subject_id===item.subject_id)+1}</h4><BodyFacts item={item}/></div>):<p className="customers-missing">—</p>}</div>):<p className="customers-missing">—</p>}</section>
   <section className="customers-section" aria-label="历史会话"><h2>历史会话</h2>{selected.conversation_ids.length>5&&<p className="customers-history-note">仅展示最近 5 条</p>}{detailLoading?<Spin size="small"/>:details.length?<ul className="customers-history">{details.map((detail,index)=><li key={detail.id}><a href={'/admin/conversations?conversation_id='+encodeURIComponent(detail.id)}>查看会话 {detail.id.slice(0,8)}</a><span>{dateText(consultations.find(row=>row.id===detail.id)?.created_at)}</span>{detail.error?<Alert role="alert" type="error" title={detail.error}/>:detail.conversation&&<AfterSales conversation={detail.conversation}/>}<span className="customers-session-label">会话 {index+1}</span></li>)}</ul>:<p className="customers-missing">—</p>}</section>
  </>}</Drawer>
 </div></AdminLayout>
}
