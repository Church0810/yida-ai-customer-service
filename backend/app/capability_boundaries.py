"""Deterministic shipping boundary shared by replies and retrieval."""
import re

SHIPPING_TIME=re.compile(r'发货|什么时候发|何时发|物流|快递|派送|多久到|几天到|何时到|什么时候到|明天(?:能|可)?到|到货')
SHIPPING_NOTICE='暂无法核实发货或到货时间，不承诺具体时效，请联系人工核实。'

def shipping_faq(db,product_id=None):
    from app.publication import active_knowledge
    return next((r for r in active_knowledge(db,product_id,'faq')
                 if r.get('title')=='发货时效与预售' and r.get('product_id') is None),None)

def shipping_policy_question(text):
    return bool(re.search(r'发货|何时发|什么时候发|几天到|多久到|何时到|什么时候到|明天(?:能|可)?到|到货|预售',text))

def shipping_answer(db,product_id=None,query=''):
    from app.publication import citation_of
    record=shipping_faq(db,product_id) if shipping_policy_question(query) else None
    return (record['body'],[citation_of(record)]) if record else (SHIPPING_NOTICE,[])

def delivery_only(text):
    return bool(re.search(r'到货|能到|几天到|多久到|何时到|什么时候到|明天到',text)) and not bool(re.search(r'发货|何时发|什么时候发',text))

def shipping_question(text):
    return bool(SHIPPING_TIME.search(text))


PRIORITY_BOUNDARIES=(
    ('order_cancel',r'取消.{0,8}(?:订单|这单|那单|此单)|(?:订单|这单|那单|此单).{0,8}取消|退单|撤单'),
    ('order_update',r'(?:改|换|更新|更正)(?:一下|个|新)?(?:收货|收件|配送)?地址|地址(?:填|写|选)错|(?:改|换|更新|更正)(?:一下)?收件(?:信息|人|电话|手机号)|(?:收货地址|收件信息).{0,8}(?:改一下|能改|修改|换一下)'),
    ('price',r'退差价|补差价|价保|保价|改价|议价|便宜(?:一)?点|(?:价格|价钱).{0,5}少(?:一)?点|少点钱|打(?:个|一点|点)折'),
    ('reserve_stock',r'留货|留库存|预留|(?:帮|给|替)[我您你]留|留(?:了|下|着)?(?:一|两|几|[0-9]+)[件条]'),
    ('restock',r'补货|(?:能|会|可|要|何时|几时|什么时候|多久|哪天)(?:再)?补(?:到|回|上)|(?:没货|无货|缺货|断货|售罄|卖光).{0,18}(?:到货|有货|补到|补回|补上)'),
    ('unsupported_knowledge',r'改(?:一下)?(?:裤脚|裤长)|剪(?:短)?(?:裤脚|裤腿)|(?:裤脚|裤腿).{0,7}(?:剪短|改短|裁短)|改短|裤脚能改'),
)


def priority_boundary_category(text):
    return next((category for category,pattern in PRIORITY_BOUNDARIES if re.search(pattern,text)),None)


def boundary_category(text):
    if category:=priority_boundary_category(text):return category
    if re.search(r'定制|订制|量身定做|批发|(?:30|三十)\s*(?:天|日)\s*无理由|免费改短|免费改裤长|模特.{0,12}(?:多高|身高|穿什么码|穿几码)|(?:掉色|褪色).{0,12}(?:染到|染在)(?:腿|皮肤|身上)|敏感肌(?:能|可不可以|可以|适合)穿',text):return 'unsupported_knowledge'
    if re.search('退到支付宝|微信|银行卡|原路退回',text):return 'refund_channel'
    if shipping_question(text):return 'shipping'
    if re.search('其他颜色|别的颜色|其他款式',text):return 'color'
    if re.search('库存|有货|缺货',text):return 'inventory'
    if '发票' in text:return 'invoice'
    if re.search('包邮|运费|邮费',text):return 'freight'
    if re.search('多少钱|价格|优惠|活动|折扣|券',text):return 'price'
    if re.search('正品|真伪|假一赔十',text):return 'authenticity'
    if re.search('赔|补偿',text):return 'compensation'
    if re.search('货到付款|在线支付|分期|花呗',text):return 'payment'
    return None


def boundary_notice(category):
    if category=='shipping':return SHIPPING_NOTICE
    return {
        'unsupported_knowledge':'这部分资料里没有，我不能凭猜测回答；可以补充信息或申请人工核实。',
        'inventory':'当前未接入实时款式与库存核实，请联系人工确认。',
        'restock':'目前无法确认该款补货时间，请联系人工核实。',
        'reserve_stock':'当前未接入库存操作，不能留货或承诺库存，请联系人工核实。',
        'order_update':'当前未接入订单修改，不能代办，请联系人工处理。',
        'order_cancel':'当前未接入订单取消，不能代办，请联系人工处理。',
        'color':'当前未接入实时款式与库存核实，请联系人工确认。',
        'invoice':'当前未接入发票办理，是否可开及具体要求请联系人工核实。',
        'freight':'包邮及运费政策需人工核实，暂不承诺费用或承担方。',
        'price':'当前未接入价格与优惠核实，请以商品页面及人工确认为准。',
        'authenticity':'当前无法核实商品真伪及相关保障，赔付事项请联系人工确认。',
        'compensation':'赔偿与补偿需人工核实，暂不承诺金额、比例或处理结果。',
        'refund_channel':'当前无法核实退款渠道及到账时间，请联系人工确认，暂不承诺渠道或时效。',
        'payment':'当前未接入支付方式核实，具体支付方式请联系人工确认。',
    }[category]


def boundary_scene_key(category):
    # Existing PRE-05 covers stock/shipping; invoice/freight have no fixed key.
    return 'SC-PRE-05' if category in ('shipping','inventory','restock','reserve_stock') else None
