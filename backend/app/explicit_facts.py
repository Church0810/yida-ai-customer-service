"""Conservative local statements, not an unrestricted language understanding model.

Unknown expressions stay unknown. A reported defect is only a reason; this module
never creates verified image observations or claims a purchase policy is known.
"""
import re
from dataclasses import dataclass
from app.body_measurements import WEIGHT_UNITS, body_pairs, kilograms, measurement_tokens, unit_of
from app.intent import prewash_shrink_question


@dataclass(frozen=True)
class ExplicitValue:
    value: str | float | bool | None
    conflict: bool = False


QUOTES = re.compile(r'“[^”]*”|「[^」]*」|‘[^’]*’|"[^"]*"|\'[^\']*\'')
HYPOTHETICAL = re.compile(r'如果|假如|假设|要是|例如|比如|示例|举例|倘若')
UNCERTAIN = re.compile(r'可能|也许|疑似|不确定|好像|似乎|大概|左右|预计|不记得|不清楚|忘了|是否|是不是|想知道|有没有|会不会|还是|吗|呢|没(?:有)?量|未测量|没测|[?？]')
OTHER_SCOPE = re.compile(r'朋友|老公|老婆|儿子|女儿|别人|(?<!其)他|(?<!其)她|室友|同事|同学|男朋友|女朋友|家人|我妈|我爸|另一件|另一个|其他款')
BODY_OWNER_QUESTION = '这组身高体重是您本人的吗？'
REPORTED = re.compile(r'客服说|客服表示|政策说|规则说|资料说|上面写|据说|听说|有人说|说过|说是|说穿|说没|你说')
REFERENCE = re.compile(r'客服|知识库|政策|规则|说明书|资料|文档')
CORRECTION = re.compile(r'说错了|更正|改为|应该是|重新量')
NEGATION = re.compile(r'(?:不(?:是|要|想要?|算|觉得|喜欢|偏好)?|没(?:有)?(?:发现|看到|出现)?|未(?:见|发现)?|无|并非|别)(?:任何|明显|的|有|很|再|太|一点)?\s*$')
DOUBLE_NEGATION = re.compile(r'不是没有|并非没有|不是没|并非没|不能说没')
MEASUREMENTS = {
    'height_cm': ('身高|个子', 'cm|厘米'),
    'weight_kg': ('体重', WEIGHT_UNITS),
    'chest_cm': ('胸围', 'cm|厘米'),
    'waist_cm': ('腰围', 'cm|厘米'),
    'hip_cm': ('臀围', 'cm|厘米'),
}
MEASURE_PATTERNS = {key: re.compile(
    r'(?:' + labels + r')\s*(?P<link>量下来是|测量为|测量是|不是|是|为|[:：])?\s*'
    r'(?P<value>\d+(?:\.\d+)?)(?![\d.])(?:\s*(?P<unit>' + units + r')(?![A-Za-z]))?', re.I)
    for key, (labels, units) in MEASUREMENTS.items()}
MEASURE_LABELS = re.compile('|'.join(labels for labels, _ in MEASUREMENTS.values()))
WEIGHT_WITH_UNIT = re.compile(
    rf'(?<![\d.\-])(?P<value>\d+(?:\.\d+)?)(?![\d.])\s*(?P<unit>{WEIGHT_UNITS})(?![A-Za-z])', re.I)
