from .core import Knowledge, Principal, Revision

def build():
    identities={n:Principal(n,frozenset([r]),frozenset(['demo'])) for n,r in [('researcher','submit'),('reviewer','approve'),('publisher','publish'),('alice','read'),('bob','read')]}
    k=Knowledge(identities,['synthetic://fixture'])
    for source,text,readers in [('REQ-001','A transferência exige aprovação individual. Transfer requires individual approval.',{'alice','bob'}),('ADR-002','A auditoria registra identificadores e revisões. Audit records identifiers and revisions.',{'alice'}),('REQ-003','Settlement is atomic. A liquidação é atômica.',{'bob'})]:
        key=k.submit('researcher',Revision('demo',source,1,'section-1',text,'researcher',frozenset(readers),'demo','synthetic://fixture'))
        k.approve('reviewer',key)
        k.publish('publisher',key)
    return k
