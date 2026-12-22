import {useEffect,useState} from 'react'
import {api,errorText} from './api'
type Coverage={version:number;coverage_percent:number;covered_points:number;total_points:number;uncovered_regions:{height_cm:number[];weight_kg:number[]}[];requires_other_measurements:string[]}
export function SizeRuleCoverage({productId,version}:{productId:string;version:number}){
 const [report,setReport]=useState<Coverage>(),[error,setError]=useState('')
 useEffect(()=>{let active=true;setReport(undefined);setError('');if(productId)void api<Coverage>(`/admin/products/${productId}/size-rule-coverage`).then(value=>{if(active)setReport(value)}).catch(e=>{if(active)setError(errorText(e))});return()=>{active=false}},[productId,version])
 return <section aria-label="尺码规则覆盖"><h3>尺码规则覆盖</h3>{!productId?<p>保存商品后可查看规则覆盖。</p>:error?<p role="alert">{error}</p>:!report?<p role="status">正在读取已保存规则…</p>:<><p>已保存 v{report.version} 规则未覆盖 {report.uncovered_regions.length} 个体型采样区间；覆盖率 {report.coverage_percent}%（{report.covered_points}/{report.total_points}）。</p><details><summary>查看未覆盖采样区间</summary>{report.uncovered_regions.map((region,i)=><p key={i}>身高 {region.height_cm.join('–')} 厘米 / 体重 {region.weight_kg.join('–')} 公斤</p>)}</details><p className="muted">身高150–195厘米、体重40–100公斤，步长5；仅采样自检，未保存的修改不计入，不能据此直接推荐尺码。{report.requires_other_measurements.length>0&&'本款另需其他人体尺寸，不能只凭身高体重确定覆盖。'}</p></>}</section>
}
