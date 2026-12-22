import {useEffect,useRef,useState} from 'react'
import {Alert,Button,Drawer,Dropdown,Empty,Input,Select,Tag,Modal,Tabs} from 'antd'
import {api,errorText,STATE,type Conversation,type Product,type Item} from '../api'
import {AdminLayout} from '../AdminLayout'
import {Transcript} from '../Transcript'
import {AnswerBody,AnswerQuestions} from '../components'
import {consultationItemLabel,itemAnswerDisplay,productDisplayName} from '../display'
import {CHECK_LABELS,DECISION_LABELS,ReviewFact,ReviewSummary,factLabel,isHistorical,reviewDecisions,reviewSnapshots} from '../ReviewSummary'
import {usePolling} from '../polling'
import {useWorkbenchNotices,WorkbenchNoticeSettings,WorkbenchMetadata,QualityReview,KnowledgeLoop} from '../WorkbenchTools'
type Summary={id:string;state:string;created_at:string;review:Record<string,string>;items:Item[];last_message_at:string;unread:boolean;unread_supplement?:boolean;waiting_seconds?:number|null;timeout?:{seconds:number;kind:string};tags:string[];note:string}
type Detail=Conversation&{tags?:string[];note?:string;problem_key?:string;requests:{id:string;state:string;trace:unknown;diagnostics?:{code:string;category:string;message:string}[]}[];diagnostic_counts?:Record<string,number>;events:{action:string;created_at:string}[]}
function conversationTitle(items:Item[],products:Product[]){return [...new Set(items.map(i=>productDisplayName(products.find(p=>p.id===i.product_id),'商品')))].join(' / ')||'一般咨询'}
const QUEUES=[['','全部'],['waiting_human','待处理'],['human','已接管'],['timeout','超时未响应']] as const
const PHRASES=['您好，已查看本次资料。','请补充本商品的必要信息。','我会根据已发布资料为您核实。']
function queueItems(row:Summary){
 const scoped=row.items.filter(i=>row.review[i.item_id])
 return scoped.length||row.state==='waiting_human'?scoped:row.items
}
function waitingLabel(seconds:number|null|undefined){
 if(seconds==null||!Number.isFinite(seconds)||seconds<0)return '等待时间未知'
 const whole=Math.floor(seconds)
 if(whole<60)return `已等待 ${whole} 秒`
 if(whole<3600)return `已等待 ${Math.floor(whole/60)} 分钟`
 return `已等待 ${Math.floor(whole/3600)} 小时 ${Math.floor(whole%3600/60)} 分钟`
}
function ReviewStatus({state,label}:{state:string;label?:string}){
 const tone=state==='waiting_human'||state==='timeout'?'waiting':state==='ended'?'ended':'active'
 return <span className={'review-state review-state-'+tone}><svg width="12" height="12" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><circle cx="8" cy="8" r="6"/>{tone==='waiting'?<path d="M8 4.5V8l2 1.5"/>:tone==='ended'?<path d="m5 8 2 2 4-4"/>:<path d="M5 6h6M5 9h4"/>}</svg>{label??STATE[state]??state}</span>
}
export default function Review(){
 const [list,setList]=useState<Summary[]>([]),[filter,setFilter]=useState<string>(),[selected,setSelected]=useState(''),[detail,setDetail]=useState<Detail>(),[products,setProducts]=useState<Product[]>([]),[error,setError]=useState(''),[savedDraft,setSavedDraft]=useState({id:'',text:''}),[busy,setBusy]=useState(false),[focus,setFocus]=useState(''),[evidenceOpen,setEvidenceOpen]=useState(false)
 const notification=useWorkbenchNotices(),{prefs,notices,error:noticeError}=notification
 const [query,setQuery]=useState(''),[tag,setTag]=useState(''),[product,setProduct]=useState<string>(),[from,setFrom]=useState(''),[to,setTo]=useState(''),[actor,setActor]=useState(''),[verdict,setVerdict]=useState<string>(),[endOpen,setEndOpen]=useState(false),[reason,setReason]=useState<string>(),[references,setReferences]=useState<{id:string;title:string;version:number;body:string}[]>([]),[citationIds,setCitationIds]=useState<string[]>([])
 const [summary,setSummary]=useState<Record<string,number>>({}),[role,setRole]=useState(''),[online,setOnline]=useState(false),[staff,setStaff]=useState<{id:string;username:string;online:boolean;load:number;capacity:number}[]>([]),[target,setTarget]=useState<string>()
 const [imageSizes,setImageSizes]=useState<Record<string,string>>({})
 const [filtersOpen,setFiltersOpen]=useState(false),[settingsOpen,setSettingsOpen]=useState(false),[resumeOpen,setResumeOpen]=useState(false),[citationsOpen,setCitationsOpen]=useState(false),[search,setSearch]=useState(''),[listReady,setListReady]=useState(false)
 const listSeq=useRef(0)
 const chosen=useRef(''),posting=useRef(false),detailSeq=useRef(0);chosen.current=selected
 const draft=savedDraft.id===selected?savedDraft.text:''
 function setDraft(text:string){if(!selected||chosen.current!==selected)return;sessionStorage.setItem('yida-human-draft-'+selected,text);setSavedDraft({id:selected,text})}
 async function loadList(){
  const seq=++listSeq.current,params=new URLSearchParams()
  for(const [k,v] of Object.entries({state:filter,query,tag,product_id:product,from_at:from?new Date(from).toISOString():undefined,to_at:to?new Date(to).toISOString():undefined,assigned_actor:actor,verdict}))if(v)params.set(k,v)
  const [counts,rows]=await Promise.all([api<Record<string,number>>('/admin/workbench/summary'),api<Summary[]>('/admin/workbench/list?'+params)])
  if(seq===listSeq.current){setSummary(counts);setList(rows);setListReady(true)}
 }
 function clearExtras(){setTag('');setProduct(undefined);setFrom('');setTo('');setActor('');setVerdict(undefined)}
 function chooseQueue(key:string){setFilter(key||undefined);setSearch('');setQuery('');clearExtras()}
 function selectConversation(id:string){if(busy||(draft.trim()&&id!==selected&&!confirm('当前人工草稿已保存，切换会话？')))return;setSelected(id)}
 useEffect(()=>{const timer=setTimeout(()=>setQuery(search.trim()),240);return()=>clearTimeout(timer)},[search])
 async function loadDetail(id=selected){if(!id)return;const seq=++detailSeq.current;const value=await api<Detail>('/admin/conversations/'+id);if(chosen.current===id&&seq===detailSeq.current){setDetail(value);await api(`/admin/workbench/${id}/read`,{last_message_id:value.messages.at(-1)?.id})}}
 useEffect(()=>{void api<Product[]>('/admin/products').then(setProducts).catch(e=>setError(errorText(e)))},[])
 useEffect(()=>{void api<{role:string}>('/admin/session').then(async s=>{setRole(s.role);if(s.role!=='agent')setStaff(await api('/admin/staff'))}).catch(e=>setError(errorText(e)))},[])
 useEffect(()=>{if(!online)return;const heartbeat=setInterval(()=>void api('/admin/staff/presence',{online:true},'PUT').catch(e=>setError(errorText(e))),30000);return()=>clearInterval(heartbeat)},[online])
 useEffect(()=>{const id=new URLSearchParams(location.search).get('conversation_id');if(id)setSelected(id)},[])
 useEffect(()=>{void loadList().catch(e=>setError(errorText(e)))},[filter,query,tag,product,from,to,actor,verdict])
 useEffect(()=>{setDetail(undefined);setFocus('');setError('');setCitationIds([]);setEvidenceOpen(false);setCitationsOpen(false);setTarget(undefined);setReferences([]);setSavedDraft({id:selected,text:sessionStorage.getItem('yida-human-draft-'+selected)??''});if(!selected)return;void api<typeof references>('/admin/workbench/knowledge?conversation_id='+selected).then(value=>{if(chosen.current===selected)setReferences(value)}).catch(e=>{if(chosen.current===selected)setError(errorText(e))});void loadDetail().catch(e=>{if(chosen.current===selected)setError(errorText(e))})},[selected])
 usePolling(async()=>{try{await loadList();await loadDetail()}catch(e){if(chosen.current===selected)setError(errorText(e))}})
 async function action(name:string,body:unknown={}){setBusy(true);setError('');try{await api(`/admin/conversations/${selected}/${name}`,body);if(name==='resume'&&role==='agent'){chosen.current='';setSelected('')}else await loadDetail();await loadList();return true}catch(e){if(chosen.current===selected)setError(errorText(e));return false}finally{setBusy(false)}}
 async function send(){if(!draft.trim()||busy||posting.current||detail?.state!=='human')return;posting.current=true;setBusy(true);setError('');try{await api(`/admin/conversations/${selected}/reply`,{text:draft,citation_ids:citationIds});setCitationIds([]);setDraft('');await loadDetail()}catch(e){setError(errorText(e))}finally{posting.current=false;setBusy(false)}}
 const active=detail?.items.find(i=>i.item_id===focus)??detail?.items.find(i=>detail.review[i.item_id])??detail?.items[0]
 const snapshots=reviewSnapshots(detail,active),decisions=reviewDecisions(snapshots)
 const lastMessageAt=detail?.messages.at(-1)?.created_at??new Date().toISOString()
 const result=snapshots.at(-1)?.result
 const replyDisplay=result?itemAnswerDisplay(result,products.find(p=>p.id===result.product_id)):null
 const categories:Record<string,string>={timeout:'超时',rate_limit:'限流',response_validation:'响应校验',upstream:'上游失败',network:'连接失败',configuration:'配置异常',budget:'费用或批次停止',context:'结果失效',processing:'处理异常',other:'未分类'}
 const citations=[...(result?.citations??[]),...decisions.flatMap(({decision})=>decision.citations)].filter((c,i,all)=>all.findIndex(x=>x.knowledge_id===c.knowledge_id&&x.version===c.version&&x.source_type===c.source_type)===i)
 const evidence=<div className="review-evidence-content">
  {detail&&detail.items.length>0&&<section className="review-evidence-section"><label className="field">咨询项<Select aria-label="咨询项依据" value={active?.item_id} options={detail.items.map(i=>({value:i.item_id,label:consultationItemLabel(i,detail.items,products)}))} onChange={setFocus}/></label>{active&&detail.review[active.item_id]&&<p className="muted">本项复核原因：{detail.review[active.item_id]}</p>}</section>}
  <section className="review-evidence-section"><h3>用户事实</h3><p className="review-section-note">保留数值、来源与冲突标记</p>{detail&&active&&Object.keys(active.facts).length?Object.entries(active.facts).map(([field,fact])=><ReviewFact key={field} field={field} fact={fact} detail={detail} item={active}/>):<p className="muted">暂无已记录的用户事实</p>}</section>
  <section className="review-evidence-section"><h3>本次图片观察</h3><p className="review-section-note">仅描述可见内容，不构成质量鉴定或责任认定</p><div className="review-evidence-images">{detail&&active&&detail.attachments.filter(a=>a.bindings.some(b=>b.item_id===active.item_id)).map(a=><a href={'/api/attachments/'+a.id} key={a.id} target="_blank" rel="noreferrer">{a.source_kind==='video'?<video controls preload="metadata" className="review-evidence-image" src={'/api/attachments/'+a.id} aria-label={'本项视频'}/>:<><img className="review-evidence-image" src={'/api/attachments/'+a.id} alt={'本项材料'} onLoad={e=>{const img=e.currentTarget;setImageSizes(old=>({...old,[a.id]:img.naturalWidth+' × '+img.naturalHeight+' 像素'}))}}/>{imageSizes[a.id]&&<span className="review-image-dimensions">{imageSizes[a.id]}</span>}</>}</a>)}</div>{result?.observations?.length?result.observations.map((o,i)=><div className="review-observation" key={i}><strong>{o.timestamp_seconds!=null?'视频第 '+o.timestamp_seconds.toFixed(2)+' 秒':'本次图片'}</strong><AnswerBody body={[o.location,o.description].filter(Boolean).join(' ')}/><p className="review-section-note">{o.findings.join(' / ')}{o.needs_more_images?' · 需要补充图片':''}</p></div>):<p className="muted">暂无图片观察结果</p>}{!!result?.video_defects?.length&&<div>{result.video_defects.map((d,i)=><p key={i}>{d.finding==='damage'?'破损':'污渍'} · {d.location}（{d.timestamps.map(t=>t.toFixed(2)+'秒').join('、')}）</p>)}</div>}</section>
  <section className="review-evidence-section"><h3>政策条件</h3><p className="review-section-note">逐项保留已产生的结论与条件核对</p>{result&&replyDisplay?<><ReviewStatus state={result.status} label={DECISION_LABELS[result.status]??result.status}/><AnswerBody body={replyDisplay.body}/><AnswerQuestions body={replyDisplay.body} questions={replyDisplay.questions}/>{!!result.size_recommendations?.length&&<p>参考尺码 {result.size_recommendations.join(' / ')}</p>}{decisions.map(({label,decision:d,snapshot})=><div className="review-policy" key={label}><strong>{label} · {DECISION_LABELS[d.status]??'待核实'}</strong>{detail&&isHistorical(detail,active,snapshot)&&<p>历史判定，新增材料待核实</p>}<AnswerBody body={d.reason}/>{d.checks.map((c,i)=><div className="review-policy-check" key={i}><p>{c.explanation}</p><small className="muted">{factLabel(c.field)} · {CHECK_LABELS[c.result]??'待核实'}</small></div>)}</div>)}{!decisions.length&&<p className="muted">暂无退换政策判定</p>}</>:<p className="muted">暂无已产生的判定结果</p>}</section>
  <section className="review-evidence-section"><h3>引用版本</h3><p className="review-section-note">展示作答时引用的资料快照</p>{citations.length?citations.map((c,i)=><blockquote className="review-citation" key={i}><strong>《{c.title}》v{c.version}</strong><p>{c.excerpt}</p><small>{c.source} · {c.effective_at}</small></blockquote>):<p className="muted">暂无引用版本</p>}</section>
 </div>
 const otherFilters=Boolean(tag||product||from||to||actor||verdict||filter&&!QUEUES.some(([key])=>key===filter))
 const selectedTitle=detail?conversationTitle(detail.items,products):''
 const settingsButton=<div className="review-page-actions">
  {(noticeError||notices.length>0)&&<span className="review-notice-primary" role={noticeError?'alert':'status'} title={noticeError||notices[0]?.text}>{noticeError?'接待提醒暂不可用':notices.length+' 条接待提醒'}</span>}
  <span className={online?'review-presence-label is-online':'review-presence-label'}><i aria-hidden="true"/>{online?'接待在线':'接待离线'}</span>
  <Button onClick={()=>setSettingsOpen(true)}>接待设置</Button>
 </div>
 return <AdminLayout title="会话复核" actions={settingsButton}>
  <div className="review-page review-workspace">
   {error&&<Alert role="alert" type="error" title={error}/>}
   <div className={'review-grid'+(selected?' review-has-selection':'')}>
    <aside className="review-list" aria-label="会话队列">
     <header className="review-queue-heading"><h2>会话队列</h2>{listReady&&<span>{list.length} 条</span>}</header>
     <div className="review-summary-bar" aria-label="复核会话数据条">
      {QUEUES.map(([key,label])=><Button key={key} aria-pressed={(filter??'')===key} type={(filter??'')===key?'primary':'text'} onClick={()=>chooseQueue(key)}>{label}{key&&<> <span>{summary[key]??0}</span></>}</Button>)}
     </div>
     <div className="review-search-row">
      <Input allowClear aria-label="搜索会话" placeholder="搜消息、编号或备注" value={search} onChange={e=>setSearch(e.target.value)}/>
      <Button aria-label="更多筛选" onClick={()=>setFiltersOpen(true)} type={otherFilters?'primary':'default'}>筛选{otherFilters?' ·':''}</Button>
     </div>
     <div className="review-list-scroll">
      {!list.length&&<Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={!listReady?'正在加载会话…':filter||query||otherFilters?'没有符合条件的会话':'暂无会话'}/>}
      {list.map(cv=>{
       const items=queueItems(cv)
       const reason=Object.values(cv.review).find(Boolean)
       return <button aria-pressed={selected===cv.id} className={'conversation-row '+(selected===cv.id?'selected ':'')+(cv.timeout?'timeout':'')} key={cv.id} disabled={busy} onClick={()=>selectConversation(cv.id)}>
        <div className="review-conversation-top"><strong>{items.length?conversationTitle(items,products):cv.items.length?'复核范围待核实':'一般咨询'}</strong><ReviewStatus state={cv.state}/></div>
        <span className="review-row-meta">{new Date(cv.last_message_at).toLocaleString('zh-CN',{month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit',hour12:false})} · 编号 {cv.id.slice(0,8)}{cv.items.length>1&&' · '+cv.items.length+' 个商品'}</span>
        {reason&&<span className="review-reason" title={reason}>{reason}</span>}
        {(cv.unread||cv.timeout||cv.state==='waiting_human'||!!cv.tags?.length)&&<div className="review-row-labels">
         {cv.unread&&<span className="unread-dot">● {cv.unread_supplement?'有新补充':'未读'}</span>}
         {cv.state==='waiting_human'&&<span className="review-waiting">{waitingLabel(cv.waiting_seconds)}</span>}
         {cv.timeout&&<ReviewStatus state="timeout" label={'超时 '+Math.floor(cv.timeout.seconds)+'秒'}/>}
         {cv.tags?.slice(0,2).map(t=><Tag key={t}>{t}</Tag>)}
        </div>}
       </button>
      })}
     </div>
    </aside>
    <section className="review-center" aria-label="会话详情">
     {!detail?<div className="review-empty">{selected&&<Button className="review-back" onClick={()=>selectConversation('')}>返回队列</Button>}<Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={selected?(error?'会话详情加载失败':'正在加载会话…'):'选择一条会话查看聊天记录'}/></div>:<>
      <div className="review-toolbar">
       <div className="review-conversation-title"><Button className="review-back" type="text" onClick={()=>selectConversation('')}>返回队列</Button><strong title={selectedTitle}>{selectedTitle}</strong><ReviewStatus state={detail.state}/></div>
       <div className="review-conversation-actions">
        <Button className="review-evidence-trigger" onClick={()=>setEvidenceOpen(true)}>查看依据</Button>
        {detail.state!=='human'&&detail.state!=='ended'&&<Button type="primary" disabled={busy} onClick={()=>void action('takeover')}>接管会话</Button>}
        {detail.state!=='ended'&&<Dropdown trigger={['click']} menu={{items:[
         ...(['human','waiting_human'].includes(detail.state)?[{key:'resume',label:'恢复 AI'}]:[]),
         ...(role&&role!=='agent'&&['human','waiting_human'].includes(detail.state)?[{key:'reassign',label:'改派当前会话'}]:[]),
         {key:'end',label:'结束会话',danger:true}
        ],onClick:({key})=>{if(key==='resume')setResumeOpen(true);if(key==='reassign')setSettingsOpen(true);if(key==='end'){setReason(undefined);setEndOpen(true)}}}}><Button disabled={busy} aria-label="更多会话操作">更多 <span aria-hidden="true">⌄</span></Button></Dropdown>}
       </div>
      </div>
      <ReviewSummary detail={detail} item={active} products={products} snapshots={snapshots} onSelect={setFocus}/>
      <div className="buyer-shell review-chat">
       <Transcript messages={detail.messages} products={products} attachments={detail.attachments}/>
       {detail.state==='human'?<div className="composer review-composer">
        <Input.TextArea aria-label="人工回复内容" value={draft} onChange={e=>setDraft(e.target.value)} autoSize={{minRows:2,maxRows:4}} maxLength={4000} readOnly={busy} placeholder="输入人工回复，失败时保留草稿"/>
        {citationsOpen&&<div className="review-reply-citations"><Select aria-label="引用已发布知识" placeholder="选择已发布知识" className="wide" mode="multiple" maxCount={5} value={citationIds} onChange={setCitationIds} options={references.map(r=>({value:r.id,label:r.title+' · v'+r.version}))}/>{references.filter(r=>citationIds.includes(r.id)).map(r=><details key={r.id}><summary>{r.title} · v{r.version}</summary><blockquote>{r.body}</blockquote></details>)}</div>}
        <div className="composer-actions"><div className="review-reply-tools"><Select aria-label="快捷短语" placeholder="快捷短语" value={undefined} disabled={busy} onChange={v=>setDraft(draft+v)} options={(prefs?.phrases.length?prefs.phrases:PHRASES).map(value=>({value,label:value}))}/><Button type="text" aria-expanded={citationsOpen} onClick={()=>setCitationsOpen(!citationsOpen)}>引用知识{citationIds.length>0?' '+citationIds.length:''}</Button></div><Button aria-label="发送人工回复" type="primary" disabled={busy||!draft.trim()} onClick={()=>void send()}>发送人工回复</Button></div>
       </div>:<div className="review-composer-hint">{detail.state==='ended'?'会话已结束。':'接管会话后可人工回复。'}</div>}
      </div>
     </>}
    </section>
   </div>
  </div>
  <Drawer title="更多筛选" open={filtersOpen} onClose={()=>setFiltersOpen(false)} size={380} destroyOnHidden>
   <div className="review-filter-form">
    <label className="field">其他状态<Select aria-label="会话状态筛选" allowClear placeholder="选择其他状态" value={filter&&!QUEUES.some(([key])=>key===filter)?filter:undefined} onChange={setFilter} options={[{value:'active',label:'进行中'},...Object.entries(STATE).filter(([key])=>!QUEUES.some(([q])=>q===key)).map(([value,label])=>({value,label}))]}/></label>
    <label className="field">标签<Input aria-label="筛选标签" allowClear value={tag} onChange={e=>setTag(e.target.value)}/></label>
    <div className="inline"><Button onClick={()=>setTag('blocked')}>拦截会话</Button><Button onClick={()=>setTag('moderation_warn')}>审核预警</Button></div>
    <label className="field">商品<Select allowClear aria-label="筛选商品" value={product} onChange={setProduct} options={products.map(p=>({value:p.id,label:productDisplayName(p)}))}/></label>
    <label className="field">起始时间<Input aria-label="筛选开始时间" type="datetime-local" value={from} onChange={e=>setFrom(e.target.value)}/></label>
    <label className="field">截止时间<Input aria-label="筛选结束时间" type="datetime-local" value={to} onChange={e=>setTo(e.target.value)}/></label>
    <label className="field">坐席<Input aria-label="筛选坐席" placeholder="坐席 ID" value={actor} onChange={e=>setActor(e.target.value)}/></label>
    <label className="field">售后结论<Select aria-label="筛选结论" allowClear value={verdict} onChange={setVerdict} options={[{value:'eligible',label:'符合'},{value:'ineligible',label:'不符合'},{value:'human_review',label:'人工复核'}]}/></label>
    <div className="inline"><Button disabled={!list.length} onClick={()=>{const row=list[Math.floor(Math.random()*list.length)];if(row)selectConversation(row.id);setFiltersOpen(false)}}>随机抽检</Button><Button onClick={()=>{setTag('风险');setFilter(undefined);setFiltersOpen(false)}}>按风险抽检</Button></div>
    <div className="inline"><Button onClick={()=>chooseQueue('')}>清空筛选</Button><Button type="primary" onClick={()=>setFiltersOpen(false)}>查看结果</Button></div>
   </div>
  </Drawer>
  <Drawer title="接待设置" open={settingsOpen} onClose={()=>setSettingsOpen(false)} size={430} destroyOnHidden>
   <div className="review-filter-form">
    <section className="edit-block"><h3>接待状态</h3><p className="muted">在线时可自动分配会话，默认上限为 5 个。</p><Button onClick={async()=>{try{const result=await api<{online:boolean}>('/admin/staff/presence',{online:!online},'PUT');setOnline(result.online);await loadList()}catch(e){setError(errorText(e))}}}>{online?'设为离线':'设为在线'}</Button></section>
    {role&&role!=='agent'&&<section className="edit-block"><h3>改派会话</h3><Select aria-label="改派坐席" placeholder="选择在线坐席" value={target} onChange={setTarget} options={staff.filter(s=>s.online).map(s=>({value:s.id,label:s.username+' · '+s.load+'/'+s.capacity}))}/><div className="inline"><Button onClick={()=>void api<typeof staff>('/admin/staff').then(setStaff).catch(e=>setError(errorText(e)))}>刷新坐席负荷</Button><Button type="primary" disabled={!selected||!target||!['human','waiting_human'].includes(detail?.state??'')} onClick={async()=>{try{await api('/admin/staff/reassign/'+selected,{account_id:target});await loadDetail();await loadList();setStaff(await api('/admin/staff'));setSettingsOpen(false)}catch(e){setError(errorText(e))}}}>改派当前会话</Button></div></section>}
    <WorkbenchNoticeSettings {...notification}/>
    <section className="edit-block"><h3>个人快捷短语</h3><Input aria-label="维护快捷短语" defaultValue={prefs?.phrases.join('|')} placeholder="用竖线分隔，回车保存" disabled={!prefs} onPressEnter={e=>void notification.save({phrases:e.currentTarget.value.split('|').map(s=>s.trim()).filter(Boolean)})}/></section>
    <details className="review-workbench-bottom"><summary>知识改进与回归</summary><KnowledgeLoop/></details>
    {error&&<Alert type="error" title={error}/>}
   </div>
  </Drawer>
  <Modal title="确认恢复 AI 接待？" open={resumeOpen} okText="确认恢复" cancelText="取消" confirmLoading={busy} onCancel={()=>setResumeOpen(false)} onOk={async()=>{if(await action('resume',{confirm:true}))setResumeOpen(false)}}>只处理新消息，旧问题不会自动重跑。</Modal>
  <Modal title="结束会话" open={endOpen} okText="确认结束" cancelText="取消" confirmLoading={busy} okButtonProps={{disabled:!reason}} onCancel={()=>setEndOpen(false)} onOk={async()=>{if(await action('end',{reason}))setEndOpen(false)}}><Select aria-label="结束原因" className="wide" placeholder="必选结束原因" value={reason} onChange={setReason} options={[{value:'resolved',label:'已解决'},{value:'unresolved',label:'未解决'},{value:'invalid',label:'无效'},{value:'other',label:'其他'}]}/></Modal>
  <Drawer rootClassName="review-evidence-drawer" title="逐项材料与判定依据" open={evidenceOpen} onClose={()=>setEvidenceOpen(false)} size="min(500px, 100vw)" destroyOnHidden>
   {detail&&<Tabs items={[
    {key:'evidence',label:'判定依据',children:evidence},
    {key:'work',label:'内部记录',children:<div className="review-evidence-tools"><WorkbenchMetadata detail={detail} onSaved={()=>void Promise.all([loadList(),loadDetail()]).catch(e=>setError(errorText(e)))}/><QualityReview key={detail.id} detail={detail}/></div>},
    {key:'diagnostics',label:'诊断与历史',children:<div className="review-evidence-tools"><h3>请求诊断</h3><div aria-label="本会话故障分类">{Object.entries(detail.diagnostic_counts??{}).map(([category,count])=><Tag key={category}>{categories[category]??'未分类'} {count}</Tag>)}</div>{detail.requests.filter(r=>r.diagnostics?.length).map(r=><div key={r.id} className="edit-block"><small className="muted">请求编号 {r.id}</small>{r.diagnostics?.map(d=><p key={d.code}>{d.message}</p>)}</div>)}<h3>操作记录</h3>{detail.events.map((e,i)=><p className="muted" key={i}>{e.action} · {new Date(e.created_at).toLocaleString('zh-CN')}</p>)}</div>}
   ]}/>}
  </Drawer>
 </AdminLayout>
}
