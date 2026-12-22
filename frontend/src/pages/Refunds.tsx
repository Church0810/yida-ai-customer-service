import {useEffect,useState} from 'react'
import {Alert,Button,Drawer,Empty,Input,Popconfirm,Select,Table} from 'antd'
import {AdminLayout} from '../AdminLayout'
import {api,errorText} from '../api'

type Refund={id:string;state:string;reason:string;demo:number;requested_at?:string;rejection_reason?:string;confirmation_card:{order_no:string;product:{product_id?:string;product_name:string;sku:string;size?:string;qty?:number}}}
type Policy={id:string;kind:string;title:string;status:string;draft_version:number;online_version:number;product_id:string|null}
const STATUS:Record<string,string>={draft:'待处理',submitted:'待处理',confirmed:'已受理',rejected:'已驳回',closed:'已取消'}
function RefundStatus({value}:{value:string}){
 const tone=value==='confirmed'?'ok':value==='rejected'?'draft':value==='closed'?'off':'warn'
 return <span className={'refunds-status refunds-status-'+tone}><svg width="12" height="12" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><circle cx="8" cy="8" r="6"/>{value==='confirmed'?<path d="m5 8 2 2 4-4"/>:value==='rejected'?<path d="m6 6 4 4m0-4-4 4"/>:value==='closed'?<path d="m4 12 8-8"/>:<path d="M8 4.5V8l2 1.5"/>}</svg>{STATUS[value]??value}</span>
}
function dateText(value?:string){if(!value)return '—';const date=new Date(value);return Number.isNaN(date.getTime())?value:date.toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false})}
function productText(row:Refund){const p=row.confirmation_card.product;return [p.sku,p.product_name,p.size,p.qty!==undefined?'×'+p.qty:''].filter(Boolean).join(' ')}
export default function Refunds(){
 const [rows,setRows]=useState<Refund[]>([]),[selectedId,setSelectedId]=useState<string>(),[reason,setReason]=useState(''),[reasonError,setReasonError]=useState(''),[error,setError]=useState(''),[busy,setBusy]=useState(false),[loaded,setLoaded]=useState(false)
 const [policies,setPolicies]=useState<Policy[]>([]),[policyError,setPolicyError]=useState(''),[policiesLoaded,setPoliciesLoaded]=useState(false),[query,setQuery]=useState(''),[status,setStatus]=useState<string>(),[page,setPage]=useState(1)
 async function load(){setRows((await api<{refunds:Refund[]}>('/admin/refunds')).refunds)}
 useEffect(()=>{void load().catch(e=>setError(errorText(e))).finally(()=>setLoaded(true));void api<Policy[]>('/admin/knowledge?kind=policy&status=published').then(setPolicies).catch(e=>setPolicyError(errorText(e))).finally(()=>setPoliciesLoaded(true))},[])
 useEffect(()=>{if(reasonError)document.getElementById('refunds-reason-error')?.scrollIntoView({block:'nearest'})},[reasonError])
 const selected=rows.find(row=>row.id===selectedId)
 const filtered=rows.filter(row=>(!status||(status==='pending'?['draft','submitted'].includes(row.state):row.state===status))&&(!query.trim()||[row.id,row.confirmation_card.order_no].some(value=>value.toLowerCase().includes(query.trim().toLowerCase()))))
 const references=policies.filter(policy=>policy.kind==='policy'&&policy.status==='published'&&policy.online_version===policy.draft_version&&(!policy.product_id||policy.product_id===selected?.confirmation_card.product.product_id))
 async function act(row:Refund,action:'submit'|'confirm'|'reject'){
  if(action==='reject'&&!reason.trim()){setReasonError('请填写驳回原因。');return}
  setBusy(true)
  try{await api(action==='submit'?`/refunds/${row.id}/confirm`:`/admin/refunds/${row.id}/${action}`,action==='reject'?{reason:reason.trim()}:{});await load();setReason('');setReasonError('');setError('')}catch(e){setError(errorText(e))}finally{setBusy(false)}
 }
 function open(row:Refund){setSelectedId(row.id);setReason('');setReasonError('')}
 return <AdminLayout title="退款申请"><div className="refunds-page">{error&&<Alert role="alert" type="error" title={error}/>}
  <header className="refunds-heading"><p className="refunds-summary">{loaded&&!error?'共 '+rows.length+' 条退款申请':'退款申请 · '+(error?'读取失败':'正在读取')}</p><p className="refunds-demo" role="status"><svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden="true"><path d="m8 1.5 5.5 2v4c0 3.5-5.5 7-5.5 7s-5.5-3.5-5.5-7v-4Z"/><path d="m5.5 8 1.5 1.5 3-3"/></svg>全部为演示数据</p></header>
  <section className="table-card refunds-table-card" aria-label="退款申请列表"><div className="refunds-filters" role="search" aria-label="退款申请筛选"><Input aria-label="申请号或订单号" placeholder="申请号 / 订单号" allowClear value={query} onChange={e=>{setQuery(e.target.value);setPage(1)}}/><Select aria-label="申请状态筛选" allowClear placeholder="全部状态" value={status} onChange={value=>{setStatus(value);setPage(1)}} options={[{value:'pending',label:'待处理'},{value:'confirmed',label:'已受理'},{value:'rejected',label:'已驳回'},{value:'closed',label:'已取消'}]}/><span>{loaded&&!error?'筛选结果 '+filtered.length+' 条':'—'}</span></div>
   <Table className="refunds-table" tableLayout="fixed" rowKey="id" dataSource={filtered} loading={!loaded} pagination={{current:page,pageSize:20,total:filtered.length,onChange:setPage,hideOnSinglePage:true,showSizeChanger:false}} locale={{emptyText:<div className="refunds-empty"><Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={error?'退款申请暂不可用':'暂无退款申请'}/><p>{error?'请稍后重试。':query||status?'当前筛选条件下没有申请，可调整筛选条件。':'申请提交后会显示在这里。'}</p></div>}} columns={[{title:'申请号',dataIndex:'id',width:180,className:'refunds-number'},{title:'关联订单号',width:180,className:'refunds-number',render:(_,row:Refund)=>row.confirmation_card.order_no},{title:'商品',width:200,render:(_,row:Refund)=>productText(row)},{title:'原因',dataIndex:'reason',width:160},{title:'状态',width:120,render:(_,row:Refund)=><RefundStatus value={row.state}/>},{title:'申请时间',dataIndex:'requested_at',width:160,render:dateText},{title:'操作',width:120,render:(_,row:Refund)=><Button type="text" size="small" aria-label={'查看退款申请 '+row.id} onClick={()=>open(row)}>查看</Button>}]}/>
  </section><p className="refunds-footnote">退款仅提交申请，由人工确认；不执行支付退款，不更改订单状态。</p>
  <Drawer rootClassName="refunds-drawer" title="退款申请详情" open={!!selected} onClose={()=>{if(!busy)setSelectedId(undefined)}} size="min(520px, 42vw)" footer={selected&&<>{selected.state==='draft'&&<Button loading={busy} onClick={()=>void act(selected,'submit')}>提交申请</Button>}<Popconfirm okText="确认" cancelText="取消" title="确认此演示申请？仍需人工处理，不执行退款。" onConfirm={()=>act(selected,'confirm')} disabled={busy||selected.state!=='submitted'}><Button aria-label="确认" type="primary" disabled={busy||selected.state!=='submitted'}>确认</Button></Popconfirm><Button aria-label="驳回" disabled={busy||selected.state!=='submitted'} loading={busy} onClick={()=>void act(selected,'reject')}>驳回</Button></>}>
   {selected&&<><p className="refunds-drawer-notice">全部为演示数据 · 仅记录申请及人工处理状态</p>{error&&<Alert role="alert" type="error" title={error}/>}
    <dl className="refunds-details"><dt>申请号</dt><dd className="refunds-number">{selected.id}</dd><dt>关联订单号</dt><dd className="refunds-number">{selected.confirmation_card.order_no}</dd><dt>商品</dt><dd>{productText(selected)}</dd><dt>申请原因</dt><dd>{selected.reason||'—'}</dd><dt>状态</dt><dd><RefundStatus value={selected.state}/>{selected.state==='draft'&&<span className="refunds-draft-note">（草稿，待提交）</span>}</dd><dt>申请时间</dt><dd>{dateText(selected.requested_at)}</dd>{selected.rejection_reason&&<><dt>驳回原因</dt><dd>{selected.rejection_reason}</dd></>}</dl>
    <section className="refunds-policy" aria-label="政策依据"><h2>政策依据</h2><p>尚未记录本申请关联的政策依据，以下仅为已发布政策参考，不代表资格判定。</p>{policyError?<Alert role="alert" type="error" title={'政策参考读取失败：'+policyError}/>:!policiesLoaded?<p role="status">正在读取政策参考…</p>:references.length?<ul className="refunds-policy-list">{references.map(policy=><li key={policy.id}>{policy.title}</li>)}</ul>:<p>暂无可核对的已发布政策参考。</p>}</section>
    <div className="refunds-rejection"><label htmlFor="refunds-reason">驳回原因（必填）</label><Input.TextArea id="refunds-reason" aria-label="驳回原因" aria-required="true" aria-invalid={!!reasonError} aria-describedby={reasonError?'refunds-reason-error':undefined} status={reasonError?'error':undefined} value={reason} disabled={busy||selected.state!=='submitted'} onChange={e=>{setReason(e.target.value);if(reasonError&&e.target.value.trim())setReasonError('')}} maxLength={500} rows={3}/>{reasonError&&<p className="refunds-reason-error" id="refunds-reason-error" role="alert">{reasonError}</p>}</div>
   </>}
  </Drawer>
 </div></AdminLayout>
}