UNSUPPORTED_UNIT = re.compile(r'\s*(?:[A-Za-z.]|厘米|公斤|千克|斤|磅|英尺|英寸|毫米|米)')
MEASURE_EXCLUDED = re.compile(r'成衣|平铺|半围|尺码表|商品尺寸|衣服的|衣服重|商品重|重量|包裹|以上|以下|不到|超过|大于|小于|最多|最少|不超过|不少于|至少|至多|[到至]|\d\s*[-~～]')
MEASURE_LIMITS = {'height_cm': (120, 220), 'weight_kg': (30, 150)}
REASONS = {
    'size_mismatch': re.compile(r'尺码(?:不合(?:适)?|不符(?:合)?|不对|偏小|偏大)|买小(?:了)?|买大(?:了)?|换[大小]一码|穿不下|穿着(?:太)?[紧松]'),
    'damage': re.compile(r'破损|破洞|撕裂|开线|裂了|勾丝|又破|破了|烂了|撕开'),
    'stain': re.compile(r'污渍|污点|斑点|脏了一块'),
}
PREFERENCES = {'relaxed': re.compile(r'宽松|宽大|松一点'), 'fitted': re.compile(r'合身|修身|贴身')}
TAG_STATES = {
    True: re.compile(r'(?:吊牌(?:还在|都在|完整|完好|(?:还)?(?:没有|没|未)拆)|(?:有)?(?:完整|完好)吊牌)'),
    False: re.compile(r'吊牌(?:已经|已)?(?:拆(?:了|掉|下)?|剪(?:了|掉|下)?|不在|丢(?:了)?|没有了|没了|不完整)'),
}
WASH_NEGATED = r'(?:从未|没(?:有)?|未)(?:下(?:过)?水(?:(?:也|或|和|并)?(?:手|机|干)?洗(?:过|涤)?)?|(?:手|机|干)?洗(?:过|涤)?)'
WASH_STATED = r'(?:下(?:过)?水(?:了)?|(?:手|机|干)?洗(?:过(?:了)?|了))'
WASH_FACT = re.compile(rf'(?P<negative>{WASH_NEGATED})|{WASH_STATED}')
WASH_POLICY_QUESTION = re.compile(
    rf'(?:^|[。！？!?；;，,])\s*(?:(?:如果|要是|假设|假如)\s*)?{WASH_STATED}'
    r'(?:的话)?(?:[，,]\s*)?(?:还|仍)?(?:能不能|能否|可不可以|可以|能|可)(?:退换|退|换)(?:货|码)?(?:吗|么|[？?]|$)')
AFTER_STATES={
    'wash_label_removed':{
        False:r'(?:洗标|洗涤标)(?:还在|完整|未拆|没拆|没有拆|未剪|没剪)|(?:没(?:有)?|未)(?:拆|剪|撕)(?:过|掉)?(?:洗标|洗涤标)',
        True:r'(?:洗标|洗涤标)(?:已经|已|被|给)?(?:拆(?:了|掉)?|剪(?:了|掉)?|撕(?:了|掉)?|不在|丢了)|(?:拆|剪|撕)(?:了|掉)?(?:洗标|洗涤标)',
    },
    'tried_on':{False:r'(?:没(?:有)?|未|从未)试穿(?:过)?',True:r'(?:已经|已)?试穿(?:过|了)'},
    'packaging_intact':{True:r'包装(?:完整|完好|未拆|没拆)',False:r'包装(?:已|已经)?(?:破损|拆了|丢了|不完整)'},
    'original_condition':{True:r'(?:保持|维持)原样|不影响二次销售',False:r'(?:已经)?影响二次销售|有异味|有香水味|沾了毛发'},
}
DAY_NUMBERS={'零':0,'〇':0,'一':1,'二':2,'两':2,'三':3,'四':4,'五':5,'六':6,'七':7,'八':8,'九':9,'十':10,
 '十一':11,'十二':12,'十三':13,'十四':14,'十五':15,'十六':16,'十七':17,'十八':18,'十九':19,
 '二十':20,'三十':30,'四十':40,'五十':50,'六十':60,'七十':70,'八十':80,'九十':90}
def _day_number(value):
    if value.isdigit():return int(value)
    if value in DAY_NUMBERS:return DAY_NUMBERS[value]
    if value.startswith('十') and len(value)==2 and value[1] in DAY_NUMBERS:return 10+DAY_NUMBERS[value[1]]
    if len(value)==2 and value[0] in DAY_NUMBERS and value[1]=='十':return DAY_NUMBERS[value[0]]*10
    if len(value)==3 and value[0] in DAY_NUMBERS and value[1]=='十' and value[2] in DAY_NUMBERS:return DAY_NUMBERS[value[0]]*10+DAY_NUMBERS[value[2]]
    return None


def _denied(clause, start):
    return bool(NEGATION.search(clause[:start]))


def _measurement_uncertain(clause, match):
    start, end = match.span('value')
    # A qualifier of the next labelled measurement must not invalidate this one.
    following = MEASURE_LABELS.search(clause, end)
    limit = min(len(clause), end + 3, following.start() if following else len(clause))
    return any(token.start() < limit and token.end() > max(0, start - 3)
               for token in UNCERTAIN.finditer(clause))


def _body_pair_values(text):
    heights, weights = set(), set()
    for height, weight in body_pairs(text):
        heights.add(height)
        weights.add(weight)
    return heights, weights


