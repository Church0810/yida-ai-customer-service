import type {Item,Product} from './api'
import {subjectLabel} from './display'
const LABELS:Record<string,string>={height_cm:'身高',weight_kg:'体重',chest_cm:'胸围',waist_cm:'腰围',hip_cm:'臀围',preference:'偏好'}
const PREFERENCES:Record<string,string>={fitted:'合身',relaxed:'宽松'}
export function WearerFacts({item,product}:{item?:Item;product:Product}){
 if(!item)return null
 const recorded=Object.entries(LABELS).flatMap(([field,label])=>{const fact=item.facts[field];if(!fact||fact.value===null||fact.conflict)return [];return [label+' '+(field==='preference'?PREFERENCES[String(fact.value)]??String(fact.value):String(fact.value)+(field==='weight_kg'?'公斤':'厘米'))]})
 const required=[...new Set(product.size_rules.flatMap(rule=>Object.keys(rule.ranges)))]
 const missing=required.filter(field=>!item.facts[field]||item.facts[field].value===null||item.facts[field].conflict).map(field=>LABELS[field]??field)
 const conflicts=Object.keys(LABELS).filter(field=>item.facts[field]?.conflict).map(field=>LABELS[field])
 return <section aria-label="已记录的穿着者信息"><h3>穿着者信息</h3><p>穿着者：{subjectLabel(item.subject_id)}</p><p>{recorded.length?'已记录：'+recorded.join(' · '):'尚未记录人体尺寸'}</p>{conflicts.length>0&&<p role="status">待确认：{conflicts.join('、')}</p>}{missing.length>0&&<p>待补充或确认：{missing.join('、')}</p>}</section>
}
