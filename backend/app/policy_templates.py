"""Drafts from the supplied 2026-12-01 policy. Reading never publishes them."""
from copy import deepcopy

SOURCE='用户提供SDD主文档7.4/7.5，2026-12-01；规则模板待管理员核对发布'

def condition(field,value,op='eq'):return dict(field=field,op=op,value=value)

def templates():
    rows=[]
    common=[condition('tag_intact',True),condition('wash_label_removed',False),condition('washed',False)]
    ordinary=[condition('days_since_delivery',[0,7],'between'),*common,condition('original_condition',True)]
    def add(key,title,action,conditions,body,*,inner=False,effect='allow',manual=False,ordinary_rule=False):
        fields={c['field'] for c in conditions}
        deny=[f for f in ('washed','wash_label_removed','tag_intact','days_since_delivery','tried_on','packaging_intact') if f in fields]
        rows.append(dict(key=key,data=dict(title=title,kind='policy',product_id=None,body=body,source=SOURCE,effective_at='2026-11-30T16:00:00Z',policy=dict(action=action,combine='all',conditions=conditions,exceptions=[],scope='inner' if inner else 'general',priority=100 if inner else 0,effect=effect,deny_on=deny if effect=='allow' else [],review_on=['original_condition'] if ordinary_rule else [],reviewed=False,auto_decision=False,review_note=''))))
        if manual:
            rows[-1]['data']['policy']['requires_manual']=True
            rows[-1]['data']['body']+=' 条款范围需人工核实，本模板不启用自动资格判断。'
    add('shop-return','七天无理由退货','return_goods',[condition('reason',['other','size_mismatch'],'in'),*ordinary],
        '根据买家提供的签收时间，7个自然日内、吊牌完整、未拆洗标、未下水洗涤、保持原样，可申请退货。已下水即不支持；吊牌在也不能覆盖洗涤排除。影响二次销售需人工核实。运费与时限待确认。',ordinary_rule=True)
    add('shop-size','尺码换货','exchange',[condition('reason','size_mismatch'),*ordinary],
        '尺码不合，在买家提供的签收时间7个自然日内、吊牌完整、未拆洗标、未下水、保持原样，可申请换码。无需破损照片，不代表有库存或已建单。运费与时限待确认。',ordinary_rule=True)
    for action in ('return_goods','exchange'):
        for defect,label in [('damage','破损或开线'),('stain','污渍')]:
            add('shop-'+action+'-'+defect,label+('退货' if action=='return_goods' else '换货'),action,
                [condition('reason',defect),*common,condition(defect,True),condition('has_clear_photo',True)],
                f'照片可辨{label}且有具体位置与现象，吊牌完整、未下水、未拆洗标，可申请本项售后。不判断成因或责任，印花与阴影不能作污渍证据。运费与时限待确认。')
    add('inner-no-reason','内搭非质量退货例外','return_goods',[condition('reason',['other','size_mismatch'],'in')],
        '内搭属贴身衣物，非质量问题不支持七天无理由退货。质量问题破损、污渍、开线凭清晰照片可申请退货；买家坚持退货转人工。',inner=True,effect='deny')
    for defect,label in [('damage','破损或开线'),('stain','污渍')]:
        add('inner-return-'+defect,'内搭质量退货-'+label,'return_goods',
            [condition('reason',defect),*common,condition(defect,True),condition('has_clear_photo',True)],
            f'内搭非质量问题不支持七天无理由。质量问题照片可辨{label}且有具体位置与现象、吊牌完整、未下水、未拆洗标，可申请退货。不认定责任，费用时限待确认。',inner=True)
    add('inner-size','内搭仅换码','exchange',[condition('reason','size_mismatch'),*common,condition('tried_on',False),condition('packaging_intact',True)],
        '内搭仅支持换码，须未试穿、吊牌与包装完整、未下水、未拆洗标。已试穿或已下水不支持；不能承诺库存或办理完成。',inner=True)
    add('inner-other','内搭非换码诉求','exchange',[condition('reason','other')],
        '内搭仅支持符合条件的换码，非换码诉求请联系人工。',inner=True,effect='deny')
    add('inner-quality-exchange','内搭质量换货范围待核实','exchange',[condition('reason',['damage','stain'],'in')],
        '内搭质量问题可凭清晰照片申请退货；质量问题换货与仅换码条款的适用范围需人工核实。',inner=True,manual=True)
    return deepcopy(rows)