def _measurements(clause, inferred_count=None, explicit_fields=None, ordered_bare=False, paired_values=None,
                  pending_weights=None):
    if MEASURE_EXCLUDED.search(clause):
        return []
    labelled = [(field, match) for field, pattern in MEASURE_PATTERNS.items()
                for match in pattern.finditer(clause)]
    # Preserve labelled fields and explicit weight units before inference below.
    # Never reinterpret a different field's rejected value or wrong unit.
    candidates = labelled + [('weight_kg', match) for match in WEIGHT_WITH_UNIT.finditer(clause)
        if not any(match.start() < other.end() and match.end() > other.start() for _, other in labelled)]
    values = []

    def record(field, value, unit, denied):
        # Both the kg reading and its jin conversion are plausible here.
        if field == 'weight_kg' and not unit and value is not None and value > 100:
            if not denied and pending_weights is not None:
                pending_weights.append(value)
            return
        values.append((field, value, denied))

    for field, match in candidates:
        if UNSUPPORTED_UNIT.match(clause[match.end():]) or _measurement_uncertain(clause, match):
            continue
        unit = unit_of(match)
        value = kilograms(float(match['value']), unit)
        lo, hi = MEASURE_LIMITS.get(field, (0, 300))
        if not (lo <= value <= hi and value > 0):
            value = None
        trailing_denial = re.match(r'\s*(?:不对|不准确|量错|不准)', clause[match.end():])
        denied = bool(trailing_denial) or match.groupdict().get('link') == '不是' or _denied(clause, match.start())
        record(field, value, unit, denied)
    # Keep explicit labels/units authoritative, including invalid or uncertain
    # ones: their digits cannot re-enter via inference after validation rejects them.
    inferred_count = inferred_count if inferred_count is not None else [0]
    explicit_fields = explicit_fields or set()
    tokens = measurement_tokens(clause)
    # A complete additional body pair is evidence of ambiguity, not an
    # unrelated third number. Pairing precedes comma splitting so "168，50，
    # 170，60" also reaches the existing conflict reducer.
    paired_heights, paired_weights = _body_pair_values(clause) if paired_values is None else paired_values
    for match, value in tokens:
        if any(match.start() < other.end() and match.end() > other.start() for _, other in labelled):
            continue
        if re.match(r'\s*码',clause[match.end():]):
            continue
        ordinal = inferred_count[0]
        inferred_count[0] += 1
        unit = unit_of(match)
        key = (value, unit)
        paired = key in paired_heights or key in paired_weights
        if ordinal >= 2 and not paired:
            continue
        if any(match.start() < other.end() and match.end() > other.start() for _, other in candidates):
            continue
        if UNSUPPORTED_UNIT.match(clause[match.end():]) or _measurement_uncertain(clause, match):
            continue
        if unit in ('cm', '厘米') and not 150 <= value <= 220:
            continue
        if re.fullmatch(WEIGHT_UNITS, unit):
            field = 'weight_kg'
            value = kilograms(value, unit)
        elif ordered_bare:
            field = 'height_cm' if ordinal == 0 else 'weight_kg'
        elif key in paired_weights and key not in paired_heights:
            field = 'weight_kg'
        else:
            field = 'height_cm' if 150 <= value <= 220 else 'weight_kg' if 30 <= value <= 150 else None
        if not field or (field in explicit_fields and not unit and '米' not in match['value'] and not paired):
            continue
        lo, hi = (150, 220) if field == 'height_cm' else MEASURE_LIMITS[field]
        denied = _denied(clause, match.start()) or bool(re.match(r'\s*(?:不对|不准确|量错|不准)', clause[match.end():]))
        if not lo <= value <= hi:
            continue
        record(field, value, unit, denied)
    return values


