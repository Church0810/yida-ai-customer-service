export class ApiError extends Error{constructor(public code:string,public status:number){super(code)}}
export async function api<T=unknown>(path:string,body?:unknown,method?:string,headers?:Record<string,string>):Promise<T>{
 let response:Response
 try{response=await fetch('/api'+path,{method:method??(body===undefined?'GET':'POST'),credentials:'same-origin',headers:{...(body!==undefined&&!(body instanceof FormData)?{'Content-Type':'application/json'}:{}),...headers},body:body===undefined?undefined:body instanceof FormData?body:JSON.stringify(body)})}catch{throw new ApiError('network_unavailable',0)}
 if(!response.ok){let code='request_failed';try{code=(await response.json()).error??code}catch{}throw new ApiError(code,response.status)}return response.json() as Promise<T>
}
const ERRORS:Record<string,string>={conversation_not_found:'找不到该会话，或您没有查看权限。',item_not_found:'所选咨询项已变化，请刷新后重新选择。',temporary_failure:'服务暂时不可用，请稍后重试。',request_failed:'请求未完成，请稍后重试。',video_too_large:'视频支持MP4/MOV，最多20MB、30秒',video_too_long:'视频超过30秒，请裁剪后重传（最多20MB）',video_format_invalid:'仅支持MP4/MOV视频，最多20MB、30秒',video_unreadable:'视频暂时无法解析，请补充清晰照片',video_frame_expired:'视频关键帧已过保留期，请重新上传。',network_unavailable:'无法连接服务，请确认后端已启动。',invalid_credentials:'密码不正确，请重新输入。',administrator_not_initialized:'管理员尚未初始化，请按启动说明设置密码。',login_rate_limited:'尝试次数较多，请稍后再试。',authentication_required:'请先登录。',context_version_conflict:'本次咨询内容已变化，请刷新会话后重试。',request_content_conflict:'请求编号对应的内容已变化，请确认原任务状态。',conversation_ended:'会话已结束，请新建咨询。',index_prepare_failed:'索引准备失败，旧在线版本继续有效。',product_version_conflict:'商品版本已变化，请重新打开编辑。',knowledge_version_conflict:'知识版本已变化，请重新打开编辑。',validation_error:'请检查必填字段、格式和取值。',image_invalid:'无法读取图片，请选择有效的 JPG、PNG 或 WebP。',image_too_large:'图片超过10MB，请压缩后重传。',body_too_large:'上传内容过大，请减小文件。'}
export function errorText(error:unknown){return error instanceof ApiError?ERRORS[error.code]??`操作未完成（${error.code}），请核对资料后重试。`:'操作未完成，请稍后重试。'}
export type Fact={value:string|number|boolean|null;source:'user'|'image'|'admin';source_id:string;context_version:number;conflict:boolean}
export type Item={item_id:string;product_id:string;subject_id:string;facts:Record<string,Fact>;attachment_ids:string[];supplement_round:number}
export type ProductImage={id:string;primary:boolean;alt:string;kind:'uploaded'|'placeholder'|'photo'}
export type Product={id:string;version:number;sku:string;name:string;category:string;active:boolean;images?:ProductImage[];attributes:Record<string,string>;measurement_type:'garment'|'body';circumference:string;unit:'cm';size_rows:{size:string;measurements:Record<string,number>}[];size_rules:{size:string;ranges:Record<string,[number,number]>;preference:string;source:string}[]}
export type Citation={source_type?:'knowledge'|'product';knowledge_id:string;version:number;title:string;excerpt:string;source:string;effective_at:string}
export type Decision={status:string;reason:string;checks:{field:string;result:string;explanation:string}[];citations:Citation[];review_available:boolean}
export type Result={item_id:string;product_id:string;subject_id:string;status:string;body:string;questions:string[];citations:Citation[];video_defects?:{finding:string;location:string;timestamps:number[]}[];observations:{image_id:string;location:string;description:string;findings:string[];needs_more_images:boolean;timestamp_seconds?:number;video_frame_id?:string}[];exchange?:Decision;return_goods?:Decision;size_recommendations:string[];error_code?:string}
export type Answer={message_id:string;request_id:string;context_version:number;items:Result[];general?:{status:string;body:string;questions:string[];citations:Citation[];error_code?:string};general_only?:boolean;moderation?:string;injection_blocked?:boolean;execution_mode:string;conversation_state:string}
export type Message={id:string;role:string;request_id?:string;items?:Pick<Item,'item_id'|'product_id'|'subject_id'>[];text?:string;answer?:Answer;attachment_ids?:string[];created_at:string;citations?:Citation[]}
export type Conversation={id:string;state:string;context_version:number;items:Item[];messages:Message[];review:Record<string,string>;attachments:{id:string;source_kind?:string;bindings:{item_id:string;box:number[]|null}[]}[];message_page?:{has_more:boolean;before:string|null}}
export type Job={request_id:string;state:string;context_version:number;answer?:Answer;error?:string;trace?:unknown}
export const STATE:Record<string,string>={ai:'AI 接待',waiting_human:'等待人工接入',human:'人工接待',ended:'已结束'}
export type VideoUpload={id:string;frames:{id:string;timestamp_seconds:number}[];bindings:{item_id:string;box:number[]|null}[];frame_count:number;elapsed_seconds:number;notice:string;status:string}
export function uploadVideoAttachment(data:FormData,onStage:(stage:'uploading'|'extracting')=>void):Promise<VideoUpload>{
 return new Promise((resolve,reject)=>{
  const request=new XMLHttpRequest();request.open('POST','/api/videos');request.withCredentials=true
  onStage('uploading');request.upload.onload=()=>onStage('extracting')
  request.onerror=()=>reject(new ApiError('network_unavailable',0));request.onabort=request.onerror
  request.onload=()=>{try{const result=JSON.parse(request.responseText);if(request.status<200||request.status>=300){reject(new ApiError(result.error??'request_failed',request.status));return}resolve(result)}catch{reject(new ApiError('request_failed',request.status))}}
  request.send(data)
 })
}
