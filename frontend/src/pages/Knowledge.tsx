import {KnowledgeTools} from '../KnowledgeTools'
import {KnowledgeSlices} from '../KnowledgeSlices'
import {useEffect,useState} from 'react'
import {Alert,Button,Drawer,Empty,Input,Popconfirm,Select,Table,Tabs,Tooltip} from 'antd'
import {api,errorText,type Product} from '../api'
import {AdminLayout} from '../AdminLayout'
import {ProductEditor,KnowledgeEditor,newProduct,newKnowledge,type Knowledge} from '../editors'
import {TestPanel} from '../TestPanel'
type ImportTask={id:string;counts:Record<string,number>;rows:{row_number:number;status:string;operation:string;error:string;draft?:{title:string}}[];result?:{new:number;updated:number;skipped:number;failed:number}}
const KIND_LABELS:Record<string,string>={faq:'常见问答',material:'商品资料',policy:'售后政策',script:'专业话术'}
const STATE_LABELS:Record<string,string>={published:'已发布',draft:'草稿',disabled:'已停用',scheduled:'待生效',preparing:'发布准备中',ready:'索引就绪',failed:'发布失败',cancelled:'已取消'}
function KnowledgeStatus({state,label}:{state?:string;label?:string}){
 const tone=state&&['published','ready','active'].includes(state)?'ok':state==='draft'?'draft':state&&['disabled','cancelled','inactive'].includes(state)?'off':state==='failed'?'fail':state&&['scheduled','preparing','changes'].includes(state)?'warn':'neutral'
 return <span className={'knowledge-status knowledge-status-'+tone}><svg width="12" height="12" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><circle cx="8" cy="8" r="6"/>{tone==='ok'?<path d="m5 8 2 2 4-4"/>:tone==='off'?<path d="m4 12 8-8"/>:tone==='fail'?<path d="m6 6 4 4m0-4-4 4"/>:tone==='warn'?<path d="M8 4.5V8l2 1.5"/>:<path d="M5.5 8h5"/>}</svg>{label??(state?STATE_LABELS[state]??state:'暂无')}</span>
}
export default function KnowledgePage(){
 const [products,setProducts]=useState<Product[]>([]),[knowledge,setKnowledge]=useState<Knowledge[]>([]),[p,setP]=useState<Product>(),[k,setK]=useState<Knowledge>(),[error,setError]=useState(''),[notice,setNotice]=useState(''),[busy,setBusy]=useState(false),[filter,setFilter]=useState<string>(),[query,setQuery]=useState(''),[task,setTask]=useState<ImportTask>(),[rows,setRows]=useState<number[]>([])
 const load=async()=>{setProducts(await api<Product[]>('/admin/products'));setKnowledge(await api<Knowledge[]>('/admin/knowledge'))}
 useEffect(()=>{void load().catch(e=>setError(errorText(e)))},[])
 async function action(fn:()=>Promise<unknown>){setBusy(true);setError('');try{await fn();await load()}catch(e){setError(errorText(e))}finally{setBusy(false)}}
 async function saveProduct(){if(!p)return;const {id,version,...body}=p;await api('/admin/products'+(id?'/'+id:''),body,id?'PUT':'POST',id?{'If-Match':String(version)}:undefined);setP(undefined);setNotice('商品、尺码表和审核规则已同版本保存。')}
 async function saveKnowledge(){if(!k)return;const {id,draft_version,online_version,status,publication_state,has_unpublished_changes,...body}=k;await api('/admin/knowledge'+(id?'/'+id:''),body,id?'PUT':'POST',id?{'If-Match':String(draft_version)}:undefined);setK(undefined);setNotice('草稿已保存，在线版本尚未改变。')}
 return <AdminLayout title="知识配置"><div className="knowledge-page">
  <div className="page-heading"><h1>知识配置</h1><span className="knowledge-summary">{products.length||knowledge.length?'共 '+products.length+' 款商品 · '+knowledge.length+' 条知识':'暂无'}</span></div>
  {error&&<Alert role="alert" type="error" title={error}/>}{notice&&<div role="status" className="knowledge-notice">{notice}</div>}
  <Tabs className="knowledge-tabs" items={[
   {key:'products',label:'商品与尺码',children:<div className="table-card">
    <div className="knowledge-toolbar"><span className="knowledge-summary">{products.length?'共 '+products.length+' 款商品':'暂无'}</span><Button type="primary" onClick={()=>setP(newProduct())}>新增商品</Button></div>
    <Table rowKey="id" dataSource={products} pagination={{pageSize:6,showSizeChanger:false}} scroll={{x:920}} columns={[
     {title:'商品',dataIndex:'name',width:240,render:(name:string)=><strong className="knowledge-title">{name}</strong>},
     {title:'款号',dataIndex:'sku',width:140,className:'knowledge-sku'},
     {title:'尺码依据',render:(_,p:Product)=><KnowledgeStatus state={p.size_rules.length?'ready':undefined} label={p.size_rules.length?'有审核规则':'仅可展示尺码表'}/>},
     {title:'状态',width:120,render:(_,p:Product)=><KnowledgeStatus state={p.active?'active':'inactive'} label={p.active?'上架':'下架'}/>},
     {title:'版本',width:100,align:'right',className:'knowledge-number',render:(_,p:Product)=>'v'+p.version},
     {title:'操作',width:160,render:(_,p:Product)=><Button onClick={()=>setP(structuredClone(p))}>编辑商品</Button>},
    ]}/>
   </div>},
   {key:'knowledge',label:'知识与话术',children:<div className="table-card">
    <div className="knowledge-toolbar"><div className="knowledge-filters"><Select aria-label="类型筛选" allowClear placeholder="全部类型" value={filter} onChange={setFilter} options={['faq','material','policy','script'].map(value=>({value,label:KIND_LABELS[value]}))}/><Input aria-label="搜索知识" placeholder="搜索标题" value={query} onChange={e=>setQuery(e.target.value)}/></div><Button type="primary" onClick={()=>setK(newKnowledge())}>新增知识</Button></div>
    <Table rowKey="id" dataSource={knowledge.filter(k=>(!filter||k.kind===filter)&&k.title.includes(query))} locale={{emptyText:<Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无知识条目"/>}} scroll={{x:1040}} pagination={{pageSize:6,showSizeChanger:false}} columns={[
     {title:'标题',width:240,render:(_,k:Knowledge)=><strong className="knowledge-title">{k.title}</strong>},
     {title:'类型',width:120,render:(_,k:Knowledge)=>KIND_LABELS[k.kind]??k.kind},
     {title:'在线版本',width:100,align:'right',className:'knowledge-number',render:(_,k:Knowledge)=>k.online_version?'v'+k.online_version:'无'},
     {title:'草稿版本',width:100,align:'right',className:'knowledge-number',render:(_,k:Knowledge)=>k.draft_version?'v'+k.draft_version:'暂无'},
     {title:'状态',width:120,render:(_,k:Knowledge)=><Tooltip trigger={['hover','focus']} title={<><div>版本变更：{k.has_unpublished_changes?'待发布变更':'无待发布变更'}</div><div>发布进度：{k.publication_state?STATE_LABELS[k.publication_state]??k.publication_state:'暂无'}</div></>}><span tabIndex={0} aria-label="查看版本变更与发布进度"><KnowledgeStatus state={k.status}/></span></Tooltip>},
     {title:'操作',width:260,render:(_,k:Knowledge)=><div className="knowledge-actions"><Button onClick={()=>setK(structuredClone(k))}>编辑知识</Button><Popconfirm title="确认范围、条件和原文后发布此版本？索引就绪才生效。" onConfirm={()=>void action(async()=>{const r=await api<{status:string}>(`/admin/knowledge/${k.id}/publish`,{});setNotice('发布状态：'+r.status)})}><Button aria-label="发布" disabled={busy}>发布</Button></Popconfirm><Popconfirm title="停用后新回答不再使用此知识，历史引用保留。" onConfirm={()=>void action(()=>api(`/admin/knowledge/${k.id}/disable`,{}))}><Button disabled={busy||k.status==='disabled'}>停用</Button></Popconfirm></div>},
    ]}/>
   </div>},
   {key:'import',label:'Excel 导入',children:<div className="stack knowledge-import"><Alert type="info" title="固定 .xlsx 模板 · 最多5MiB / 1000行" description="请先在商品与尺码页上架商品，再按SKU导入知识。unknown_product_sku表示该款号尚不存在，请先建商品。只写入草稿，不自动发布；必须全行有效且无冲突才可整批确认。尺码在商品标签页维护。"/><div className="knowledge-import-upload"><a href="/api/admin/imports/template">下载模板</a><input aria-label="导入知识Excel" type="file" accept=".xlsx" onChange={async e=>{const f=e.target.files?.[0];if(!f)return;if(f.size>5*1024*1024){setError('文件超过5MiB');return}const data=new FormData();data.append('file',f);await action(async()=>{const t=await api<ImportTask>('/admin/imports',data);setTask(t);setRows(t.rows.filter(r=>r.status==='valid').map(r=>r.row_number))});e.target.value=''}}/></div>{task&&<><div className="table-card"><div className="knowledge-toolbar"><span>有效 {task.counts.valid} / 错误 {task.counts.error} / 未决冲突 {task.counts.conflict}</span></div><Table rowKey="row_number" dataSource={task.rows} pagination={{pageSize:8,showSizeChanger:false}} scroll={{x:800}} rowSelection={{selectedRowKeys:rows,onChange:keys=>setRows(keys.map(Number)),getCheckboxProps:r=>({disabled:r.status!=='valid'||!!task.result})}} columns={[{title:'原行号',dataIndex:'row_number',align:'right',className:'knowledge-number',width:100},{title:'标题',width:240,render:(_,r)=>r.draft?.title??'—'},{title:'状态',dataIndex:'status'},{title:'新增 / 更新',dataIndex:'operation'},{title:'原因',dataIndex:'error'}]}/></div><div className="inline"><Button disabled={busy||!rows.length||!!task.result||task.counts.error>0||task.counts.conflict>0||rows.length!==task.rows.length} onClick={()=>void action(async()=>{const result=await api<ImportTask['result']>(`/admin/imports/${task.id}/confirm`,{row_numbers:rows});setTask({...task,result});setNotice('已导入草稿，请在知识标签页审核发布。')})}>整批确认导入</Button><a href={`/api/admin/imports/${task.id}/errors`}>下载错误明细</a></div>{task.result&&<Alert type="success" title={`草稿新增${task.result.new} / 更新${task.result.updated} / 跳过${task.result.skipped} / 失败${task.result.failed}`}/>}</>}</div>},
   {key:'test',label:'测试问答',children:<TestPanel products={products}/>},
  ]}/>
  <Drawer rootClassName="knowledge-editor-drawer" title={p?.id?'编辑商品与尺码':'新增商品'} open={!!p} onClose={()=>setP(undefined)} size={680} extra={<Button aria-label="保存商品版本" type="primary" loading={busy} onClick={()=>void action(saveProduct)}>保存商品版本</Button>}>{p&&<ProductEditor value={p} onChange={setP}/>}</Drawer><Drawer rootClassName="knowledge-editor-drawer" title="知识编辑与发布预览" open={!!k} onClose={()=>setK(undefined)} size={720} extra={<Button aria-label="保存知识草稿" type="primary" loading={busy} onClick={()=>void action(saveKnowledge)}>保存草稿</Button>}>{k&&<KnowledgeEditor value={k} onChange={setK} products={products}/>}</Drawer>
  <div className="knowledge-auxiliary"><KnowledgeSlices knowledge={knowledge} onChange={load}/></div><div className="knowledge-auxiliary"><KnowledgeTools products={products} knowledge={knowledge} onChange={load}/></div>
 </div></AdminLayout>
}
