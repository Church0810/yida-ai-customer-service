import {Button,Image,Popconfirm} from 'antd'
import {useState} from 'react'
import type {Product} from './api'
import {productDisplayName} from './display'

export function CatalogueImage({product,conversationId}:{product:Product;conversationId?:string}){
 const [failed,setFailed]=useState<string[]>([])
 const main=product.images?.find(image=>image.primary)??product.images?.[0]
 // Legacy placeholders print the SKU on the picture. Never use them in buyer views.
 const image=main?.kind==='placeholder'?undefined:main
 const base=`/api/products/${encodeURIComponent(product.id)}/images/`
 const query=`?conversation_id=${encodeURIComponent(conversationId??'')}`
 const actualSrc=image?base+encodeURIComponent(image.id)+query:undefined
 const demoSrc=/^YD-00[1-6]$/.test(product.sku)?base+'demo'+query:undefined
 const useActual=!!actualSrc&&!failed.includes(actualSrc)
 const src=conversationId?(useActual?actualSrc:demoSrc&&!failed.includes(demoSrc)?demoSrc:undefined):undefined
 const illustrated=!!src&&(!useActual||/非实拍|示意图|占位/.test(image?.alt??''))
 if(!src)return <div className="catalogue-image catalogue-empty" role="img" aria-label={`${productDisplayName(product)}暂无商品图`}>
  <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.4"><rect x="3" y="3" width="18" height="18" rx="3"/><circle cx="9" cy="9" r="1.5"/><path d="m3 17 5-5 4 4 3-3 6 6"/></svg>
  <span>暂无图片</span>
 </div>
 return <div className="catalogue-image"><Image key={src} src={src} alt={`${productDisplayName(product)}${illustrated?'示意图（非实拍）':'商品图'}`} width="100%" onError={()=>setFailed(old=>old.includes(src)?old:[...old,src])}/>
  {illustrated&&<span className="catalogue-image-note">示意图 · 非实拍</span>}
 </div>
}

export function ProductCatalogue({products,conversationId,busy,confirm,onConsult}:{
 products:Product[];conversationId?:string;busy:boolean;confirm:boolean;onConsult:(product:Product)=>void
}){
 const active=products.filter(product=>product.active)
 if(!active.length)return null
 return <section aria-label="在售商品" className="product-catalogue"><h3>在售商品</h3>
 <div className="catalogue-list">{active.map(product=><article className="catalogue-card" data-testid={'product-card-'+product.sku} key={product.id}>
  <CatalogueImage product={product} conversationId={conversationId}/>
  <div className="catalogue-copy"><strong>{productDisplayName(product)}</strong><span className="muted">{product.category}</span>
   <Popconfirm title="将新建会话，是否放弃当前未发送内容？" disabled={!confirm||busy} onConfirm={()=>onConsult(product)}>
    <Button size="small" disabled={busy||!conversationId} onClick={()=>{if(!confirm)onConsult(product)}}>咨询这款</Button>
   </Popconfirm>
  </div>
 </article>)}</div>
 </section>
}