def explicit_updates(text, previous):
    """Return updates and clarifications; never mutate caller facts.

    Labels/units take precedence over bounded bare-number inference. Denials retract the same prior
    value rather than inventing its opposite. Contradictions within one message
    stay conflicts unless a correction marker explicitly replaces that field.
    """
    events = {}
    notices = []
    pending_weights = []
    clean = QUOTES.sub(' ', text)
    inferred_count = [0]
    explicit_fields = {field for field, pattern in MEASURE_PATTERNS.items() if pattern.search(clean)}
    if WEIGHT_WITH_UNIT.search(clean):
        explicit_fields.add('weight_kg')
    if any((unit_of(match) in ('cm', '厘米') or '米' in match['value']) and 150 <= value <= 220
           for match, value in measurement_tokens(clean)):
        explicit_fields.add('height_cm')
    # Unbalanced quotation marks are not treated as first-person statements.
    if any(mark in clean for mark in '“”「」‘’"\''):
        return {}, []
    for sentence in re.split(r'[。！!；;\n]|(?<=[？?])', clean):
        if HYPOTHETICAL.search(sentence) or REPORTED.search(CORRECTION.sub('', sentence)):
            continue
        if OTHER_SCOPE.search(sentence):
            body_fields = {field for field, value, denied in _measurements(sentence)
                           if value is not None and not denied}
            notices.append(BODY_OWNER_QUESTION if body_fields & {'height_cm', 'weight_kg'}
                           else '请注明这条信息对应哪件商品和哪位穿着者。')
            continue
        trial = '试穿' in sentence
        tokens = measurement_tokens(sentence)[:2]
        paired_values = _body_pair_values(sentence)
        # When ranges alone cannot distinguish two bare values, assign positions
        # first, then discard invalid field values. Denial/correction is not a pair.
        ordered_bare = (len(tokens) == 2 and not MEASURE_LABELS.search(sentence)
            and not re.search('不是|并非|不对|更正|撤回|没', sentence)
            and all(not unit_of(m) and '米' not in m['value'] for m, _ in tokens)
            and (all(150 <= v <= 220 for _, v in tokens) or all(30 <= v <= 150 for _, v in tokens)))
        correction_pending = False
        stated = WASH_POLICY_QUESTION.sub('', sentence)
        for clause in re.split(r'[，,]|但是|不过|但|而是', stated):
            correction = correction_pending or bool(CORRECTION.search(clause))
            if CORRECTION.search(clause):
                correction_pending = True
            if DOUBLE_NEGATION.search(clause) or REFERENCE.search(clause):
                continue
            current = {}

            def add(field, value, denied=False):
                current.setdefault(field, []).append((value, denied))

            for field, value, denied in _measurements(clause, inferred_count, explicit_fields, ordered_bare,
                                                        paired_values, pending_weights):
                if value is not None or field in previous:
                    add(field, value, denied)
            if re.search('没那么重|体重撤回|撤回体重', clause) and 'weight_kg' in previous:
                add('weight_kg', None)
            # A stated label condition followed by an eligibility question is
            # still a statement; uncertainty about the label itself stays unknown.
            hypothetical_label=bool(re.search(r'^(?:洗标|洗涤标)(?:剪|拆|撕)(?:了|掉)?(?:还|仍)?(?:能不能|能否|可不可以|可以|能|可)(?:退|换)',clause.strip()))
            label_clause=re.sub(r'(?:还|仍)?(?:能不能|能否|可不可以|可以|能|可)(?:退|换)(?:货)?(?:吗|么)?[?？]?\s*$', '', clause)
            if not UNCERTAIN.search(label_clause):
                for value,pattern in TAG_STATES.items():
                    for match in pattern.finditer(label_clause):
                        if not _denied(label_clause,match.start()):add('tag_intact',value)
                if re.search(r'吊牌什么样|吊牌怎么样|吊牌在吗|吊牌完整吗|吊牌是否完整|完整吊牌吗',label_clause):
                    current.pop('tag_intact',None)
                if not hypothetical_label and not re.search(r'打算|准备|计划|想要|不能|不准|禁止|请勿|不要|建议|应该',label_clause):
                    for value,pattern in AFTER_STATES['wash_label_removed'].items():
                        for match in re.finditer(pattern,label_clause):
                            if not _denied(label_clause,match.start()):add('wash_label_removed',value)
            # An eligibility/compensation question does not make its stated
            # garment problem hypothetical. Questions about the defect itself
            # ("有污渍吗") still remain unknown.
            reason_clause=re.sub(r'(?:还|仍)?(?:能不能|能否|可不可以|可以|能|可|怎么|如何|怎样)(?:退换|退|换|赔)(?:货|款|码|多少|现金)?(?:吗|么|呢)?[?？]?\s*$', '',clause)
            if not UNCERTAIN.search(reason_clause):
                for value, pattern in REASONS.items():
                    # A pattern/design description is not an assertion of a defect.
                    if value in ('stain', 'damage') and re.search(r'印花|花纹|图案|设计|做旧', reason_clause):
                        continue
                    for match in pattern.finditer(reason_clause):
                        add('reason', value, _denied(reason_clause, match.start()))
                for match in re.finditer(r'尺码(?:并)?(?:不是|并非)(?:不合(?:适)?|不对)', clause):
                    add('reason', 'size_mismatch', True)
                # Bare "太大" must describe the garment, never the size of a stain.
                match = re.fullmatch(r'\s*(?:这件(?:衣服)?|衣服|尺码)?\s*(太小|太大)(?:了)?\s*', clause)
                if match:
                    add('reason', 'size_mismatch')
            if re.fullmatch(r'(?:我)?(?:刚|刚刚|今天)(?:收到|收货|签收|到货)(?:了)?',clause.strip()):
                add('days_since_delivery',0.0)
            for pattern in (r'(?<![\d])(?:收货|签收|收到|到货)(?:了)?第?(?P<n>\d+|[零〇一二两三四五六七八九十]{1,3})天',
                            r'(?<![\d])(?:收货|签收|收到|到货)(?:已经|已|有|了|才)?\s*(?P<n>\d+|[零〇一二两三四五六七八九十]{1,3})\s*天'):
                for match in re.finditer(pattern,clause):
                    number=_day_number(match['n'])
                    if number is not None and 0<=number<=3650 and not _denied(clause,match.start()):add('days_since_delivery',float(number))
            if (not UNCERTAIN.search(reason_clause) and not prewash_shrink_question(clause)
                    and not re.search(r'打算|准备|计划|想要|不能|不准|禁止|请勿|不要|建议|应该',reason_clause)):
                for match in WASH_FACT.finditer(reason_clause):
                    if not _denied(reason_clause,match.start()):add('washed', not match['negative'])
            if not UNCERTAIN.search(clause):
                for value, pattern in PREFERENCES.items():
                    preference_intent=re.search(r'偏好|喜欢|想|希望|要(?:穿|买|宽松|宽大|松一点|合身|修身|贴身)',clause)
                    if not preference_intent and not re.fullmatch(r'\s*(?:宽松|宽大|松一点|合身|修身|贴身)(?:一点)?\s*',clause):
                        continue
                    for match in pattern.finditer(clause):
                        add('preference', value, _denied(clause, match.start()))
                if not trial and not re.search(r'打算|准备|计划|不想穿|不要穿|想要穿', clause):
                    for match in re.finditer(r'(?P<neg>从未|没有|没|未)?(?:穿过|穿了|上过身)', clause):
                        add('worn', not (match['neg'] or _denied(clause, match.start())))
                for field,states in AFTER_STATES.items():
                    if field=='wash_label_removed':continue
                    if field=='tried_on' and re.search(r'打算|准备|计划|想要|不能|不准|禁止|请勿|不要|建议|应该',clause):continue
                    for value,pattern in states.items():
                        for match in re.finditer(pattern,clause):
                            if not _denied(clause,match.start()):add(field,value)
                # A direct subjective return reason is not a quality allegation.
                if re.search(r'(?:我)?不喜欢|不想要(?:了)?',clause):add('reason','other')
            if current:
                for field, values in current.items():
                    if correction:
                        events[field] = []
                    events.setdefault(field, []).extend(values)
                correction_pending = False

    updates = {}
    for field, values in events.items():
        positives = {value for value, denied in values if not denied}
        negatives = {value for value, denied in values if denied}
        if len(positives) > 1 or positives & negatives:
            updates[field] = ExplicitValue(None, conflict=True)
            if field=='reason' and len(positives)>1:
                notices.append('是破损、污渍还是尺码问题？')
        elif positives:
            updates[field] = ExplicitValue(next(iter(positives)))
        elif field in previous and previous[field].value in negatives:
            updates[field] = ExplicitValue(None)
    body_events = {field: [value for value, denied in events.get(field, [])
                          if value is not None and not denied]
                   for field in ('height_cm', 'weight_kg')}
    if (all(len(values) >= 2 for values in body_events.values())
            and any(updates.get(field, ExplicitValue(None)).conflict for field in body_events)):
        notices.insert(0, BODY_OWNER_QUESTION)
    if pending_weights and 'weight_kg' not in updates:
        notices.append(f'{pending_weights[-1]:g} 是斤还是公斤？')
    return updates, list(dict.fromkeys(notices))
