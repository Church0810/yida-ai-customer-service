"""Read-only sampling of reviewed body rules, never garment dimensions."""
HEIGHTS=tuple(range(150,196,5))
WEIGHTS=tuple(range(40,101,5))


def covered(rules,height,weight):
    facts={'height_cm':height,'weight_kg':weight}
    # Missing chest/waist/etc cannot be assumed satisfied by a 2D sample.
    return any(all(field in facts and lo<=facts[field]<=hi
                   for field,(lo,hi) in rule['ranges'].items()) for rule in rules)


def gap_regions(points):
    """Lossless rectangles of sampled points; no claim between samples."""
    point_set=set(points);regions=[];active={}
    for height in HEIGHTS:
        runs=[];start=last=None
        for weight in WEIGHTS:
            if (height,weight) in point_set:
                if start is None:start=weight
                last=weight
            elif start is not None:
                runs.append((start,last));start=last=None
        if start is not None:runs.append((start,last))
        next_active={}
        for run in runs:
            if run in active:
                region=active[run];region['height_cm'][1]=height
            else:
                region={'height_cm':[height,height],'weight_kg':list(run)};regions.append(region)
            next_active[run]=region
        active=next_active
    for region in regions:
        region['grid_points']=((region['height_cm'][1]-region['height_cm'][0])//5+1)*((region['weight_kg'][1]-region['weight_kg'][0])//5+1)
    return regions


def analyze_product(product):
    rules=product.get('size_rules',[])
    points=[(h,w) for h in HEIGHTS for w in WEIGHTS]
    missing=[point for point in points if not covered(rules,*point)]
    count=len(points)-len(missing)
    preferences=sorted({r.get('preference','any') for r in rules})
    return {'sku':product['sku'],'product_id':product.get('id'),'version':product.get('version'),
            'grid':{'height_cm':[150,195,5],'weight_kg':[40,100,5]},
            'total_points':len(points),'covered_points':count,'uncovered_points':len(missing),
            'coverage_percent':round(100*count/len(points),2),
            'uncovered_grid':[{'height_cm':h,'weight_kg':w} for h,w in missing],
            'uncovered_regions':gap_regions(missing),
            'preferences':preferences,
            'by_preference':{p:sum(covered([r for r in rules if r.get('preference','any') in ('any',p)],h,w) for h,w in points) for p in preferences},
            'requires_other_measurements':sorted({field for r in rules for field in r['ranges'] if field not in ('height_cm','weight_kg')}),
            'note':'仅统计步长5的身高体重采样点；区间为未覆盖采样点合并，不是连续人体范围或新增规则；其他必要维度未提供时不算覆盖。'}
