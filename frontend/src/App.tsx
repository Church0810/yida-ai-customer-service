import {lazy,Suspense,useEffect,useState} from 'react'
import {Alert,Button,Card,Input,Spin} from 'antd'
import {api,ApiError,errorText} from './api'
import {CapabilitySummary} from './components'
import {BUYER_STATES} from './display'
const Chat=lazy(()=>import('./pages/Chat')),Knowledge=lazy(()=>import('./pages/Knowledge')),Review=lazy(()=>import('./pages/Review'))
const Settings=lazy(()=>import('./pages/Settings')),KnowledgeReadOnly=lazy(()=>import('./pages/KnowledgeReadOnly'))
const Metrics=lazy(()=>import('./pages/Metrics')),Trace=lazy(()=>import('./pages/Trace'))
const Orders=lazy(()=>import('./pages/Orders')),Refunds=lazy(()=>import('./pages/Refunds')),Inventory=lazy(()=>import('./pages/Inventory')),Customers=lazy(()=>import('./pages/Customers'))
function Login(){
 const [password,setPassword]=useState(''),[username,setUsername]=useState('administrator'),[error,setError]=useState(''),[busy,setBusy]=useState(false)
 return <main className="login"><Card><span className="eyebrow">商家工作台</span><h1>登录衣答</h1><p className="muted">维护服装资料，让每次回答有据可循。</p><form onSubmit={async e=>{e.preventDefault();setBusy(true);setError('');try{const result=await api<{role:string}>('/admin/login',{password,username});location.assign(result.role==='agent'?'/admin/workbench':'/admin/knowledge')}catch(e){setError(errorText(e))}finally{setBusy(false)}}}><label htmlFor="username">账号</label><Input id="username" value={username} onChange={e=>setUsername(e.target.value)} autoComplete="username"/><label htmlFor="password">登录密码</label><Input.Password id="password" value={password} onChange={e=>setPassword(e.target.value)} autoComplete="current-password" size="large"/>{error&&<Alert role="alert" type="error" title={error}/>}<Button aria-label="登录" block htmlType="submit" type="primary" loading={busy} disabled={!password}>登录</Button></form><a href="/chat">返回买家咨询</a></Card></main>
}
export default function App(){
 useEffect(()=>{if(location.pathname==='/admin/workbench')location.replace('/admin/conversations')},[])
 const path=location.pathname==='/admin/workbench'?'/admin/conversations':location.pathname,admin=path.startsWith('/admin')&&path!='/admin/login'
 const [auth,setAuth]=useState(!admin),[error,setError]=useState(''),[role,setRole]=useState('')
 const [conversationState,setConversationState]=useState('connecting')
 useEffect(()=>{
  if(admin)return
  const update=(event:Event)=>setConversationState((event as CustomEvent<{state?:string}>).detail?.state??'connecting')
  window.addEventListener('yida:conversation-state',update)
  return()=>window.removeEventListener('yida:conversation-state',update)
 },[admin])
 const statusState=conversationState==='ai'?'active':conversationState
 const statusLabel=BUYER_STATES[conversationState]??'连接中'
 const statusCapsule=statusLabel?<span className={'buyer-status buyer-status-'+statusState} role="status"><i aria-hidden="true"/>{statusLabel}</span>:null
 async function verify(){try{const session=await api<{role:string}>('/admin/session');setRole(session.role);setError('');setAuth(true)}catch(e){if(e instanceof ApiError&&e.status===401)location.replace('/admin/login');else setError(errorText(e))}}
 useEffect(()=>{if(admin)void verify()},[admin])
 if(path==='/admin/login')return <Login/>
 return <div className={admin?'app-shell admin-shell':'app-shell buyer-shell'}><header className="topbar"><a href={admin?'/admin/conversations':'/chat'} className="brand"><span className="brand-mark">衣</span><span className="brand-copy"><strong>衣答</strong></span></a>{!admin&&<nav aria-label="主要导航"><a href="/admin/knowledge">商家工作台</a></nav>}{!admin&&<div className="buyer-top-actions">{statusCapsule}<button className="buyer-new-session" type="button" onClick={()=>window.dispatchEvent(new Event('yida:new-session'))}>新会话</button></div>}{admin&&auth&&<div className="admin-top-actions"><a href="/chat">买家咨询</a><Button onClick={async()=>{await api('/admin/logout',{});location.assign('/admin/login')}}>退出登录</Button></div>}</header>{error?<div className="page-padding"><Alert type="error" role="alert" title={error} action={<Button onClick={()=>void verify()}>重试连接</Button>}/></div>:!auth?<Spin className="page-padding"/>:<><Suspense fallback={<Spin className="page-padding"/>}>{path==='/admin/knowledge'?(role==='agent'?<KnowledgeReadOnly/>:<Knowledge/>):path==='/admin/conversations'?<Review/>:['/admin/orders','/admin/refunds','/admin/inventory','/admin/customers'].includes(path)?(role!=='admin'?<Alert type="error" title="仅管理员可访问运营数据"/>:path==='/admin/orders'?<Orders/>:path==='/admin/refunds'?<Refunds/>:path==='/admin/inventory'?<Inventory/>:<Customers/>):path==='/admin/trace'?<Trace/>:path==='/admin/metrics'?(role==='agent'?<Alert type="error" title="仅主管和管理员可访问数据看板"/>:<Metrics/>):path==='/admin/settings'?(role==='admin'?<Settings/>:<Alert type="error" title="仅管理员可维护账号与配置"/>):<Chat/>}</Suspense></>}</div>
}

