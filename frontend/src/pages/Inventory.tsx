import {useEffect,useRef,useState} from 'react'
import {Alert,Button,Empty,InputNumber,Popover,Table} from 'antd'
import {AdminLayout} from '../AdminLayout'
import {api,errorText,type Product} from '../api'

type Stock={id:string;product_id:string;sku:string;size:string;qty:number;updated_at:string;demo:number}
type InventoryRow={sku:string;name:string;sizes:string[]}
type StockState='normal'|'low'|'empty'|'unset'
const STATE:Record<StockState,string>={normal:'正常',low:'低库存',empty:'缺货',unset:'未设置'}
function stockState(qty?:number):StockState{return qty===undefined?'unset':qty===0?'empty':qty<=2?'low':'normal'}
function StockStatus({state}:{state:StockState}){return <span className={'inventory-status inventory-status-'+state}><span className="inventory-status-dot" aria-hidden="true"/>{STATE[state]}</span>}
export default function Inventory(){
 const [stocks,setStocks]=useState<Stock[]>([]),[products,setProducts]=useState<Product[]>([]),[values,setValues]=useState<Record<string,number|null>>({}),[error,setError]=useState(''),[rowErrors,setRowErrors]=useState<Record<string,string>>({}),[notice,setNotice]=useState(''),[loaded,setLoaded]=useState(false),[loadFailed,setLoadFailed]=useState(false),[busy,setBusy]=useState(false)
 const saving=useRef(false)
 useEffect(()=>{void Promise.all([api<{inventory:Stock[]}>('/admin/inventory'),api<Product[]>('/admin/products')]).then(([inventory,items])=>{setStocks(inventory.inventory);setProducts(items);setError('')}).catch(e=>{setLoadFailed(true);setError(errorText(e))}).finally(()=>setLoaded(true))},[])
 const skus=[...new Set([...products.map(p=>p.sku),...stocks.map(s=>s.sku)])].sort((a,b)=>a.localeCompare(b,'zh-CN',{numeric:true}))
 const rows:InventoryRow[]=skus.map(sku=>{const product=products.find(p=>p.sku===sku);return {sku,name:product?.name??'商品名称未提供',sizes:[...new Set([...(product?.size_rows.map(row=>row.size)??[]),...stocks.filter(s=>s.sku===sku).map(s=>s.size)])]}})
 const sizeColumns=Array.from({length:Math.max(0,...rows.map(row=>row.sizes.length))},(_,i)=>[...new Set(rows.map(row=>row.sizes[i]).filter(Boolean))].join(' / '))
 const low=stocks.filter(s=>s.qty>0&&s.qty<=2),empty=stocks.filter(s=>s.qty===0)
 const keyFor=(sku:string,size:string)=>JSON.stringify([sku,size])
 function rowState(row:InventoryRow):StockState{const states=row.sizes.map(size=>stockState(stocks.find(s=>s.sku===row.sku&&s.size===size)?.qty));return states.includes('empty')?'empty':!states.length||states.includes('unset')?'unset':states.includes('low')?'low':'normal'}
 function changed(row:InventoryRow){return row.sizes.some(size=>{const key=keyFor(row.sku,size),stock=stocks.find(s=>s.sku===row.sku&&s.size===size);return key in values&&values[key]!==stock?.qty})}
 async function save(row:InventoryRow,onlySize?:string){
  if(saving.current)return
  const rowError=(message:string)=>{setNotice('');setRowErrors(previous=>({...previous,[row.sku]:message}))}
  const edits=(onlySize?[onlySize]:row.sizes).map(size=>({size,key:keyFor(row.sku,size),stock:stocks.find(s=>s.sku===row.sku&&s.size===size)})).filter(({key,stock})=>key in values&&values[key]!==stock?.qty)
  if(!edits.length)return
  if(edits.some(({key})=>values[key]===null||!Number.isInteger(values[key])||Number(values[key])<0||Number(values[key])>1000000)){rowError('请输入 0–1000000 之间的整数库存。');return}
  if(edits.some(({stock})=>!stock)){rowError('该规格未设置库存记录，暂无法保存，输入已保留，请联系管理员。');return}
  saving.current=true;setBusy(true);setNotice('');let saved=0
  try{
   for(const {stock,key} of edits){if(!stock)continue;const result=await api<{qty:number;updated_at:string}>('/admin/inventory/'+stock.id,{qty:values[key],expected_updated_at:stock.updated_at},'PUT');setStocks(previous=>previous.map(s=>s.id===stock.id?{...s,qty:result.qty,updated_at:result.updated_at}:s));setValues(previous=>{const next={...previous};delete next[key];return next});saved++}
   setNotice('库存已更新并记录审计。');setRowErrors(previous=>{const next={...previous};delete next[row.sku];return next})
  }catch(e){rowError((saved?'本行已保存 '+saved+' 个规格，其余修改未保存。':'')+errorText(e))}finally{saving.current=false;setBusy(false)}
 }
 function cell(row:InventoryRow,index:number){
  const size=row.sizes[index];if(!size)return <span className="inventory-na">不适用</span>
  const stock=stocks.find(s=>s.sku===row.sku&&s.size===size),key=keyFor(row.sku,size),dirty=key in values&&values[key]!==stock?.qty
  return <Popover trigger="click" placement="bottom" rootClassName="inventory-editor" content={<div className="inventory-editor-content"><label htmlFor={'inventory-'+encodeURIComponent(key)}>{row.sku} · {size}</label><div className="inventory-editor-controls"><InputNumber id={'inventory-'+encodeURIComponent(key)} aria-label={`库存 ${row.sku} ${size}`} placeholder="未设置" min={0} max={1000000} precision={0} value={key in values?values[key]:stock?.qty??null} disabled={busy} onChange={value=>setValues(previous=>({...previous,[key]:value}))}/><Button type="primary" aria-label={`保存库存 ${row.sku} ${size}`} disabled={busy||!dirty||!stock} onClick={()=>void save(row,size)}>保存</Button></div>{!stock&&<p className="inventory-editor-note">未设置库存记录，暂不能保存，请联系管理员。</p>}{rowErrors[row.sku]&&<p className="inventory-editor-error" role="alert">{rowErrors[row.sku]}</p>}</div>}><button className="inventory-cell" type="button" aria-label={`编辑库存 ${row.sku} ${size}`} disabled={busy}>{stock&&<span className="inventory-qty">{stock.qty}</span>}<StockStatus state={stockState(stock?.qty)}/>{dirty&&<span className="inventory-unsaved" title="有未保存修改" aria-label="有未保存修改">*</span>}</button></Popover>
 }
 return <AdminLayout title="库存管理"><div className="inventory-page">
  <p className="inventory-scope">口径：单个尺码 1–2 件为低库存，0 件为缺货；款行状态取该款最差尺码。此口径只用于页面提示，不改变任何库存数值。</p>
  {error&&<Alert role="alert" type="error" title={error}/>}<header className="inventory-heading"><div className="inventory-overview" aria-label="库存概览"><span className="inventory-pill">低库存规格 <strong>{loaded&&!loadFailed?low.length:'—'}</strong></span><span className="inventory-pill">缺货规格 <strong>{loaded&&!loadFailed?empty.length:'—'}</strong></span><span className="inventory-pill">缺货合计 <strong>{loaded&&!loadFailed?empty.reduce((sum,s)=>sum+s.qty,0):'—'}</strong> 件</span></div><p className="inventory-demo" role="status"><svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden="true"><path d="m8 1.5 5.5 2v4c0 3.5-5.5 7-5.5 7s-5.5-3.5-5.5-7v-4Z"/><path d="m5.5 8 1.5 1.5 3-3"/></svg>全部为演示数据</p></header>
  {notice&&<p className="inventory-notice" role="status">{notice}</p>}
  <section className="table-card inventory-table-card" aria-label="款号尺码库存矩阵"><header className="inventory-table-heading"><h2>款号 × 尺码</h2><span>点击尺码格编辑，保存后更新件数</span></header><Table className="inventory-table" tableLayout="fixed" rowKey="sku" dataSource={rows} loading={!loaded} pagination={false} locale={{emptyText:<div className="inventory-empty"><Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={error?'库存数据暂不可用':'暂无商品与库存记录'}/></div>}} columns={[{title:'款号',dataIndex:'sku',width:120,className:'inventory-sku'},{title:'商品名',dataIndex:'name',render:(_,row:InventoryRow)=><>{row.name}{rowErrors[row.sku]&&<p className="inventory-row-error" role="alert">{rowErrors[row.sku]}</p>}</>},...sizeColumns.map((size,index)=>({title:size,width:100,render:(_:unknown,row:InventoryRow)=>cell(row,index)})),{title:'款状态',width:120,render:(_,row:InventoryRow)=><StockStatus state={rowState(row)}/>},{title:'操作',width:120,render:(_,row:InventoryRow)=><Button className="inventory-save" type="primary" aria-label={`保存库存 ${row.sku}`} disabled={busy||!changed(row)} onClick={()=>void save(row)}>保存</Button>}]}/></section>
  <div className="inventory-footnote"><p>精确数字仅供管理端，访客只看到库存区间。件数为演示数据，不代表可售或可发货。</p><p>概览、尺码格件数及款状态均按已保存数据计算；未设置不按 0 件计入，未保存输入不计入。缺货合计为缺货规格现有件数之和，不代表补货需求。</p></div>
 </div></AdminLayout>
}
