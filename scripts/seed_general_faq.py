"""Seed reviewed general guidance via the application's draft/publication services."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]

# These are general explanations, never approved body-to-size recommendation rules.
FAQS = [
    {
        'title': '身高体重怎么量',
        'question': '身高和体重怎样量比较准呀？',
        'synonyms': ['怎么量身高体重', '量身高要穿鞋吗', '什么时候称体重'],
        'body': '建议晨起裸脚靠墙站直测量身高，目视前方；体重可在晨起空腹、穿轻薄衣物时测量，尽量保持每次测量条件一致。身高体重是该款已审核尺码规则的核对输入，能否给出推荐码取决于数据是否落在该款区间内；数据超出区间、只有成衣表或规则未覆盖时，需补充胸围或转人工核实。',
    },
    {
        'title': '胸围测量方法',
        'question': '胸围自己怎么量啊？',
        'synonyms': ['胸围量哪里', '软尺怎么量胸围', '胸围要吸气量吗'],
        'body': '用软尺经过腋下、胸部最丰满处水平绕一圈，保持自然站姿和自然呼吸。软尺贴合身体但不勒紧，不刻意吸气或收胸。这是人体胸围，不能直接等同成衣胸围，也不能仅凭一个胸围数值确定码数。',
    },
    {
        'title': '腰围臀围测量方法',
        'question': '腰围和臀围应该量哪个位置？',
        'synonyms': ['腰围怎么量', '臀围怎么量', '量腰臀软尺要拉紧吗'],
        'body': '腰围在自然腰线、躯干较细处水平绕一圈；臀围在臀部最丰满处水平绕一圈。自然站立，软尺贴合但不勒紧、不留明显空隙，避免收腹。若商品注明其他测量位置，以该款说明为准，人体围度不直接对应某个码数。',
    },
    {
        'title': '成衣与人体尺寸区别',
        'question': '尺码表上的胸围就是我自己的胸围吗？',
        'synonyms': ['平铺尺寸和人体尺寸一样吗', '半围和全围有什么区别', '衣服留量是什么意思'],
        'body': '成衣尺寸是衣服平铺后的测量值，人体尺寸是身体测量值。先确认表中标的是半围还是全围，不能默认平铺宽度就是一圈围度。穿着还需要考虑留量、版型和面料弹性；成衣表不能精确换算人体范围或直接推出推荐码数。',
    },
    {
        'title': '尺码表怎么看',
        'question': '衣服尺码表我看不懂，应该看哪几项？',
        'synonyms': ['尺寸表怎么看', '尺码表单位是什么', '成衣尺寸误差怎么看'],
        'body': '先确认该款尺码表的测量部位、测量方式及单位厘米，再查看衣长、胸围、肩宽等已有字段，注意半围与全围口径。人工测量存在公差，具体公差以该款标注为准。不同款不能套用同一码数，只有成衣表时不能推算人体适用范围。',
    },
    {
        'title': '版型偏大偏小怎么看',
        'question': '这件衣服偏大还是偏小呀？',
        'synonyms': ['这个款版型怎么样', '衣服是不是偏码', '别款穿着合适这款也行吗'],
        'body': '请先确认具体商品，查看该款商品资料中的合身、宽松等版型描述及已发布尺码规则，再结合个人数据核对。不同款的剪裁、面料弹性和留量不同，不能把一款偏大或偏小的结论套到另一款；资料未说明时不猜测偏码。',
    },
    {
        'title': '选码为何需要身体数据',
        'question': '我186，67公斤，穿多大码？',
        'synonyms': ['186 67kg', '一米八六 六十七公斤', '个子高偏瘦选什么码', '为什么还要问胸围', '身高体重给了就能定码吗'],
        'body': '请先确认是哪一款商品，再按该款已审核的规则核对身高、体重或胸围。不同规则需要的信息不同，缺少关键信息时不能猜测，最多追问两条必要信息。提供身体数据也不保证一定能定码；无匹配规则、数据超出区间或只有成衣表时，需人工核实。',
    },
    {
        'title': '棉质衣物护理',
        'question': '棉衣服平时怎么洗怎么晾？',
        'synonyms': ['棉质怎么保养', '纯棉可以暴晒吗', '棉衣要深浅分开洗吗'],
        'body': '先查看该款洗标和商品护理说明；允许水洗的棉质衣物通常可用冷水、翻到反面轻柔清洗，深浅色分开。晾晒时避免暴晒，减少用力拧绞。特殊染色、装饰或混纺款以该款要求为准，不据此承诺不缩水、不变形或不掉色。',
    },
    {
        'title': '羊毛混纺衣物护理',
        'question': '羊毛大衣能机洗吗，平时怎么保养？',
        'synonyms': ['羊毛怎么洗', '混纺外套怎么保养', '我这件外套怎么保养', '羊毛衣物怎么防虫'],
        'body': '先确认该款面料和洗标，不凭“外套”判断护理方式。羊毛及含羊毛混纺通常优先考虑专业干洗，具体以洗标为准，不默认可机洗；允许水洗的款式应轻柔处理、平铺阴干。收纳前保持清洁干燥并注意防虫，不承诺不会起球或变形。',
    },
    {
        'title': '牛仔衣物护理',
        'question': '牛仔裤怎么洗才能好好保养？',
        'synonyms': ['牛仔怎么保养', '牛仔裤要经常洗吗', '牛仔反面晾还是正面晾'],
        'body': '以该款洗标为准，牛仔衣物可减少不必要的清洗，清洗时翻到反面并与浅色衣物分开，洗后阴干。避免频繁摩擦及长时间浸泡，以减少掉色影响。染色面料可能存在浮色或摩擦掉色，不能承诺永不掉色。',
    },
    {
        'title': '退换申请流程',
        'question': '我想退换怎么弄，退换要几天？',
        'synonyms': ['退换流程怎么走', '怎么申请退货换货', '退换要几天', '退换运费谁出'],
        'body': '请在本会话说明具体商品、订单和退换诉求，再由人工核实相关事实，按当前已发布且适用的政策处理。通用流程不等于已获准退换，也不代表已完成办理；处理时限、运费及其他安排须经人工核实，不承诺必退、到账或赔偿。',
    },
    {
        'title': '客服时段与人工接入',
        'question': '客服现在在吗，怎么找人工？',
        'synonyms': ['人工客服几点上班', '什么时候有人接待', '怎么转人工客服', '客服在线时间'],
        'body': '客服时段和人工接入安排以店铺当前配置为准，可在本会话提出人工协助诉求。若未配置或无法确认服务时段，应明确说明尚无可确认的接入时间，不编造上班时间，也不承诺立即接入或具体等待时长。',
    },
]


def drafts():
    from app.contracts import KnowledgeDraft
    effective = datetime.now(timezone.utc)
    return [KnowledgeDraft(kind='faq', product_id=None, source='通用说明',
                           effective_at=effective, **entry) for entry in FAQS]


def local_builder(db):
    # No Settings/.env or cloud client; the pinned local weights cannot download.
    os.environ['HF_HUB_OFFLINE'] = '1'
    os.environ['TRANSFORMERS_OFFLINE'] = '1'
    from app.embedding import LocalEmbedding
    from app.indexing import IndexService
    from fastapi import HTTPException
    embedding = LocalEmbedding(ROOT / 'data/models/bge-small-zh-v1.5')
    embedding.warmup()
    if embedding.state != 'ready':
        raise HTTPException(503, 'index_prepare_failed')
    return IndexService(db, embedding).prepare


def seed(db, *, no_publish=False, builder_factory=None):
    """Reuse the same save/publish services as admin knowledge management."""
    from sqlalchemy import select
    from app import storage as s
    from app.knowledge import save_knowledge
    from app.publication import publish
    from fastapi import HTTPException

    entries = drafts()
    report = {'created': 0, 'published': 0, 'skipped': 0, 'failed': 0,
              'pending': len(entries), 'mode': 'draft' if no_publish else 'publish', 'items': []}
    with db.transaction() as c:
        existing = {p['title'] for p in c.execute(select(s.knowledge.c.payload)).scalars()}
    builder = None
    if not no_publish and any(e.title not in existing for e in entries):
        try:
            builder = (builder_factory or local_builder)(db)
        except HTTPException as exc:
            report.update(error=str(exc.detail), hint='可加 --no-publish 仅保存草稿，再由管理员在页面发布。')
            return report

    for entry in entries:
        # A single locked transaction covers title lookup + draft + creation audit.
        with db.transaction() as c:
            c.exec_driver_sql('BEGIN IMMEDIATE')
            titles = {p['title'] for p in c.execute(select(s.knowledge.c.payload)).scalars()}
            if entry.title in titles:
                report['skipped'] += 1
                report['items'].append({'title': entry.title, 'status': 'skipped'})
                continue
            result = save_knowledge(db, entry, connection=c)
            s.insert(c, s.audit_events, actor='script:seed_general_faq',
                     action='knowledge_create', object_id=result['id'],
                     payload={'source': 'seed_general_faq', 'version': result['draft_version']})
        report['created'] += 1
        item = {'title': entry.title, 'id': result['id'], 'status': 'draft'}
        report['items'].append(item)
        if no_publish:
            continue
        try:
            published = publish(db, result['id'], builder)
        except HTTPException as exc:
            report['failed'] += 1
            item['error'] = str(exc.detail)
            report.update(error=str(exc.detail), hint='失败条目仍为草稿；可在管理员页面检查并发布，脚本重跑不会覆盖已有标题。')
            break
        with db.transaction() as c:
            s.insert(c, s.audit_events, actor='script:seed_general_faq',
                     action='knowledge_publish', object_id=result['id'],
                     payload={'source': 'seed_general_faq', 'version': published['version']})
        item['status'] = published['status']
        report['published'] += 1
    report['pending'] = len(entries) - report['created'] - report['skipped']
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description='按标题幂等新增12条通用FAQ；默认发布使用本地BGE，不调用云模型。')
    parser.add_argument('--database', type=Path, help='必须显式指定写入库；不读取.env或DATABASE_PATH，不默认写日常库。')
    parser.add_argument('--dry-run', action='store_true', help='只打印12条候选，不打开数据库、不加载模型。')
    parser.add_argument('--no-publish', action='store_true', help='只存draft；无本地模型或遇到503 index_prepare_failed时可用，再由管理员页面发布。')
    args = parser.parse_args(argv)
    if args.dry_run:
        print(json.dumps({'mode': 'dry_run', 'rows': len(FAQS), 'writes': 0,
                          'items': [{'kind': 'faq', 'product_id': None, 'source': '通用说明', **e} for e in FAQS]}, ensure_ascii=False, indent=2))
        return 0
    if args.database is None:
        parser.error('写入必须显式传 --database；只查看条目可用 --dry-run。')
    sys.path.insert(0, str(ROOT / 'backend'))
    from app.local_runtime import RuntimeLease, RuntimeBusy
    from app.storage import Database
    try:
        with RuntimeLease(args.database):
            db = Database(args.database)
            try:
                db.migrate()
                report = seed(db, no_publish=args.no_publish)
            finally:
                db.close()
    except RuntimeBusy as exc:
        report = {'error': str(exc), 'created': 0}
    print(json.dumps({'database': str(args.database.resolve()), **report}, ensure_ascii=False, indent=2))
    return 1 if report.get('error') else 0


if __name__ == '__main__':
    raise SystemExit(main())
