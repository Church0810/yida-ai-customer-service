import {useEffect,useState} from 'react'
import {Alert,Table,Tag} from 'antd'
import {api,errorText} from '../api'
import {AdminLayout} from '../AdminLayout'
import type {Knowledge} from '../editors'
export default function KnowledgeReadOnly(){
 const [rows,setRows]=useState<Knowledge[]>([]),[error,setError]=useState('')
 useEffect(()=>{void api<Knowledge[]>('/admin/knowledge').then(setRows).catch(e=>setError(errorText(e)))},[])
 return <AdminLayout title="知识查阅">{error&&<Alert type="error" title={error}/>}<p>坐席可查阅知识；编辑与发布由管理员完成。</p><Table rowKey="id" dataSource={rows} expandable={{expandedRowRender:k=><><p>{k.body}</p><p>{k.source}</p></>}} columns={[{title:'标题',dataIndex:'title'},{title:'类型',dataIndex:'kind'},{title:'状态',render:(_,k:Knowledge)=><Tag>{k.status}</Tag>},{title:'在线版本',dataIndex:'online_version'}]}/></AdminLayout>
}
