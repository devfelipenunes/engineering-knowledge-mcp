"""Compare lexical, multilingual semantic and hybrid ranking on R01 probe.
Same tiny synthetic dataset; exploratory only, no holdout or claims of generalization.
"""
import json
from pathlib import Path
from statistics import mean
from sentence_transformers import SentenceTransformer
from huggingface_hub import model_info
from knowledge.demo import build
from knowledge.core import words
from evals.retrieval_probe import CASES

MODEL='sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2'
def main():
    revision=model_info(MODEL).sha
    model=SentenceTransformer(MODEL,revision=revision,device='cpu')
    k=build()
    queries=model.encode([q for _,q,_ in CASES],normalize_embeddings=True)
    rows=[]
    # Fixed experimental floors, not calibrated and not a release gate.
    for (actor,query,expected),qv in zip(CASES,queries):
        docs=k.search(actor,'demo','REQ-001 ADR-002 REQ-003',20)['evidence']
        ids=[d['source_id'] for d in docs]
        assert set(ids)<=({'REQ-001','ADR-002'} if actor=='alice' else {'REQ-001','REQ-003'})
        dv=model.encode([d['excerpt'] for d in docs],normalize_embeddings=True)
        exact=[i for i,d in enumerate(docs) if d['source_id'].casefold() in words(query)]
        lex=sorted([(i,len(set(words(query))&set(words(d['source_id']+' '+d['excerpt'])))) for i,d in enumerate(docs)],key=lambda x:-x[1])
        dense=sorted([(i,float(v@qv)) for i,v in enumerate(dv)],key=lambda x:-x[1])
        ll=[i for i,s in lex if s>0]; dd=[i for i,s in dense if s>=0.45]
        ranks={i:sum(1/(60+lst.index(i)+1) for lst in (ll,dd) if i in lst) for i in set(ll+dd)}
        hybrid=sorted(ranks,key=lambda i:(i not in exact,-ranks[i],i))
        # Explicit identifiers override semantic neighbors.
        if exact: hybrid=exact
        rows.append(dict(actor=actor,query=query,expected=expected,lexical=[ids[i] for i in ll],semantic=[ids[i] for i in dd],hybrid=[ids[i] for i in hybrid],semantic_scores={ids[i]:s for i,s in dense}))
    report=dict(model=MODEL,model_revision=revision,dimension=model.get_sentence_embedding_dimension(),cases=len(rows),threshold=0.45,methods={})
    for method in ('lexical','semantic','hybrid'):
        positives=[r for r in rows if r['expected']]
        negatives=[r for r in rows if r['expected'] is None]
        ranks=[r[method].index(r['expected'])+1 if r['expected'] in r[method] else 0 for r in positives]
        report['methods'][method]=dict(recall_at_5=mean(0<r<=5 for r in ranks),mrr_at_5=mean(1/r if 0<r<=5 else 0 for r in ranks),negative_abstention=mean(not r[method] for r in negatives))
    report['rows']=rows
    print(json.dumps(report,ensure_ascii=False,indent=2))
    Path('semantic-probe.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
if __name__=='__main__': main()
