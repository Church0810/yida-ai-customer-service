import type {Product,Result} from './api'

export const BUYER_STATES:Record<string,string>={ai:'AI 接待中',waiting_human:'等待人工接入',human:'人工接待中',ended:'已结束'}

const INTERNAL_TAG=String.raw`(?:self|(?:wearer|test|item|subject|product)_[a-z0-9_-]+|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})`
const internalId=new RegExp(`^${INTERNAL_TAG}$`,'i')
const bracketedTag=String.raw`(?:（[ \t]*${INTERNAL_TAG}[ \t]*）|\([ \t]*${INTERNAL_TAG}[ \t]*\))`
const brokenTitleSuffix=String.raw`(?:（[\u200B\u2060\uFEFF\uFFFD]+）|\([\u200B\u2060\uFEFF\uFFFD]+\))`
const titleDecoration=new RegExp(String.raw`(?:[ \t]*(?:${bracketedTag}|${brokenTitleSuffix}))+(?=[ \t]*(?:[：:]|$))`,'gim')
const invalidTitleChars=/[\u0000-\u001F\u007F-\u009F\u200B\u2060\uFEFF\uFFFD]/g

export function subjectNickname(id?:string){
  const name=id?.replace(invalidTitleChars,'').trim()??''
  return internalId.test(name)?'':name
}

export function subjectLabel(id?:string){return subjectNickname(id)||'本人'}

export function productDisplayName(product?:Pick<Product,'name'|'sku'>,fallback='本款'){
  const name=(product?.name??'').replace(titleDecoration,'').replace(invalidTitleChars,'').trim()
  const prefix=product?.sku?`${product.sku} `:''
  const title=prefix&&name.startsWith(prefix)?name.slice(prefix.length).trim():name
  return title&&!internalId.test(title)&&title!==product?.sku?title:fallback
}

type ProductItem=Pick<Result,'item_id'|'product_id'>

// 只有同一视图出现同名商品时才显示序号，避免把两项材料或结论混在一起。
export function consultationItemLabel(item:ProductItem,items:readonly ProductItem[],products:readonly Product[]){
  const nameOf=(entry:ProductItem)=>productDisplayName(products.find(p=>p.id===entry.product_id))
  const name=nameOf(item), matching=items.filter(entry=>nameOf(entry)===name)
  const index=matching.findIndex(entry=>entry.item_id===item.item_id)
  return matching.length>1&&index>=0?`${name} / 第 ${index+1} 项`:name
}

export function itemAnswerDisplay(result:Pick<Result,'body'|'questions'>,product?:Product){
  const cleanLine=(line:string)=>{
    if(product?.sku&&product.name){
      const rawLabel=`${product.sku} ${product.name}`
      const label=productDisplayName(product)
      const selected=`当前选中的是 ${rawLabel}；`
      if(line.startsWith(`当前商品：${rawLabel}`))line=`当前商品：${label}`+line.slice(`当前商品：${rawLabel}`.length)
      else if(line.startsWith('您问的是'))line=line.replace(selected,`当前选中的是 ${label}；`)
    }
    return line.replace(titleDecoration,'')
  }
  const cleanText=(text:string)=>text.split('\n').map(cleanLine).join('\n')
  return {body:cleanText(result.body),questions:result.questions?.map(cleanText)}
}

// 追问去重：正文已覆盖的、同义的只保留一条
export function compactQuestions(questions:string[]|undefined,body:string){
  const seen=new Set<string>()
  return (questions??[]).map(text=>text.trim()).filter(text=>{
    if(!text||body.includes(text))return false
    const key=text.replace(/[。，、；！？\s]/g,'').replace(/^请(补充|明确|确认)/,'')
    if(seen.has(key))return false
    seen.add(key)
    return true
  })
}

// 政策原文默认收起，正文只留结论
export function splitPolicy(body:string){
  const marker='相关政策原文：'
  const at=body.indexOf(marker)
  return at<0?[body,'']:[body.slice(0,at).trim(),body.slice(at+marker.length).trim()]
}

