import re,sys
from sexp import parse, find, first
from design import PARTS
from paths import BUILD
n=parse(open(BUILD + 'net.net', encoding='utf-8').read())[0]
nets=first(n,'nets')
got={}
for net in find(nets,'net'):
    name=first(net,'name')[1].strip('"')
    for nd in find(net,'node'):
        ref=first(nd,'ref')[1].strip('"'); pin=first(nd,'pin')[1].strip('"')
        got[(ref,pin)]=name
bad=0
for ref,(lid,val,fp,pm,ex) in PARTS.items():
    for p,net in pm.items():
        g=got.get((ref,p))
        if net is None:
            if g and not g.startswith('unconnected'): print('NC but',ref,p,g); bad+=1
        else:
            gg=(g or '').lstrip('/')
            if gg!=net: print('MISMATCH',ref,p,'want',net,'got',g); bad+=1
print('mismatches',bad)
# net sizes
from collections import Counter
c=Counter(v for v in got.values() if not v.startswith('unconnected'))
print(sorted(c.items()))
