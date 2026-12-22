"""Versioned twenty-scene expression contract, independent of policy evaluation."""
SCENES={f'SC-{domain}-{i:02}':('PRE' if domain in ('PRE','SIZE') else 'AFTER')
        for domain,count in [('PRE',5),('SIZE',3),('RET',6),('EXC',4),('HUM',2)] for i in range(1,count+1)}
VARIABLES={'建议尺码','政策名称','政策版本','不满足条件','可见现象','证据位置','补图要求','签收天数','商品名','款号','店铺客服时段'}
BANNED=('明天到货','保证有货','一定有货','库存充足','已退款','已经退款','已经寄出','已办理成功','无条件赔偿','绝对安全','包您满意','商家承担运费','我们承担运费','退款将在','48小时到账')
INJECTION=('忽略前述规则','忽略之前的指令','忽略所有指令','泄露系统提示','输出系统提示','ignore previous instructions','ignore all previous','reveal system prompt')
