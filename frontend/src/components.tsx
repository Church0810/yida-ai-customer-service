import {WearerFacts} from './WearerFacts'
import {CatalogueImage} from './ProductCatalogue'
import {useEffect,useState} from 'react'
import {Button,Card,Collapse,Drawer,Empty,Tag} from 'antd'
import {api,errorText,type Citation,type Decision,type Product,type Result,type Item} from './api'
import {compactQuestions,itemAnswerDisplay,productDisplayName,splitPolicy} from './display'
import {measurementLabel} from './measurementLabels'
export function CapabilitySummary(){
 const [states,setStates]=useState<Record<string,{state:string;reason:string}>>(),[error,setError]=useState('')
 const load=()=>api<Record<string,{state:string;reason:string}>>('/capabilities').then(s=>{setStates(s);setError('')}).catch(e=>setError(errorText(e)))
 useEffect(()=>{void load()},[])
 const notices=Object.entries({text:'暂用基础回复，复杂问题可申请人工协助',vision:'识图暂不可用，可先用文字描述',semantic_search:'资料查询暂不可用，可稍后重试或申请人工协助'})
  .filter(([key])=>['disabled','not_configured','error'].includes(states?.[key]?.state??''))
  .map(([,notice])=>notice)
 if(!error&&!notices.length)return null
 return <footer className="capabilities" aria-label="服务能力状态" role="status">{error?<span role="alert">暂时无法确认服务状态，请稍后重试 <Button size="small" onClick={()=>void load()}>重试</Button></span>:notices.join('；')}</footer>
}
export function Sources({citations,executionMode}:{citations:Citation[];executionMode?:string}){
 const [open,setOpen]=useState(false)
 if(!citations.length&&!executionMode)return null
 const modes:Record<string,string>={rules:'规则答复',cloud:'模型辅助答复',offline_mock:'工程替身（非真实AI）'}
 return <><Button size="small" onClick={()=>setOpen(true)}>查看依据{citations.length?`（${citations.length}）`:''}</Button><Drawer title="本次回答依据" open={open} onClose={()=>setOpen(false)} size={440}>{executionMode&&<p>执行方式：{modes[executionMode]??executionMode}</p>}{citations.map(c=><section className="source" key={`${c.knowledge_id}-${c.version}`}><h3>{c.title}</h3><Tag>版本 {c.version}</Tag><p className="muted">{c.source} · 生效 {new Date(c.effective_at).toLocaleString('zh-CN')}</p><blockquote>{c.excerpt}</blockquote></section>)}</Drawer></>
}
export function ProductInfo({product,item,disclaimer=true,conversationId,onAskPolicy}:{product?:Product;item?:Item;disclaimer?:boolean;conversationId?:string;onAskPolicy?:()=>void}){
 if(!product)return <Empty description="选择咨询项后查看商品资料"/>
 const care=Object.entries(product.attributes).filter(([key])=>/洗护|护理|保养|care/i.test(key))
 return <div className="product-info">
  <div className="product-title"><div><h2>{productDisplayName(product)}</h2><p className="muted">{product.category}</p></div></div>
  <div className="product-hero"><CatalogueImage key={product.id} product={product} conversationId={conversationId}/></div>
  <div className="product-attributes">{Object.entries(product.attributes).filter(([key])=>!(/洗护|护理|保养|care/i.test(key))).map(([key,value])=><span className="product-attribute" key={key}>{key} · {value}</span>)}</div>
  {care.length>0&&<section className="product-care"><h3>护理说明</h3>{care.map(([key,value])=><p key={key}>{value}</p>)}</section>}
  <section className="product-size"><div className="product-section-heading"><h3>尺码参考</h3><span>单位：厘米</span></div><p className="muted">{product.measurement_type==='garment'?'成衣尺寸':'人体尺寸'} · {product.circumference==='half'?'半围':product.circumference==='full'?'全围':'非围度'}</p><div className="table-scroll"><table><thead><tr><th>尺码</th><th>测量数据</th></tr></thead><tbody>{product.size_rows.map(r=><tr key={r.size}><td>{r.size}</td><td><span className="size-measurements">{Object.entries(r.measurements).map(([k,v])=><span className="size-measurement" key={k}>{measurementLabel(k,product.category)} {v}</span>)}</span></td></tr>)}</tbody></table></div></section>
  <WearerFacts item={item} product={product}/>
  {onAskPolicy&&<button className="product-policy-link" type="button" onClick={onAskPolicy}>咨询退换政策 <span aria-hidden="true">→</span></button>}
  {disclaimer&&<p className="product-disclaimer">平铺对照同类合身衣物测量。只有已审核的人体规则可用于推荐；建议仅供参考，不能保证合身。</p>}
 </div>
}
const STATUS:Record<string,string>={answered:'已答复',need_info:'待补充',human_review:'待人工核实',failed:'服务异常',eligible:'符合条件',ineligible:'不符合当前条件'}
export function AnswerBody({body}:{body:string}){
 const text=body.split('\n').map(line=>line.trim()).filter(Boolean).join('\n')
 return text?<p className="preserve">{text}</p>:null
}
export function AnswerQuestions({body,questions}:{body:string;questions?:string[]}){
 const list=compactQuestions(questions,body)
 return list.length?<p className="question">{list.join('　')}</p>:null
}
export function ResultCard({result,product,executionMode,title}:{result:Result;product?:Product;executionMode?:string;title?:string}){
 if(!result.body.trim()&&!result.questions?.length&&!result.citations?.length&&!result.size_recommendations?.length&&!result.exchange&&!result.return_goods&&!result.observations?.length&&!result.video_defects?.length)return null
 const hasSizeConclusion=/码/.test(result.body)&&result.size_recommendations?.every(size=>result.body.includes(size))
 const [body,policy]=splitPolicy(result.body)
 const {body:main,questions}=itemAnswerDisplay({body,questions:result.questions},product)
 const decisions:readonly [string,Decision][]=[result.exchange?['换货',result.exchange]:null,result.return_goods?['退货',result.return_goods]:null].filter((entry):entry is [string,Decision]=>!!entry)
 const pending=decisions.filter(([,value])=>!main.includes(value.reason))
 const details=decisions.flatMap(([label,value])=>value.checks.filter(c=>c.explanation.trim()&&!main.includes(c.explanation)).map(c=>label+' · '+c.explanation))
 return <Card size="small" className="result-card" title={title??productDisplayName(product)} extra={<Tag>{STATUS[result.status]??result.status}</Tag>}>
  <AnswerBody body={main}/>
  {!hasSizeConclusion&&result.size_recommendations?.length>0&&<Tag color="success">参考尺码 {result.size_recommendations.join(' / ')}</Tag>}
  {decisions.length>0&&<section className="decision decision-compact">
   <div className="decision-head">{decisions.map(([label,value])=><span className="decision-item" key={label}><strong>{label}</strong><Tag>{STATUS[value.status]??value.status}</Tag></span>)}</div>
   {pending.length>0&&<p className="muted">{pending.map(([label,value])=>label+'：'+value.reason).join(' ')}</p>}
   {details.length>0&&<Collapse size="small" ghost items={[{key:'checks',label:'判定明细',children:<ul className="decision-checks">{details.map((line,index)=><li key={index}>{line}</li>)}</ul>}]}/>}
  </section>}
  {!!result.video_defects?.length&&<p>视频合并可见现象（{result.video_defects.length}处，同一位置同类现象不重复计数）：{result.video_defects.map(d=>`${d.finding==='damage'?'破损':'污渍'} · ${d.location}（${d.timestamps.map(t=>t.toFixed(2)+'秒').join('、')}）`).join('；')}</p>}
  {result.observations?.map((o,i)=><div key={i} className="observation"><strong>{o.timestamp_seconds!=null?`视频第 ${o.timestamp_seconds.toFixed(2)} 秒`:'本次图片观察'}</strong><AnswerBody body={[o.location,o.description].filter(Boolean).join(' ')}/></div>)}
  <AnswerQuestions body={main} questions={questions}/>
  {policy&&<Collapse size="small" ghost items={[{key:'policy',label:'相关依据原文',children:<AnswerBody body={policy}/>}]}/>}
  <Sources citations={result.citations??[]} executionMode={executionMode}/>
 </Card>
}
export function PagePlaceholder({title}:{title:string}){return <main className="page-padding"><h1>{title}</h1><Empty description="页面骨架已就绪，业务交互将在下一对应步骤实现。"/></main>}

