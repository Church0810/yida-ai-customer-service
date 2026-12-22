"""Inspect size-rule coverage using SELECT on a mode=ro SQLite connection."""
import argparse
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
from datetime import datetime,timezone,timedelta

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'backend'))
from app.size_coverage import analyze_product


def product_snapshot(database):
    path=Path(database).resolve(strict=True)
    with sqlite3.connect(path.as_uri()+'?mode=ro',uri=True) as connection:
        connection.execute('PRAGMA query_only=ON')
        connection.row_factory=sqlite3.Row
        rows=[dict(row) for row in connection.execute('SELECT * FROM products ORDER BY id')]
    digest=hashlib.sha256(json.dumps(rows,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    products=[{**json.loads(row['payload']),'id':row['id'],'sku':row['sku'],'version':row['version']} for row in rows]
    return products,digest


def main():
    parser=argparse.ArgumentParser(description='只读检查审核选码规则覆盖；不读密钥、不加载模型、不迁移或修改数据库。')
    parser.add_argument('--database',type=Path,default=ROOT/'data/wardrobe.db',help='SQLite来源，始终以 mode=ro 打开')
    parser.add_argument('--sku',help='只检查指定SKU；默认检查YD-001至YD-006')
    parser.add_argument('--output',type=Path,default=ROOT/'docs/verification/size-rule-gap-20261207.json')
    args=parser.parse_args()
    products,before=product_snapshot(args.database)
    skus=[args.sku] if args.sku else [f'YD-{i:03}' for i in range(1,7)]
    selected=[p for sku in skus for p in products if p['sku']==sku]
    absent=[sku for sku in skus if not any(p['sku']==sku for p in selected)]
    if absent:parser.error('product_not_found: '+','.join(absent))
    reports=[analyze_product(product) for product in selected]
    _,after=product_snapshot(args.database)
    report={'mode':'read_only_size_rule_gap','generated_at':datetime.now(timezone(timedelta(hours=8))).isoformat(),
            'database':str(args.database.resolve()),'products_sha256_before':before,'products_sha256_after':after,
            'products_unchanged':before==after,'model_calls':0,'products':reports}
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False,indent=2))
    return 0 if before==after else 1


if __name__=='__main__':raise SystemExit(main())
