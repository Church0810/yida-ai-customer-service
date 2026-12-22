import {useEffect,useLayoutEffect,useRef,useState,type ReactNode} from 'react'
import {api} from './api'
const navigationIcons:Record<string,string>={
 '/admin/knowledge':'M3 2.5h6a3 3 0 0 1 3 3v8H6a3 3 0 0 0-3 0z M3 10.5h6 M6 5.5h3 M6 8h3',
 '/admin/conversations':'M2 2.5h12v9H7l-4 2v-2H2z M5 5.5h6 M5 8.5h4',
 '/admin/trace':'M5 3h6 M8 5v2 M8 9v2 M5 13h6 M3 1.5h10v3H3z M3 7h10v2H3z M3 11.5h10v3H3z',
 '/admin/metrics':'M2 2v12h12 M5 11V7 M8 11V4 M11 11V6',
 '/admin/orders':'M4 2.5h8v12H4z M6 1.5h4v3H6z M6 7h4 M6 10h4',
 '/admin/refunds':'M6 3H3v3 M3 3l3 3 M3 3h6a5 5 0 1 1-4.6 7 M7 7h3 M7 9h3',
 '/admin/inventory':'M2 5l6-3 6 3v7l-6 3-6-3z M2 5l6 3 6-3 M8 8v7 M5 3.5l6 3',
 '/admin/customers':'M10.5 4.5a2.5 2.5 0 1 1-5 0 2.5 2.5 0 0 1 5 0 M3 14v-1a5 5 0 0 1 10 0v1',
 '/admin/settings':'M2 4h12 M2 8h12 M2 12h12 M5 2.5v3 M11 6.5v3 M6 10.5v3',
}
export function AdminLayout({title,children,actions}:{title:string;children:ReactNode;actions?:ReactNode}){
 const [role,setRole]=useState('')
 const [sidebarCollapsed,setSidebarCollapsed]=useState(false)
 const collapseButton=useRef<HTMLButtonElement>(null)
 const expandButton=useRef<HTMLButtonElement>(null)
 const moveToggleFocus=useRef(false)
 useLayoutEffect(()=>{
  if(!moveToggleFocus.current)return
  moveToggleFocus.current=false
  const button=sidebarCollapsed?expandButton:collapseButton
  button.current?.focus({preventScroll:true})
 },[sidebarCollapsed])
 function toggleSidebar(){
  moveToggleFocus.current=true
  setSidebarCollapsed(collapsed=>!collapsed)
 }
 useEffect(()=>{void api<{role:string}>('/admin/session').then(r=>setRole(r.role)).catch(()=>setRole(''))},[])
 const main=[['/admin/conversations','会话复核'],['/admin/knowledge',role==='agent'?'知识查阅':'知识配置'],...(role&&role!=='agent'?[['/admin/metrics','数据看板']]:[])]
 const tools=[['/admin/trace','链路与未解决'],...(role==='admin'?[['/admin/orders','订单管理'],['/admin/refunds','退款申请'],['/admin/inventory','库存管理'],['/admin/customers','客户资料']]:[])]
 const path=location.pathname
 function links(entries:string[][]){return entries.map(([href,label])=><a key={href} className={path===href?'active':''} href={href} aria-current={path===href?'page':undefined}><svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={navigationIcons[href]}/></svg><span>{label}</span></a>)}
 return <div className={`admin-body${sidebarCollapsed?' admin-body-collapsed':''}`}>
  <aside id="merchant-sidebar" className="admin-nav" inert={sidebarCollapsed} aria-hidden={sidebarCollapsed||undefined}>
   <div className="admin-nav-inner">
    <div className="admin-nav-heading">
     <span className="eyebrow">商家工作台</span>
     <button ref={collapseButton} type="button" className="admin-sidebar-toggle" aria-label="收起侧栏" title="收起侧栏" aria-controls="merchant-sidebar" aria-expanded={!sidebarCollapsed} onClick={toggleSidebar}>
      <SidebarIcon collapsed={false}/>
     </button>
    </div>
    <nav aria-label="商家工作台导航">{links(main)}{role==='admin'&&links([['/admin/settings','店铺与账号']])}<details className="admin-nav-tools" open={tools.some(([href])=>href===path)||undefined}><summary>运营与诊断</summary>{links(tools)}</details></nav>
   </div>
  </aside>
  <main className="admin-main">
   {sidebarCollapsed&&<div className="admin-sidebar-restore"><button ref={expandButton} type="button" className="admin-sidebar-toggle" aria-controls="merchant-sidebar" aria-expanded={false} onClick={toggleSidebar}><SidebarIcon collapsed/>展开侧栏</button></div>}
   {actions?<header className="admin-page-header"><h1>{title}</h1>{actions}</header>:<h1>{title}</h1>}
   {children}
  </main>
 </div>
}

function SidebarIcon({collapsed}:{collapsed:boolean}){
 return <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
  <rect x="1.75" y="2.75" width="12.5" height="10.5" rx="1.75"/>
  <path d="M5.5 3v10"/>
  <path d={collapsed?'m8.75 6 2 2-2 2':'m10.75 6-2 2 2 2'}/>
 </svg>
}
