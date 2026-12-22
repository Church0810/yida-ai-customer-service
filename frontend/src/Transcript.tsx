import {Button,Tag} from 'antd'
import {useEffect,useLayoutEffect,useRef,useState,type ReactNode} from 'react'
import {type Message,type Product,type Conversation} from './api'
import {AnswerBody,AnswerQuestions,ResultCard,Sources} from './components'
import {buyerAnswerText,consultationItemLabel,oneReplySentence} from './display'

function LazyPhoto({id}:{id:string}){
 const [failed,setFailed]=useState(false)
 return failed?<span role="status">图片加载失败 <Button size="small" onClick={()=>setFailed(false)}>重新加载图片</Button></span>:<img loading="lazy" className="message-image" src={'/api/attachments/'+id} alt="买家图片" onError={()=>setFailed(true)}/>
}

function ChatAnswer({message,products,buyerView}:{message:Message;products:Product[];buyerView:boolean}){
 const answer=message.answer
 if(!answer)return message.text?<AnswerBody body={message.role==='assistant'?oneReplySentence([message.text]):message.text}/>:null
 const entries=answer.items.map(item=>({item,product:products.find(p=>p.id===item.product_id),label:consultationItemLabel(item,answer.items,products)}))
 const summaries=entries.map(({item,product,label})=>({label,text:buyerAnswerText(item,product,buyerView)})).filter(entry=>entry.text)
 const general=answer.general
 const generalText=general?buyerAnswerText(general):''
 const body=oneReplySentence([generalText,...summaries.map(({label,text})=>summaries.length>1?`${label}：${text}`:text)])
 return <>
  <div className="chat-answer"><AnswerBody body={body||oneReplySentence(message.text?[message.text]:[])}/></div>
  {!buyerView&&(general||entries.length>0)&&<details className="chat-answer-details">
   <summary>查看答复详情</summary>
   {general&&<div className="general-answer"><Tag>通用咨询</Tag><AnswerBody body={general.body}/><AnswerQuestions body={general.body} questions={general.questions}/><Sources citations={general.citations} executionMode={answer.execution_mode}/></div>}
   {entries.map(({item,product,label})=><ResultCard key={item.item_id} result={item} title={label} executionMode={answer.execution_mode} product={product}/>)}
  </details>}
 </>
}

export function Transcript({messages,products,attachments,onFeedback,hasOlder,onLoadOlder,buyerView=false,welcomeActions}:{messages:Message[];products:Product[];attachments?:Conversation['attachments'];onFeedback?:(messageId:string,helpful:boolean)=>void;hasOlder?:boolean;onLoadOlder?:()=>Promise<void>;buyerView?:boolean;welcomeActions?:ReactNode}){
 const region=useRef<HTMLDivElement>(null)
 const height=useRef(0),loadingOlder=useRef(false),[loading,setLoading]=useState(false)
 useLayoutEffect(()=>{if(loadingOlder.current&&region.current){region.current.scrollTop+=region.current.scrollHeight-height.current;loadingOlder.current=false}},[messages.length])
 useEffect(()=>{if(!loadingOlder.current&&!loading)region.current?.scrollTo({top:region.current.scrollHeight,behavior:'smooth'})},[messages.length])
 return <div ref={region} className="transcript" aria-label="会话消息" aria-live="polite">
  {hasOlder&&<Button loading={loading} onClick={async()=>{height.current=region.current?.scrollHeight??0;loadingOlder.current=true;setLoading(true);try{await onLoadOlder?.()}finally{setLoading(false)}}}>加载更早消息</Button>}
  {!messages.length&&<div className="welcome"><h2>你好，今天想了解哪件衣服？</h2><p className="muted">可直接询问店铺政策、洗护常识与退换流程；选择商品后可核对尺码与退换条件。</p>{welcomeActions}</div>}
  {messages.map(m=><article className={`message message-${m.role}`} key={m.id} data-message-role={m.role}>
   <div className="message-meta"><Tag>{({user:'买家',assistant:buyerView?'衣答AI':'AI客服',human:'人工客服',staff:'人工客服',system:'系统通知'} as Record<string,string>)[m.role]??m.role}</Tag><span>{new Date(m.created_at).toLocaleTimeString('zh-CN')}</span>{m.answer?.execution_mode==='offline_mock'&&<Tag color="warning">工程替身 · 非真实AI</Tag>}</div>
   {!m.answer&&m.role!=='assistant'&&m.text&&<p className="preserve">{m.text}</p>}
   {!buyerView&&m.citations&&<Sources citations={m.citations}/>}
   {!!m.attachment_ids?.length&&<div className="inline">{m.attachment_ids.map(id=><a href={'/api/attachments/'+id} target="_blank" rel="noreferrer" key={id}>{attachments?.some(a=>a.id===id&&a.source_kind==='video')?<video controls preload="metadata" className="message-image" src={'/api/attachments/'+id} aria-label="买家视频"/>:<LazyPhoto id={id}/>}</a>)}</div>}
   {(m.answer||m.role==='assistant')&&<ChatAnswer message={m} products={products} buyerView={buyerView}/>}
   {!buyerView&&m.answer&&onFeedback&&<div className="inline"><Button size="small" onClick={()=>onFeedback(m.id,true)}>有帮助</Button><Button size="small" onClick={()=>onFeedback(m.id,false)}>没帮助</Button></div>}
  </article>)}
 </div>
}
