import {useState} from 'react'
import {Alert,Button,Image,Tag} from 'antd'
import {api,errorText,type ProductImage} from './api'

export function ProductImagesEditor({images,onChange}:{images:ProductImage[];onChange:(images:ProductImage[])=>void}){
 const [busy,setBusy]=useState(false),[error,setError]=useState('')
 async function upload(file?:File){
  if(!file||busy)return
  if(images.length>=5){setError('最多5张商品图');return}
  setBusy(true);setError('')
  try{
   const data=new FormData();data.append('file',file)
   const image=await api<ProductImage>('/admin/product-images',data)
   onChange([...images,{...image,primary:images.length===0}])
  }catch(e){setError(errorText(e))}finally{setBusy(false)}
 }
 return <section aria-label="商品图片维护"><h3>商品图片</h3><p className="muted">最多5张，主图1张；建议1:1且至少800×800，每张不超过2MB。原图私有保存，预览最长边1280。</p>
 {error&&<Alert type="error" title={error}/>}
 <div className="product-image-editor">{images.map(image=><div key={image.id}>
  <Image src={'/api/admin/product-images/'+image.id} alt={image.alt} width={110}/>
  {image.kind==='placeholder'&&<Tag>占位示意图</Tag>}
  <Button disabled={busy} size="small" onClick={()=>onChange(images.map(i=>({...i,primary:i.id===image.id})))}>{image.primary?'当前主图':'设为主图'}</Button>
  <Button disabled={busy} size="small" onClick={()=>{const rest=images.filter(i=>i.id!==image.id);onChange(rest.map((i,n)=>({...i,primary:image.primary?n===0:i.primary})))}}>移除</Button>
 </div>)}</div>
 <input aria-label="上传商品图" type="file" accept="image/png,image/jpeg,image/webp" disabled={busy||images.length>=5} onChange={event=>{void upload(event.target.files?.[0]);event.target.value=''}}/>
 {busy&&<p role="status">正在上传，完成后请保存商品。</p>}
 </section>
}
