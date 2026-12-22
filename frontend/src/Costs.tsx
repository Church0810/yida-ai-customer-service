import {useEffect,useState} from 'react'
import {Alert,Button,Card} from 'antd'
import {api,errorText} from './api'
type Usage={calls:number;by_mode:Record<string,number>;mock_calls_excluded:number;demo_calls_excluded:number;estimate_cny:string|null;known_estimate_cny:string;unknown_cost_calls:number}
type Report={conversations:{conversation_id:string;calls:number;seconds:number;image_count:number;tokens:number;models:Record<string,number>;entries:{execution:string}[]}[];today:Usage;month:Usage;billing_status:string;notice:string;rates_configured:Record<string,boolean>}
export function Costs(){
 const [r,setR]=useState<Report>(),[error,setError]=useState('')
 async function load(){try{setR(await api<Report>('/admin/costs'));setError('')}catch(e){setError(errorText(e))}}
 useEffect(()=>{void load()},[])
 return <Card title="本地调用量与费用估算">{error&&<Alert type="error" title={error}/>}<Button onClick={()=>void load()}>刷新费用估算</Button>{r&&<><Alert type="warning" title="费用结算未核对" description={r.notice}/>{([['today','本日'],['month','本月']] as const).map(([key,title])=><section key={key}><h3>{title}（北京时间）</h3><p>经营调用 {r[key].calls} 次 · 文字 {r[key].by_mode.text??0} / 识图 {r[key].by_mode.vision??0}</p><p>估算人民币：{r[key].estimate_cny===null?'暂无完整估算':r[key].estimate_cny+' 元'} · 未知费用调用 {r[key].unknown_cost_calls} 次</p><p className="muted">替身排除 {r[key].mock_calls_excluded} 次；演示排除 {r[key].demo_calls_excluded} 次。</p></section>)}<h3>本月按会话调用明细</h3>{r.conversations.map(c=><section key={c.conversation_id}><p>{c.conversation_id.slice(0,8)} · {c.calls}次 · {c.seconds.toFixed(3)}秒 · {c.tokens} token · {c.image_count}张图片</p><p>{Object.entries(c.models).map(([m,n])=>`${m} ${n}次`).join("；")}</p>{c.entries.some(e=>e.execution!=="cloud")&&<p>含工程替身，不计经营费用</p>}</section>)}<p>文字/识图单价：{Object.entries(r.rates_configured).map(([k,v])=>`${k} ${v?'已配置':'未配置'}`).join('；')}</p><p className="muted">可在服务端配置 TEXT_/VISION_INPUT_CNY_PER_MILLION 和 OUTPUT 单价；未配置时有调用仍显示未知，不代表免费。</p></>}</Card>
}
