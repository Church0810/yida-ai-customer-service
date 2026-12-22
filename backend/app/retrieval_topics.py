"""Conservative clothing attribute support. Aliases identify requested properties.

A shared noun such as clothing or fabric never establishes an unsupported lab
rating. This is a deterministic retail vocabulary, not a learned answer key.
"""
import re

MACHINE_WASH=r'洗衣机|机[洗冼]'
SPIN_DRY=r'脱水|甩干|甩水'

TOPICS={
 'fabric':r'面料|材质|纤维|成分|棉|氨纶|莫代尔|羊毛',
 'color':r'颜色|色号|配色',
 'silhouette':r'版型|廓形|剪裁|高腰|中腰|低腰|直筒|落肩|长款|短款|中长|修身|合身|宽松',
 'stretch':r'弹性|弹力|拉伸|微弹',
 'lining':r'内里|衬布|衬里|双层|里衬|内衬|里布',
 'pocket':r'口袋|袋口|裤兜|能装东西的兜',
 'care':rf'洗涤|清洗|洗坏|手洗|{MACHINE_WASH}|{SPIN_DRY}|干洗|洗护|护理|漂白|烘干|烘吗|晾晒|暴晒|太阳|熨|脏了.{{0,8}}洗',
 # A generic care mention is not a machine-wash or spin-drying instruction.
 'machine_wash':MACHINE_WASH,
 'spin_dry':SPIN_DRY,
 'weight':r'克重|每平方米.{0,4}克|面料重量',
 'waterproof':r'防水|水压|水柱',
 'uv':r'防晒|紫外线|UPF',
 'abrasion':r'耐磨|耐磨次数',
 'pilling':r'起球',
 'antibacterial':r'抗菌',
 'formaldehyde':r'甲醛',
 'static':r'静电',
 'fire':r'阻燃',
 'spin':r'转速',
 'shrink':r'缩水率|缩水百分|缩水.{0,5}百分',
 'package_weight':r'毛重|包裹.{0,6}公斤',
 'package_dimensions':r'包装盒|包装.{0,4}长宽高',
 'button':r'纽扣|扣子',
 'zipper_brand':r'拉链.{0,8}品牌|拉锁.{0,8}牌子',
 'stitch':r'针距|缝线.{0,5}毫米',
 'factory':r'产地|工厂|制造商|生产厂家',
 'batch':r'批次|生产编号',
 'certification':r'认证|染料|欧盟',
 'colorfast':r'色牢度',
 'medical':r'医疗|压力衣',
 'wireless':r'无线|蓝牙|连接网络',
}
SPECIFIC={'weight','waterproof','uv','abrasion','pilling','antibacterial','formaldehyde','static','fire','spin','shrink',
          'package_weight','package_dimensions','button','zipper_brand','stitch','factory','batch','certification','colorfast','medical','wireless'}


def requested_topics(query):
    keys={key for key,pattern in TOPICS.items() if re.search(pattern,query,re.I)}
    # A specific laboratory or production property is not generic fabric/care.
    return keys & SPECIFIC or keys


def supported(query,record):
    # Rule/measurement questions need complete policies, not fact-attribute gates.
    if re.search(r'退|换|政策|尺码|选码|胸围|腰围|身高|体重',query):return True
    keys=requested_topics(query)
    if not keys:return True
    source=' '.join(str(record.get(key) or '') for key in ('title','body','question'))
    return all(re.search(TOPICS[key],source,re.I) for key in keys)


def supports_direct_answer(query,record):
    # A matching title or question is not evidence in the answer body.
    keys=requested_topics(query)
    return bool(keys) and all(re.search(TOPICS[key],record.get('body') or '',re.I) for key in keys)
