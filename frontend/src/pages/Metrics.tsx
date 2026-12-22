import {useEffect,useState} from 'react'
import {Alert,Button,Card,Empty,Input,Select,Switch,Table,Tag,Tooltip} from 'antd'
import {AdminLayout} from '../AdminLayout'
import {api,errorText} from '../api'

type Value={value?:number|null;numerator?:number;denominator?:number;samples?:number;pending_observation?:number;sample_insufficient?:boolean;[key:string]:unknown}
type Report={cards:Record<string,Value>;comparison:{cards:Record<string,{previous:Value;delta_pp:number|null}>};empty_reason?:string;trend_min_samples:number;knowledge_hit_rate:Value;metric_version:string;period_start:string;period_end:string;effective_sessions:number;waiting_human:number;demo:boolean;metrics:Record<string,Value>;definitions:{id:string;name:string;formula:string;exclusions:string}[];trend:{date:string;effective_sessions:number;sample_insufficient:boolean;metrics:Record<string,Value>}[];zero_results:{query:string;count:number}[];limitation:string}
const MIN_SAMPLE=5
const CORE=[['M-01','会话响应率'],['M-08','AI 独立解决率'],['M-09','转人工率'],['after_sales_share','退换咨询占比']] as const
const OUTCOMES:Record<string,string>={eligible:'符合条件',ineligible:'不符合当前条件',need_info:'待补充信息',human_review:'待人工核实'}
function Icon({kind='info'}:{kind?:'info'|'shield'|'up'|'down'|'flat'}){
 return <svg className="metric-icon" width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{kind==='shield'?<><path d="m8 1.5 5.5 2v4c0 3.5-5.5 7-5.5 7s-5.5-3.5-5.5-7v-4Z"/><path d="m5.5 8 1.5 1.5 3-3"/></>:kind==='up'?<path d="M8 13V3m-4 4 4-4 4 4"/>:kind==='down'?<path d="M8 3v10m-4-4 4 4 4-4"/>:kind==='flat'?<path d="M3 8h10m-3-3 3 3-3 3"/>:<><circle cx="8" cy="8" r="6"/><path d="M8 7v4m0-6v.5"/></>}</svg>
}
function value(v:Value,id:string):string{
 if(id==='M-04')return Object.entries(v).filter(([k])=>k==='ai'||k==='human').map(([k,x])=>{const q=x as {p50:number|null;p95:number|null;samples:number};return (k==='ai'?'AI':'人工')+' P50 '+(q.p50??'—')+' / P95 '+(q.p95??'—')+' 秒（'+q.samples+'）'}).join('；')
 if(id==='M-13'||id==='M-14')return Object.entries(v).map(([k,x])=>({exchange:'换货',return_goods:'退货',damage:'破损',stain:'污渍'} as Record<string,string>)[k]+'：'+value(x as Value,'ratio')).join('；')
 if(id==='M-18')return v.samples?Object.entries(v.counts as Record<string,number>).map(([k,n])=>(OUTCOMES[k]??k)+' '+n).join('；'):'—'
 if(id==='M-19')return v.samples?(v.rows as {field:string;count:number}[]).map(r=>r.field+' '+r.count).join('；'):'—'
 if(v.value==null)return v.pending_observation?'待满7天观察':'—'
 if('denominator' in v&&(v.denominator??0)<MIN_SAMPLE)return '—'
 if('denominator' in v)return (v.value*100).toFixed(1)+'%（'+v.numerator+'/'+v.denominator+'）'
 return v.value.toFixed(Number.isInteger(v.value)?0:1)+(['M-05','M-07'].includes(id)?' 秒':'')+(v.samples!==undefined?'（'+v.samples+'条）':'')
}
function clock(iso:string){return new Date(iso).toLocaleTimeString('zh-CN',{timeZone:'Asia/Shanghai',hour:'2-digit',minute:'2-digit',hour12:false})}
function dateTime(iso:string){return new Date(iso).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false})}
function EmptyChart({message,label}:{message:string;label:string}){
 return <div className="chart-plot chart-empty" role="img" aria-label={label}><p className="chart-empty-message">{message}</p></div>
}
function Trend({rows,message,minimum}:{rows:Report['trend'];message:string;minimum:number}){
 const points=rows.map((r,i)=>({x:rows.length===1?350:30+i*640/(rows.length-1),y:r.sample_insufficient||r.effective_sessions<minimum||r.metrics['M-01'].value==null?null:130-100*r.metrics['M-01'].value,date:r.date}))
 if(!points.some(p=>p.y!==null))return <EmptyChart label="每日会话响应率趋势图" message={message}/>
 return <svg className="chart-plot chart-trend-svg" viewBox="0 0 700 170" role="img" aria-label="每日会话响应率趋势图"><path className="chart-axis" d="M30 30V130H670" fill="none"/>{[0,50,100].map(n=><text key={n} x="0" y={134-n} fontSize="10">{n}%</text>)}{points.map((p,i)=>p.y!==null&&<g key={p.date}>{i>0&&points[i-1].y!==null&&<line className="chart-series" x1={points[i-1].x} y1={points[i-1].y!} x2={p.x} y2={p.y} strokeWidth="2"/>}<circle className="chart-point" cx={p.x} cy={p.y} r="3"><title>{p.date}：{value(rows[i].metrics['M-01'],'M-01')}</title></circle></g>)}<text x="30" y="157" fontSize="11">{rows[0]?.date}</text><text x="670" y="157" fontSize="11" textAnchor="end">{rows.length>1?rows.at(-1)?.date:''}</text></svg>
}
function Scene({metric,message,effectiveSessions}:{metric?:Value;message:string;effectiveSessions:number}){
 const total=metric?.denominator,after=metric?.numerator
 if(effectiveSessions<MIN_SAMPLE||!total||total<MIN_SAMPLE||after==null||after<0||after>total)return <EmptyChart label="咨询场景分布" message={message}/>
 return <div className="chart-plot chart-scenes" role="img" aria-label="咨询场景分布">{[['退换咨询',after],['其他咨询',total-after]].map(([label,count])=><div className="chart-scene" key={label}><div><span>{label}</span><span>{count} 条 · {(Number(count)/total*100).toFixed(1)}%</span></div><div className="chart-bar-track"><span className="chart-bar" style={{width:(Number(count)/total*100)+'%'}}/></div></div>)}</div>
}
export default function Metrics(){
 const [days,setDays]=useState(1),[demo,setDemo]=useState(false),[actor,setActor]=useState(''),[data,setData]=useState<Report>(),[error,setError]=useState(''),[snapshots,setSnapshots]=useState<{id:string;metric_version:string;period_start:string;payload:Report}[]>([])
 const query='?days='+days+'&demo='+demo
 async function load(){try{const [r,s]=await Promise.all([api<Report>('/admin/metrics'+query+(actor?'&actor='+encodeURIComponent(actor):'')),api<typeof snapshots>('/admin/metrics/snapshots')]);setData(r);setSnapshots(s);setError('')}catch(e){setError(errorText(e))}}
 useEffect(()=>{void load()},[days,demo,actor])
 const publicText=(text:string)=>text.replace(/M13[–—-]16/g,'政策、识图与尺码指标').replace(/\bM-?(\d{1,2})\b/g,(_,number:string)=>data?.definitions.find(d=>d.id==='M-'+number.padStart(2,'0'))?.name??'指标')
 const window=data?clock(data.period_start)+'–'+clock(data.period_end):''
 const noRecords='暂无数据（'+window+' 未产生记录）'
 const insufficient=!!data&&data.effective_sessions<MIN_SAMPLE
 const periodLabel=days===1?'今日':days===7?'近7日':'近30日'
 const sampleNotice=periodLabel+'有效会话 '+(data?.effective_sessions??0)+' 条，样本不足，暂不计算比率'
 const trendMinimum=Math.max(MIN_SAMPLE,data?.trend_min_samples??MIN_SAMPLE)
 const noTrend=!data?.effective_sessions?noRecords:insufficient?sampleNotice:'暂无可绘制数据（每日不足 '+trendMinimum+' 个有效会话）'
 return <AdminLayout title="数据看板"><div className="metric-page">{error&&<Alert role="alert" type="error" title={error}/>}<div className="metric-intro"><p>查看会话响应、AI 解决与退换的当前口径</p>{data&&<span className={'metric-data-status'+(data.demo?' metric-data-demo':'')} role="status"><Icon kind="shield"/>{data.demo?'本页全部为演示数据':'经营数据'}</span>}</div>
  <div className="metric-controls"><Select aria-label="统计周期" value={days} onChange={setDays} options={[{value:1,label:'今日'},{value:7,label:'近7日（周）'},{value:30,label:'近30日'}]}/><label>演示资料 <Switch aria-label="演示资料" checked={demo} onChange={setDemo}/></label><Input aria-label="响应时长坐席" placeholder="响应时长坐席ID（选填）" value={actor} onChange={e=>setActor(e.target.value)}/><Button onClick={()=>void load()}>刷新指标</Button><a href={'/api/admin/metrics/export'+query+(actor?'&actor='+encodeURIComponent(actor):'')}>导出 CSV（含辅助消息率）</a></div>
  {data?<><p className="metric-window">北京时间 {dateTime(data.period_start)} 至 {dateTime(data.period_end)}<span>当前窗口内有效会话 {data.effective_sessions} 条</span></p>
   <div className="metric-cards" aria-label="主要服务指标">{CORE.map(([id,title])=>{
    const current=data.cards[id],comparison=data.comparison.cards[id],delta=comparison?.delta_pp
    const comparable=!insufficient&&current.value!=null&&(current.denominator??0)>=MIN_SAMPLE&&comparison?.previous.value!=null&&(comparison.previous.denominator??0)>=MIN_SAMPLE&&delta!=null
    return <Card key={id} className="metric-card" data-testid={'core-'+id}><div className="metric-label"><span>{title}</span><Tooltip title={publicText(id==='after_sales_share'?'退换咨询会话数 ÷ 有效会话数；沿用会话响应率的测试、机器人排除与会话归并口径':data.definitions.find(d=>d.id===id)?.formula??'')}><Button type="text" aria-label={title+'卡片口径'} size="small"><Icon/></Button></Tooltip></div><strong className={'metric-value'+(insufficient||current.value==null?' metric-value-empty':'')}>{insufficient||current.value==null?'—':(current.value*100).toFixed(1)+'%'}</strong>{insufficient?<p className="metric-basis">{sampleNotice}</p>:<><p className="metric-basis">{current.value==null?'暂无样本 · ':''}分子 {current.numerator??'—'} / 分母 {current.denominator??'—'}</p>{comparable?<p className="metric-change"><Icon kind={delta>0?'up':delta<0?'down':'flat'}/>{delta===0?'环比持平':'环比'+(delta>0?'上升':'下降')+' '+Math.abs(delta).toFixed(1)+' 个百分点'}</p>:<p className="metric-basis">暂无可比样本</p>}</>}</Card>
   })}</div>
   <div className="chart-grid"><section className="chart-card"><header className="chart-heading"><h2>按日趋势</h2><span>会话响应率 · 北京时间</span></header><Trend rows={data.trend} minimum={trendMinimum} message={noTrend}/><p className="chart-note">每日至少 {trendMinimum} 个有效会话才画点，样本不足处断线。</p></section><section className="chart-card"><header className="chart-heading"><h2>场景分布</h2><span>按有效会话计</span></header><Scene metric={data.cards.after_sales_share} effectiveSessions={data.effective_sessions} message={!data.effective_sessions?noRecords:insufficient?sampleNotice:'暂无场景统计数据'}/><p className="chart-note">仅区分退换与其他咨询，不推断细分场景。</p></section></div>
   <div className="metric-secondary-grid"><section className="metric-section"><h2>知识效果</h2><p className="metric-knowledge-value">{(data.knowledge_hit_rate.denominator??0)<MIN_SAMPLE||data.knowledge_hit_rate.value==null?'—':value(data.knowledge_hit_rate,'ratio')}</p><p className="metric-basis">{(data.knowledge_hit_rate.denominator??0)<MIN_SAMPLE&&<>检索样本 {data.knowledge_hit_rate.denominator??0} 条，样本不足，暂不计算比率。<br/></>}检索命中率 · FAQ/RAG 查询返回引用，不等于语义正确率。</p></section><section className="metric-section"><h2>零结果问法 Top20</h2>{data.zero_results.length?<ol className="metric-zero-results">{data.zero_results.map(r=><li key={r.query}><span>{r.query}</span><span>{r.count} 次</span></li>)}</ol>:<Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无零结果问法"/>}</section></div>
   {data.empty_reason&&<p className="metric-empty-reason">{data.empty_reason}</p>}
   <details className="metric-details"><summary>统计口径与完整指标</summary><Alert type="info" title="统计口径" description={publicText(data.limitation)+' 比率样本至少'+MIN_SAMPLE+'条才显示；趋势每日至少'+trendMinimum+'个有效会话才画点；样本不足断线。环比为前一等长时段百分点差，无前期样本不计算。未转人工不视为解决；消息响应率仅辅助导出。满意度少于30份、7天观察不足均明确提示。'}/><Table rowKey="id" pagination={false} scroll={{x:700}} dataSource={data.definitions} columns={[{title:'指标',dataIndex:'name',render:(name,r)=><>{name} <Tooltip title={publicText(r.formula+'；'+r.exclusions)}><Button size="small" aria-label={r.name+'口径'}><Icon/></Button></Tooltip></>},{title:'结果与样本',render:(_,r)=><>{value(data.metrics[r.id],r.id)}{data.metrics[r.id].sample_insufficient&&<Tag>样本不足30</Tag>}</>} ]}/></details>
   <details className="metric-details"><summary>按日趋势明细</summary><Table rowKey="date" pagination={false} scroll={{x:620}} dataSource={data.trend} columns={[{title:'日期',dataIndex:'date'},{title:'会话数',dataIndex:'effective_sessions'},...['M-01','M-03','M-05','M-08','M-09'].map(id=>({title:data.definitions.find(d=>d.id===id)?.name,render:(_:unknown,r:Report['trend'][number])=>value(r.metrics[id],id)}))]}/></details>
   <section className="metric-section metric-snapshots"><header className="metric-section-heading"><h2>不可变小时快照</h2><Button onClick={async()=>{try{await api('/admin/metrics/snapshots',{demo});await load()}catch(e){setError(errorText(e))}}}>保存上一完整小时</Button></header><Table rowKey="id" pagination={{pageSize:8}} dataSource={snapshots.filter(s=>s.metric_version.endsWith('-demo')===demo)} columns={[{title:'小时（北京时间）',dataIndex:'period_start'},{title:'口径版本',dataIndex:'metric_version'},{title:'有效会话',render:(_,r)=>r.payload.effective_sessions}]}/></section>
   <p className="metric-footnote">指标口径 {data.metric_version} · 北京时间 · 样本不足时按空值处理，不做估算。</p>
  </>:!error&&<p className="metric-loading" role="status">正在读取指标…</p>}
 </div></AdminLayout>
}
