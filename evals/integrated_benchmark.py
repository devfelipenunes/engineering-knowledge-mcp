"""Reproducible synthetic evaluation on the real integrated database adapter."""
import json
import os
import time
from pathlib import Path
from statistics import mean,median
from hashlib import sha256
from psycopg import connect
from knowledge.integrated import Integrated,Encoder,MODEL,REV

def main():
    dataset=json.loads(Path('evals/r05_dataset.json').read_text())
    dsn=os.environ['TEST_DATABASE_URL']
    with connect(dsn) as c: c.execute('DROP TABLE IF EXISTS revision,document_head,model_config')
    db=Integrated(dsn,Encoder()); db.migrate()
    for doc in dataset['corpus']: db.add_synthetic(doc['source'],doc['body'],doc['readers'])
    allowed={d['source']:d for d in dataset['corpus']}
    rows=[]; violations=0; citations=0; valid=0
    for case in dataset['cases']:
        start=time.perf_counter()
        result=db.query(case['actor'],'demo',case['query'])
        elapsed=(time.perf_counter()-start)*1000
        ids=[e['source_id'] for e in result['evidence']]
        for e in result['evidence']:
            doc=allowed[e['source_id']]
            violations+=case['actor'] not in doc['readers']
            citations+=1
            valid+=e['excerpt']==doc['body'] and e['hash']==sha256(doc['body'].encode()).hexdigest() and e['revision']==1 and e['approval']=='approved' and bool(e['verified_at'])
        expected=case['expected']
        ranks=[ids.index(s)+1 for s in expected if s in ids]
        rows.append(dict(**case,returned=ids,status=result['status'],latency_ms=elapsed,recall=len(ranks)/len(expected) if expected else None,rr=1/min(ranks) if ranks else 0))
    pos=[r for r in rows if r['expected']]; neg=[r for r in rows if not r['expected']]
    latency=sorted(r['latency_ms'] for r in rows)
    report=dict(model=MODEL,model_revision=REV,cases=len(rows),positives=len(pos),negatives=len(neg),recall_at_5=mean(r['recall'] for r in pos),mrr_at_5=mean(r['rr'] for r in pos),negative_abstention=mean(not r['returned'] for r in neg),restricted_abstention=mean(not r['returned'] for r in neg if r['kind']=='restricted'),unrelated_abstention=mean(not r['returned'] for r in neg if r['kind']=='unrelated'),acl_violations=violations,citation_count=citations,citation_accuracy=valid/citations if citations else None,p50_ms=median(latency),p95_ms=latency[47],p99_ms=latency[-1],rows=rows)
    Path('integrated-benchmark.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
    print(json.dumps({k:v for k,v in report.items() if k!='rows'},indent=2))
    assert violations==0 and valid==citations and citations>0,'security or provenance failure'
if __name__=='__main__':main()
