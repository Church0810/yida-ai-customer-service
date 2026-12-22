import {useEffect,useState} from 'react'
import {Alert,Button,Card,Input,Popconfirm,Select,Table} from 'antd'
import {api,errorText} from './api'

type Term={id:string;term:string;level:'BLOCK'|'WARN';category:string}
export function ModerationSettings(){
 const [rows,setRows]=useState<Term[]>([]),[term,setTerm]=useState(''),[category,setCategory]=useState(''),[level,setLevel]=useState<Term['level']>('WARN'),[error,setError]=useState(''),[busy,setBusy]=useState(false)
 async function load(){setRows(await api<Term[]>('/admin/moderation/terms'))}
 useEffect(()=>{void load().catch(e=>setError(errorText(e)))},[])
 async function act(action:()=>Promise<unknown>){setBusy(true);setError('');try{await action();await load()}catch(e){setError(errorText(e))}finally{setBusy(false)}}
 return <Card title="输入敏感词审核">{error&&<Alert role="alert" type="error" title={error}/>}<p>BLOCK 固定拒答；WARN 正常回答并标记复核；无命中 PASS。词表变更写入操作审计。</p><p className="muted">退货、退款、换货、投诉、假货、差评、维权受业务白名单保护；不会放行句中其它违规内容。图片不做敏感内容审核。</p><div className="toolbar"><Input aria-label="审核词" value={term} maxLength={80} onChange={e=>setTerm(e.target.value)} placeholder="输入审核词"/><Input aria-label="审核类别" value={category} maxLength={200} onChange={e=>setCategory(e.target.value)} placeholder="命中类别"/><Select aria-label="审核级别" value={level} onChange={setLevel} options={[{value:'BLOCK',label:'BLOCK 拒答'},{value:'WARN',label:'WARN 提醒'}]}/><Button loading={busy} disabled={!term.trim()||!category.trim()} onClick={()=>void act(async()=>{await api('/admin/moderation/terms',{term,level,category});setTerm('')})}>添加审核词</Button></div><Table rowKey="id" dataSource={rows} pagination={{pageSize:8}} columns={[{title:'词',dataIndex:'term'},{title:'级别',dataIndex:'level'},{title:'类别',dataIndex:'category'},{title:'操作',render:(_,row:Term)=><Popconfirm title="删除后对新请求立即生效，确认删除？" onConfirm={()=>void act(()=>api(`/admin/moderation/terms/${row.id}`,undefined,'DELETE'))}><Button disabled={busy} aria-label={`删除审核词${row.term}`}>删除</Button></Popconfirm>}]}/></Card>
}