const AFTER_SALES_NEXT_STEP='下一步：可在本会话补充材料或点击“申请人工复核”联系人工。退换仅为资格说明，尚未建立订单或办理退款；运费与时限待人工确认。'
const POLICY_LOOKUP_NOTE='政策原文检索暂不可用；以上结果依据完整有效政策目录核对。可申请人工核实。'
const REASON_QUESTION='请问您是因为尺码不合、破损、污渍，还是其他原因想退换？'
const AFTER_SALES_QUESTIONS:Record<string,string>={
  '咨询原因':REASON_QUESTION,
  '已经下水洗涤':'请问衣服是否下过水？',
  '洗标已拆':'请问洗标是否还在？',
  '吊牌状态':'请问吊牌是否完整？',
  '收货后天数':'请问您收到衣服几天了？',
  '穿着状态':'请问衣服是否穿过？',
  '保持原样':'请问衣服是否保持原样、不影响二次销售？',
}
const QUESTION_ALIASES:Record<string,string>={
  '请说明售后原因，例如尺码不合、破损或污渍':'咨询原因',
  '请确认是否已经下水洗涤':'已经下水洗涤',
  '请确认洗标是否还在（未拆）':'洗标已拆',
  '请确认吊牌是否完整':'吊牌状态',
  '请确认签收至今多少天':'收货后天数',
  '请确认是否保持原样、不影响二次销售':'保持原样',
}
const endMarks=/[。！？!?；;]+$/u
const trimEndMarks=(text:string)=>text.trim().replace(endMarks,'')

function customerQuestion(text:string){
  const plain=trimEndMarks(text)
  const field=QUESTION_ALIASES[plain]??plain.match(/^(?:请补充|还需确认|这项仍未确认：)([^。，；：]+)/)?.[1]
  return (field&&AFTER_SALES_QUESTIONS[field])||text.trim().replace('（清晰近照）','')
}

// Convert sentence boundaries while leaving decimal points and URL query separators alone.
export function oneReplySentence(parts:readonly string[]){
  const trimmed=parts.map(text=>text.trim()).filter(Boolean)
  if(!trimmed.length)return ''
  const question=/[？?]$/.test(trimmed.at(-1)!)
  const phrases=trimmed.map(trimEndMarks).filter(Boolean)
  if(!phrases.length)return ''
  const joined=phrases.join('；').replace(/[。！？]+(?![”」’』）》】）]|[。！？])|[!?]+(?=\s|$)/gu,'；')
    .replace(/\s*\n+\s*/g,'；').replace(/；+/g,'；').replace(/^；|；$/g,'')
  return joined?(joined+(question?'？':'。')):''
}

