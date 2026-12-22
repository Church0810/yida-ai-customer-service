"""Deterministic request intent; no model, database or credentials involved."""
import re
from app.body_measurements import has_body_pair

INTENTS = frozenset({'product', 'order_status', 'logistics', 'after_sales', 'refund_status', 'faq'})
BUSINESS_INTENTS = frozenset({'order_status', 'logistics', 'refund_status'})
SEVEN_DAY_NO_REASON = r'(?:七|[7７])\s*(?:天|日)\s*无理由'
NO_REASON_RETURN = re.compile(SEVEN_DAY_NO_REASON+r'|无理由退货|(?:七|[7７])\s*天内能退')
# A product-policy question is different from asking whether an existing purchase qualifies.
SEVEN_DAY_POLICY = re.compile(
    r'(?:请问[，, ]*)?(?:(?:这|该|这个)(?:款|件)?(?:商品|衣服|裤子)?[，, ]*)?'
    r'(?:是否支持|支不支持|支持|可不可以|可以|能不能|能否|能|有没有|有)'
    r'\s*'+SEVEN_DAY_NO_REASON+r'(?:退(?:货)?)?(?:服务)?(?:吗|么|嘛|不|呢)?[？?。！!]*')


def seven_day_policy_question(text: str) -> bool:
    return bool(SEVEN_DAY_POLICY.fullmatch(text.strip()))
# YD-001 is a product SKU, whereas demo order numbers start YD + a letter/digit.
# Boundaries prevent taking 12 digits out of a longer number or an identifier.
ORDER_NUMBER = re.compile(
    r'(?<![A-Za-z0-9_-])(?:YD[A-Z0-9][A-Z0-9_-]{0,97}|[0-9]{12,20})(?![A-Za-z0-9_-])', re.I)
PREPURCHASE_SIZE = re.compile(r'(?:要不要|应不应该|应该|建议|需要|想)(?:买|选|穿)[大小]一码|(?:买|选)[大小]一码(?:吗|合适吗)')
SIZE_RECOMMENDATION = re.compile(r'选码|[买选穿](?:哪(?:个|一)?|几|什么)(?:个)?码|多少码|穿多大|推荐.{0,4}尺码')
SIZE_RANGE = re.compile(r'有哪些尺码|尺码有哪些|有哪些码|有哪(?:些|几)(?:个)?码|码段|尺码范围|(?:有|有没有|有无|卖|在售|提供)(?:\s*[A-Za-z0-9]{1,4}\s*码|\s*(?:XS|XXL)\s*)', re.I)
ASKED_SIZE = re.compile(r'(?<![A-Za-z0-9])(?:XXXL|XXL|XL|XS|S|M|L|\d{2,3})\s*码?',re.I)


def size_range_question(text: str) -> bool:
    if size_recommendation_question(text) or re.search(r'我穿|我该穿|我适合|我选|推荐|买多大|合适吗|适合吗',text):
        return False
    return bool(SIZE_RANGE.search(text))


def asked_size(text: str) -> str | None:
    match=ASKED_SIZE.search(text)
    return match.group(0).strip().upper().removesuffix('码') if match else None


def prepurchase_size_question(text: str) -> bool:
    return bool(PREPURCHASE_SIZE.search(text))


def size_recommendation_question(text: str) -> bool:
    return prepurchase_size_question(text) or bool(SIZE_RECOMMENDATION.search(text))


def order_number(text: str) -> str | None:
    match = ORDER_NUMBER.search(text)
    return match.group(0) if match else None


def size_question(text: str) -> bool:
    return bool(size_recommendation_question(text) or has_body_pair(text) or re.search('尺码|尺寸表|身高|体重|胸围|腰围|臀围|什么码', text)
                or re.search(r'穿\s*(?:[XSML]+|\d{1,3})\s*码.*(?:合适|适合|穿得下)', text, re.I))


def prewash_shrink_question(text: str) -> bool:
    """A question about possible shrinkage is not a report of washing."""
    return bool(re.fullmatch(
        r'\s*(?:(?:这件|这款)(?:衣服)?\s*)?(?:下水|洗了|洗后|洗完)(?:会不会|会不会有|会不会变|会)?'
        r'(?:缩水(?:多少|幅度)?|缩多少|缩小|变小|小一圈)(?:吗|么|呢)?[?？。\s]*', text))


# Only complete, small material questions are mapped. A mention of "fabric"
# inside a price/care/return question must not turn into a composition answer.
_EN_MATERIAL_SUBJECT = r'(?:it|this|that|(?:(?:this|that|the|my) )?(?:coat|jacket|shirt|t shirt|top|dress|pants|trousers|garment|item))'
_EN_MATERIAL_QUESTION = re.compile(
    rf'(?:what (?:is|s|are) {_EN_MATERIAL_SUBJECT} made of'
    rf'|what (?:material|fabric) (?:is|s) {_EN_MATERIAL_SUBJECT}(?: made of)?'
    rf'|{_EN_MATERIAL_SUBJECT} (?:is |are )?made of what'
    rf'|(?:what (?:is|s) )?(?:(?:the|its) )?(?:material|composition|fabric)(?: of {_EN_MATERIAL_SUBJECT})?'
    rf'|{_EN_MATERIAL_SUBJECT} (?:material|composition|fabric))')


def english_material_question(text: str) -> bool:
    normalized = re.sub(r"[\s?!.,:;‘’'\"？！，。；：]+", ' ', text.casefold()).strip()
    return bool(_EN_MATERIAL_QUESTION.fullmatch(normalized))


def classify(text: str) -> str:
    if order_number(text) is not None:
        return 'order_status'
    # Discussing a word in reference material is not a request to execute/query it.
    if (re.search('解释|含义|什么意思|如何理解', text)
            and re.search('知识|资料|字样|术语|词语', text)
            and not re.search('我要|我想|申请|帮我|给我', text)):
        return 'faq'
    if re.search('快递|物流|派送|签收', text):
        if NO_REASON_RETURN.search(text) or re.search(r'退(?!款|[色缩步后让烧])|换(?![季班])|破损|污渍|下水|破洞|开线|买小|买大|尺码(?:不合|不符)|吊牌|洗标', text):
            return 'after_sales'
        return 'logistics'
    if '退款' in text:
        return 'refund_status'
    if prepurchase_size_question(text):
        return 'product'
    if prewash_shrink_question(text):
        return 'faq'
    if NO_REASON_RETURN.search(text) or re.search(r'退(?![色缩步后让烧])|换(?![季班])|破损|污渍|下水|破洞|开线|买小|买大', text):
        return 'after_sales'
    if size_question(text) or re.search('材质|面料|颜色', text) or english_material_question(text):
        return 'product'
    if re.search('订单(?:号|状态|进度)|查(?:询)?订单|我的订单', text):
        return 'order_status'
    return 'faq'
