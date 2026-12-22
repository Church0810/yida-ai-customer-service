import {useEffect,useState} from 'react'
import {Alert,Card,Switch} from 'antd'
import {api,errorText} from './api'
type Controls={text_enabled:boolean;vision_enabled:boolean;cloud_calls_enabled:boolean}
export function ModelSettings(){
 const [value,setValue]=useState<Controls>(),[error,setError]=useState(''),[busy,setBusy]=useState(false)
 useEffect(()=>{void api<Controls>('/admin/model-controls').then(setValue).catch(e=>setError(errorText(e)))},[])
 async function change(key:'text_enabled'|'vision_enabled',checked:boolean){if(!value)return;setBusy(true);setError('');try{setValue(await api<Controls>('/admin/model-controls',{text_enabled:value.text_enabled,vision_enabled:value.vision_enabled,[key]:checked},'PUT'))}catch(e){setError(errorText(e))}finally{setBusy(false)}}
 return <Card title="模型开关">{error&&<Alert type="error" title={error}/>}<p>关闭时当前为规则模式；图片无法识别时请补充文字或申请人工复核。</p><p><label>文字模型 <Switch aria-label="文字模型开关" disabled={busy||!value} checked={value?.text_enabled??false} onChange={v=>void change('text_enabled',v)}/></label></p><p><label>视觉模型 <Switch aria-label="视觉模型开关" disabled={busy||!value} checked={value?.vision_enabled??false} onChange={v=>void change('vision_enabled',v)}/></label></p><p>云端总闸：{value?.cloud_calls_enabled?'已授权运行':'关闭；此处开关不会启用云端或产生调用'}</p><p className="muted">视频MP4最多20MB、30秒，最多抽3帧；抽帧观察不覆盖全片。关键帧默认保留7天，可由服务端 VIDEO_RETENTION_DAYS 配置。</p></Card>
}