// Only rewrite known system wording; leave unfamiliar facts and decisions intact.
export function buyerAnswerText(result:Pick<Result,'body'|'questions'>&Partial<Result>,product?:Product,buyerView=false){
  const display='item_id' in result?itemAnswerDisplay(result,product):result
  const questions=(display.questions??[]).map(customerQuestion)
  const main=splitPolicy(display.body)[0].replace(AFTER_SALES_NEXT_STEP,'').replace(POLICY_LOOKUP_NOTE,'').replace(/^已发布资料原文：\s*/,'').trim()
  const renderedLines=main.split('\n').map(line=>line.trim()).filter(Boolean)
  // Historical payloads may hold an independent conclusion outside the body.
  for(const [label,decision] of [['换货',result.exchange],['退货',result.return_goods]] as const){
    if(!decision||!decision.reason||renderedLines.some(line=>line.startsWith(label+'：')))continue
    const conclusion=decision.status==='ineligible'?`不支持${label}。`:''
    renderedLines.push(`${label}：${conclusion}${decision.reason}`)
  }
  const lines:string[]=[]
  const actions=new Map<string,{labels:string[];index:number;reason:string;eligible:boolean;version?:number;guidance:string}>()
  for(const line of renderedLines){
    const prefix=line.match(/^(换货|退货)：(.+)$/)
    if(!prefix){lines.push(line.replace(/。买家此前提供：“.*”[。]?$/u,'。'));continue}
    const [,label,reason]=prefix
    if(reason==='请明确售后原因：尺码、破损、污渍或其他；暂不猜测。'){
      questions.push(REASON_QUESTION);continue
    }
    if(reason==='请补充政策核对所需信息，未知不会当作不符合。'){
      if(!questions.length)lines.push('还需补充一些信息，才能帮您确认售后条件')
      continue
    }
    const exclusion=reason.match(/^不支持(?:退货|换货)。已命中排除条件：([^。]+)。(.*)$/u)
    const eligible=/^根据.+，符合该项条件；尚未办理实际申请。$/.test(reason)
    if(eligible||exclusion){
      const cause=exclusion?.[1]??''
      const guidance=exclusion?.[2].replace('其他未确认条件未视为满足。','').replace('可申请人工复核。','').trim()??''
      const decision=label==='换货'?result.exchange:result.return_goods
      const version=exclusion?decision?.citations?.find(source=>source.source_type!=='product')?.version:undefined
      const key=JSON.stringify([eligible,cause,guidance,version])
      const match=actions.get(key)
      if(match)match.labels.push(label)
      else{actions.set(key,{labels:[label],index:lines.length,reason:cause,eligible,version,guidance});lines.push('')}
      continue
    }
    if(/^请补拍/.test(reason)){questions.push(customerQuestion(reason));continue}
    lines.push(`${label}：${reason}`)
  }
  const reasons=new Set<string>()
  for(const {labels,index,reason,eligible,version,guidance} of actions.values()){
    const action=labels.length>1?'退换货':labels[0]
    if(reason)reason.split('；').forEach(fact=>reasons.add(fact))
    const policy=version!=null?`当前政策（版本 ${version}）`:'当前政策'
    lines[index]=eligible?`按您提供的信息，符合${action}条件，尚未办理实际申请`
      :[`${reason.replaceAll('；','、')}，按${policy}暂不支持${action}`,guidance,'如有疑问可申请人工复核'].filter(Boolean).join('；')
  }
  const policyInDetails=main.includes('当前政策条件（版本 ')&&display.body.includes('相关政策原文：')&&renderedLines.some(line=>{
    const condition=line.match(/^当前政策条件（版本 \d+）：(.+)$/u)?.[1]
    return !!condition&&splitPolicy(display.body)[1].includes(condition)
  })
  if(result.size_recommendations?.length&&!result.size_recommendations.every(size=>main.includes(size)))lines.push('参考尺码：'+result.size_recommendations.join(' / '))
  if(result.video_defects?.length){
    for(const defect of result.video_defects)lines.push(`视频可见${defect.finding==='damage'?'破损':'污渍'}：${defect.location}（${defect.timestamps.map(t=>t.toFixed(2)+'秒').join('、')}）`)
  }else for(const observation of result.observations??[]){
    const description=[observation.location,observation.description].filter(Boolean).join(' ')
    if(description&&!main.includes(description))lines.push(`${observation.timestamp_seconds!=null?'视频第 '+observation.timestamp_seconds.toFixed(2)+' 秒':'本次图片观察'}：${description}`)
  }
  const onlyEligibility=actions.size===1&&[...actions.values()].every(action=>action.eligible)&&!questions.length&&lines.length===2
  const uniqueLines=[...new Set(lines.map(trimEndMarks))].filter(line=>{
    if(!line)return false
    if(buyerView&&line.startsWith('当前商品：')&&lines.length>1)return false
    if(policyInDetails&&reasons.size&&line.startsWith('当前政策条件（版本 '))return false
    const receipt=line.match(/^收到，(.+)$/u)?.[1]
    if(receipt&&((buyerView&&(lines.length>1||questions.length>0))||onlyEligibility||receipt.split('、').every(fact=>reasons.has(fact))))return false
    return true
  })
  const lineText=uniqueLines.join('；')
  const uniqueQuestions=compactQuestions(questions,lineText).filter(q=>!uniqueLines.some(line=>line.includes(trimEndMarks(q))))
  const inquiry=uniqueQuestions.every(q=>q.startsWith('请问'))&&uniqueQuestions.length>1
    ?['请问'+uniqueQuestions.map(q=>trimEndMarks(q).slice(2)).join('，')+'？']
    :uniqueQuestions
  if(uniqueLines.length===1&&uniqueLines[0].startsWith('收到，')&&inquiry.length===1){
    const receipt=uniqueLines[0].replace(/^收到，收货 (\d+(?:\.\d+)?) 天/u,'收到，您已收货 $1 天')
    return oneReplySentence([receipt+'，'+inquiry[0].replace(/^请问/u,'想再确认一下')])
  }
  return oneReplySentence([...uniqueLines,...inquiry])
}
