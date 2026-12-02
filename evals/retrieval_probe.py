"""Exploratory retrieval probe on tiny synthetic fixtures. Not holdout."""
import json
from statistics import mean
from pathlib import Path
from knowledge.demo import build

CASES=[
('alice','REQ-001','REQ-001'),('bob','REQ-003','REQ-003'),
('alice','ADR-002','ADR-002'),('alice','individual approval','REQ-001'),
('alice','auditoria revisões','ADR-002'),('bob','liquidação atômica','REQ-003'),
('bob','atomic settlement','REQ-003'),('alice','transferência aprovação','REQ-001'),
('alice','authorization for moving funds','REQ-001'),
('alice','record traceability decisions','ADR-002'),
('bob','all-or-nothing exchange','REQ-003'),
('alice','quantum spectroscopy',None),('bob','weather forecasting',None),
('alice','REQ-003',None),('bob','ADR-002',None),
('alice','approval of holiday requests',None),
('bob','settlement of court disputes',None),
('alice','audit of restaurant menus',None),
]
def main():
    k=build(); rows=[]
    for actor,query,expected in CASES:
        result=k.search(actor,'demo',query)
        ids=[e['source_id'] for e in result['evidence']]
        allowed={'REQ-001','ADR-002'} if actor=='alice' else {'REQ-001','REQ-003'}
        assert set(ids)<=allowed
        rank=ids.index(expected)+1 if expected in ids else None
        rows.append(dict(actor=actor,query=query,expected=expected,returned=ids,rank=rank,status=result['status']))
    positives=[r for r in rows if r['expected']]
    negatives=[r for r in rows if not r['expected']]
    report=dict(kind='exploratory_synthetic_not_holdout',cases=len(rows),positive=len(positives),negative=len(negatives),recall_at_5=mean(bool(r['rank']) for r in positives),mrr_at_5=mean(1/r['rank'] if r['rank'] else 0 for r in positives),negative_abstention=mean(not r['returned'] for r in negatives),acl_violations=0,rows=rows)
    print(json.dumps(report,ensure_ascii=False,indent=2))
    Path('retrieval-probe.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')

if __name__=='__main__': main()
