import {ModelSettings} from '../ModelSettings'
import {ModerationSettings} from '../ModerationSettings'
import {Costs} from '../Costs'
import {useEffect,useState} from 'react'
import {Alert,Button,Card,Empty,Input,Popconfirm,Segmented,Table} from 'antd'
import {api,errorText} from '../api'
import {AdminLayout} from '../AdminLayout'
type Account={id:string;username:string;role:string;active:boolean}
type Shop={name:string;logo:string;service_hours:string;timezone:string;default_greeting:string}
const ROLES=[{value:'agent',label:'坐席'},{value:'supervisor',label:'主管'},{value:'admin',label:'管理员'}]
function AccountStatus({active}:{active:boolean}){
 return <span className={'shop-account-state'+(active?'':' shop-account-off')}><svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden="true"><circle cx="6" cy="6" r="4.5"/><path d={active?'m3.5 6 1.5 1.5 3.5-3':'M3.5 6h5'}/></svg>{active?'启用':'停用'}</span>
}
export default function Settings(){
 const [accounts,setAccounts]=useState<Account[]>([]),[shop,setShop]=useState<Shop>(),[config,setConfig]=useState<Record<string,unknown>>(),[username,setUsername]=useState(''),[password,setPassword]=useState(''),[role,setRole]=useState('agent'),[error,setError]=useState(''),[notice,setNotice]=useState(''),[busy,setBusy]=useState(false)
 async function load(){setAccounts(await api<Account[]>('/admin/accounts'));setShop(await api<Shop>('/shop'));setConfig(await api<Record<string,unknown>>('/admin/config'))}
 useEffect(()=>{void load().catch(e=>setError(errorText(e)))},[])
 async function act(fn:()=>Promise<unknown>){setBusy(true);setError('');try{await fn();await load()}catch(e){setError(errorText(e))}finally{setBusy(false)}}
 return <AdminLayout title="店铺与账号"><div className="shop-page">
  {error&&<Alert role="alert" type="error" title={error}/>}{notice&&<p className="shop-notice" role="status">{notice}</p>}
  <div className="shop-grid">
   <section className="shop-card" aria-label="店铺信息"><h2>店铺信息</h2><p className="shop-card-note">维护本店展示信息与客服说明。</p>
    {shop?<><div className="shop-fields">{(['name','service_hours','default_greeting'] as const).map((field,index)=><label className="shop-field" key={field}><span>{['店铺名称','客服时段（未确认可留空）','默认问候'][index]}</span><Input aria-label={['店铺名称','客服时段','默认问候'][index]} value={shop[field]} onChange={e=>setShop({...shop,[field]:e.target.value})}/></label>)}<div className="shop-field"><span>时区</span><span className="shop-timezone">{shop.timezone}</span></div></div>
    <div className="shop-form-actions"><Button className="shop-primary" loading={busy} onClick={()=>void act(async()=>{await api('/admin/shop',shop,'PUT');setNotice('店铺信息已保存。')})}>保存店铺信息</Button></div></>:<p className="shop-card-note">{error?'店铺信息加载失败。':'正在加载店铺信息…'}</p>}
   </section>
   <section className="shop-card" aria-label="账号与权限"><h2>账号与权限</h2><p className="shop-card-note">仅管理员可维护账号与配置。</p>
    <Table className="shop-accounts-table" rowKey="id" dataSource={accounts} tableLayout="fixed" pagination={{pageSize:5,hideOnSinglePage:true}} locale={{emptyText:<Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无账号资料"/>}} columns={[
     {title:'账号',dataIndex:'username',width:120},
     {title:'角色',dataIndex:'role',width:90,render:(value:string)=>ROLES.find(option=>option.value===value)?.label??'—'},
     {title:'状态',width:90,render:(_,a:Account)=><AccountStatus active={a.active}/>},
     {title:'创建时间',width:110,render:()=> '—'},
     {title:'操作',width:79,render:(_,a:Account)=><Popconfirm title="停用后该账号的现有登录立即失效" onConfirm={()=>void act(()=>api(`/admin/accounts/${a.id}/disable`,{}))}><Button disabled={!a.active||busy}>停用账号</Button></Popconfirm>}
    ]}/>
    <div className="shop-account-create"><h3>新建账号</h3><label className="shop-field"><span>账号</span><Input aria-label="新账号" placeholder="账号（字母数字下划线）" value={username} onChange={e=>setUsername(e.target.value)}/></label><label className="shop-field"><span>密码</span><Input.Password aria-label="新账号密码" placeholder="至少12位密码" autoComplete="new-password" value={password} onChange={e=>setPassword(e.target.value)}/></label><div className="shop-field"><span>角色</span><Segmented aria-label="新账号角色" value={role} onChange={setRole} options={ROLES}/></div><div className="shop-form-actions"><Button className="shop-primary" loading={busy} disabled={!username||password.length<12} onClick={()=>void act(async()=>{await api('/admin/accounts',{username,password,role});setPassword('');setUsername('');setNotice('账号已创建。')})}>创建账号</Button></div></div>
   </section>
  </div>
  <section className="shop-boundary" aria-label="口径与边界"><h3>口径与边界</h3><ul><li>仅支持单店铺，不提供多店铺切换。</li><li>不提供停用店铺、重置密码或分配坐席入口；账号停用沿用上方操作。</li><li>客服时段以店铺配置为准；未配置时不承诺人工接入时间。</li></ul></section>
  <div className="shop-support stack"><Card title="服务端运行配置"><p className="muted">配置由服务端环境管理；此处显示生效值，密钥不返回浏览器。</p>{Object.entries(config??{}).map(([key,value])=><p key={key}>{key}：{String(value)}</p>)}</Card><Card title="六款示例服装"><p>显式创建六款演示商品及独立尺码草稿。尺码为开发者生成演示数据，未配置人体推荐规则；已有同款号商品保留。</p><Popconfirm title="在当前店铺创建缺少的示例商品？" onConfirm={()=>void act(async()=>{await api('/admin/demo/catalogue',{});setNotice('六款商品已就绪，可在知识配置中编辑尺码。')})}><Button disabled={busy}>初始化六款演示商品</Button></Popconfirm></Card><ModelSettings/><ModerationSettings/><Costs/></div>
 </div></AdminLayout>
}
