import {useEffect,useState} from 'react'
import {Alert,Button,Collapse,Empty,Input,Select,Table} from 'antd'
import {AdminLayout} from '../AdminLayout'
import {api,errorText} from '../api'

type Node={kind:string;timestamp:string;data:unknown}
type Unresolved={conversation_id:string;request_id:string;question:string;waiting_seconds:number}
const labels:Record<string,string>={intent:'意图',retrieval:'知识检索',model:'模型摘要',business_query:'业务查询',decision:'规则判定',final:'最终结果'}
const intents:Record<string,string>={product:'商品咨询',order_status:'订单查询',logistics:'物流查询',after_sales:'售后咨询',refund_status:'退款查询',faq:'通用问答'}
const outcomes:Record<string,string>={answered:'已应答',need_info:'待补充信息',human_review:'待人工核实',failed:'处理失败'}
type Stage={name:string;value:string;state:string;tone:'ok'|'warn'|'draft';detail:string;note:string}
function object(value:unknown):Record<string,unknown>{return value!==null&&typeof value==='object'&&!Array.isArray(value)?value as Record<string,unknown>:{}}
function stages(nodes:Node[]):Stage[]{
 const find=(kind:string)=>nodes.filter(n=>n.kind===kind)
 const intent=find('intent')[0],retrieval=find('retrieval'),models=find('model'),decisions=find('decision'),final=find('final').at(-1)
 const itemIds=new Set(nodes.map(n=>object(n.data).item_id).filter(id=>typeof id==='string'&&id&&id!=='general'))
 const general=nodes.some(n=>object(n.data).item_id==='general')
 const intentName=typeof intent?.data==='string'?intent.data:object(intent?.data).intent
 const noMatch=retrieval.some(n=>object(object(n.data).result).mode==='no_match')
 const modelError=models.some(n=>{const d=object(n.data);return !!d.error_code||typeof d.http_status==='number'&&d.http_status>=400})
 const statuses=object(final?.data).statuses
 const results=Array.isArray(statuses)?[...new Set(statuses.filter((s):s is string=>typeof s==='string').map(s=>outcomes[s]??s))]:[]
 const empty=(name:string,detail:string):Stage=>({name,value:'—',state:nodes.length?'未记录':'未开始',tone:'draft',detail,note:'仅展示当前请求的节点记录'})
 return [
  intent?{name:'买家消息',value:'已接收',state:'正常',tone:'ok',detail:typeof intentName==='string'?'意图：'+(intents[intentName]??intentName):'意图未记录',note:'请求接收时间见下方时间轴'}:empty('买家消息','暂无买家消息节点'),
  itemIds.size?{name:'语境与商品',value:itemIds.size+' 个咨询项',state:'正常',tone:'ok',detail:'已记录咨询项关联',note:'商品与穿着者信息可在会话中查看'}:general?{name:'语境与商品',value:'通用咨询',state:'正常',tone:'ok',detail:'该请求未关联具体商品',note:'不代入商品与穿着者信息'}:empty('语境与商品','暂无咨询项关联记录'),
  retrieval.length?{name:'本地检索',value:noMatch?'待补资料':'已记录',state:noMatch?'待补':'就绪',tone:noMatch?'warn':'ok',detail:'已记录 '+retrieval.length+' 个检索节点',note:noMatch?'存在未匹配资料的咨询项':'检索结果可在时间轴展开查看'}:empty('本地检索','暂无本地检索节点'),
  models.length?{name:'模型判定',value:'模型调用',state:modelError?'降级':'就绪',tone:modelError?'warn':'ok',detail:'已记录 '+models.length+' 个模型调用节点',note:modelError?'调用存在异常，请查看节点摘要':'仅显示摘要与校验信息'}:decisions.length?{name:'模型判定',value:'规则判定',state:'正常',tone:'ok',detail:'已记录 '+decisions.length+' 个规则节点',note:'该请求未记录模型调用'}:empty('模型判定','暂无模型或规则判定节点'),
  final&&results.length?{name:'结果输出',value:results.length===1?results[0]:'已记录',state:results.some(s=>s!=='已应答')?'待核实':'正常',tone:results.some(s=>s!=='已应答')?'warn':'ok',detail:results.join(' / '),note:'最终结果以该请求快照为准'}:empty('结果输出',final?'结果状态未记录':'暂无最终结果节点'),
 ]
}
function StatusIcon({tone}:{tone:Stage['tone']}){
 return <svg className="stage-icon" width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><circle cx="8" cy="8" r="6"/>{tone==='ok'?<path d="m5 8 2 2 4-4"/>:tone==='warn'?<path d="M8 4.5v4M8 11v.5"/>:<path d="M8 4.5V8l2 1.5"/>}</svg>
}
export default function Trace(){
 const [rows,setRows]=useState<Unresolved[]>([]),[nodes,setNodes]=useState<Node[]>([]),[requestId,setRequestId]=useState(new URLSearchParams(location.search).get('request_id')??''),[knowledge,setKnowledge]=useState<{id:string;title:string;status:string}[]>([]),[chosen,setChosen]=useState<Record<string,string>>({}),[error,setError]=useState(''),[busy,setBusy]=useState(false)
 const [inspectedId,setInspectedId]=useState('')
 async function load(){setRows(await api('/admin/unresolved'));setKnowledge(await api('/admin/knowledge'))}
 async function inspect(id:string){setRequestId(id);try{setNodes(await api('/admin/trace/'+encodeURIComponent(id)));setInspectedId(id);setError('')}catch(e){setNodes([]);setInspectedId('');setError(errorText(e))}}
 async function act(row:Unresolved,action:string){setBusy(true);try{await api(`/admin/unresolved/${row.conversation_id}/${action}`,action==='resolved'?{knowledge_id:chosen[row.conversation_id]}:{});await load();setError('')}catch(e){setError(errorText(e))}finally{setBusy(false)}}
 useEffect(()=>{void load().catch(e=>setError(errorText(e)));if(requestId)void inspect(requestId);const timer=setInterval(()=>void load().catch(e=>setError(errorText(e))),15000);return()=>clearInterval(timer)},[])
 return <AdminLayout title="链路与未解决"><div className="trace-page">{error&&<Alert role="alert" type="error" title={error}/>}
  <p className="trace-intro">看一次作答经过哪些环节，以及卡在哪一步</p>
  <section className="chain-card" aria-labelledby="trace-chain-title"><header className="chain-header"><h2 id="trace-chain-title">作答链路 · 当前请求</h2><p className="chain-caption">{inspectedId?'请求 '+inspectedId:'选择未解决问题或输入请求编号'}</p></header><div className="chain-stages">{stages(nodes).map((stage,i)=><article className="chain-stage" key={stage.name}><h3 className="stage-name">{String(i+1).padStart(2,'0')} · {stage.name}</h3><p className="stage-value">{stage.value}</p><p className={'stage-status stage-'+stage.tone}><StatusIcon tone={stage.tone}/><span>{stage.state}</span></p><p className="stage-detail">{stage.detail}<br/>{stage.note}</p></article>)}</div></section>
  <section className="trace-list-card" aria-labelledby="trace-unresolved-title"><header className="trace-section-header"><h2 id="trace-unresolved-title">未解决问题（等待最久优先）</h2><span>共 {rows.length} 条</span></header><Table className="trace-table" pagination={{hideOnSinglePage:true}} tableLayout="fixed" rowKey="conversation_id" dataSource={rows} locale={{emptyText:'暂无未解决问题'}} columns={[{title:'问题',dataIndex:'question'},{title:'等待时长',width:104,align:'right',className:'trace-waiting',render:(_,r:Unresolved)=>`${r.waiting_seconds} 秒`},{title:'操作',width:572,render:(_,r:Unresolved)=><div className="trace-actions"><Button size="small" onClick={()=>void inspect(r.request_id)}>查看链路</Button><a href={'/admin/conversations?conversation_id='+r.conversation_id}>查看会话</a><Button size="small" disabled={busy} onClick={()=>void act(r,'to-human')}>转人工</Button><Select size="small" aria-label={'解决知识 '+r.conversation_id} placeholder="选择解决依据知识" value={chosen[r.conversation_id]} onChange={v=>setChosen({...chosen,[r.conversation_id]:v})} options={knowledge.filter(k=>k.status==='published').map(k=>({value:k.id,label:k.title}))}/><Button size="small" disabled={busy||!chosen[r.conversation_id]} onClick={()=>void act(r,'resolved')}>已解决</Button></div>}]} /></section>
  <section className="trace-timeline-card" aria-labelledby="trace-timeline-title"><header className="trace-section-header"><h2 id="trace-timeline-title">请求时间轴</h2></header><div className="trace-query"><Input aria-label="请求编号" value={requestId} onChange={e=>setRequestId(e.target.value)}/><Button disabled={!requestId} onClick={()=>void inspect(requestId)}>查询链路</Button></div><p className="trace-note">按节点记录时间排序。模型仅保留前500字符摘要与SHA256；阶段快照记录采集时间。</p>{!nodes.length?<Empty description="输入请求编号或选择未解决问题"/>:<ol className="trace-timeline">{nodes.map((n,i)=><li className="trace-node" key={i}><Collapse items={[{key:String(i),label:<span className="trace-node-label"><span>{labels[n.kind]??n.kind} ·</span><time dateTime={n.timestamp}>{new Date(n.timestamp).toLocaleString('zh-CN')}</time></span>,children:<pre className="trace-node-data">{JSON.stringify(n.data,null,2)}</pre>}]}/></li>)}</ol>}</section>
 </div></AdminLayout>
}

