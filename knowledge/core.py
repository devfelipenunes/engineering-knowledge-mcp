"""Synthetic-only governed retrieval reference."""
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from hashlib import sha256
from collections import Counter
from threading import RLock
from uuid import uuid4
import math
import re

def words(text):
    return re.findall(r'[\w]+(?:-[\w]+)*', text.casefold())

def vector(text):
    return Counter(int.from_bytes(sha256(t.encode()).digest()[:4], 'big') % 256 for t in words(text))

def cosine(a,b):
    d=math.sqrt(sum(v*v for v in a.values())*sum(v*v for v in b.values()))
    return sum(v*b.get(k,0) for k,v in a.items())/d if d else 0

@dataclass(frozen=True)
class Principal:
    subject: str
    roles: frozenset[str]
    projects: frozenset[str]

@dataclass(frozen=True)
class Revision:
    project: str
    source: str
    revision: int
    locator: str
    text: str
    owner: str
    readers: frozenset[str]
    scope: str
    origin: str
    state: str='proposed'
    approver: str=''
    verified_at: str=''
    conflicts: tuple[str,...]=()

    @property
    def digest(self):
        return sha256(self.text.encode()).hexdigest()

class Knowledge:
    def __init__(self, principals, allowed_origins):
        self.principals=dict(principals)
        self.allowed_origins=frozenset(allowed_origins)
        self._records={}
        self._active={}
        self._lock=RLock()
        self.audit=[]

    def _permit(self, actor, role, project):
        p=self.principals.get(actor)
        if not p or role not in p.roles or project not in p.projects:
            raise PermissionError('access_not_confirmed')
        return p

    def submit(self, actor, item):
        with self._lock:
            self._permit(actor,'submit',item.project)
            if item.origin not in self.allowed_origins or item.owner!=actor:
                raise PermissionError('unverified_origin')
            if item.state!='proposed' or item.approver or item.verified_at or not item.text.strip() or len(item.text)>4000 or item.revision<1:
                raise ValueError('invalid_revision')
            key=item.project,item.source,item.revision
            if key in self._records:
                old=self._records[key]
                if replace(old,state='proposed',approver='',verified_at='')==item:
                    return key
                raise ValueError('immutable_revision')
            self._records[key]=item
            self.audit.append(('submit',actor,key))
            return key

    def approve(self,actor,key):
        with self._lock:
            self._permit(actor,'approve',key[0])
            r=self._records[key]
            if r.state!='proposed' or r.owner==actor:
                raise PermissionError('invalid_approval')
            self._records[key]=replace(r,state='approved',approver=actor,verified_at=datetime.now(timezone.utc).isoformat())
            self.audit.append(('approve',actor,key))

    def publish(self,actor,key):
        with self._lock:
            self._permit(actor,'publish',key[0])
            r=self._records[key]
            current=self._active.get(key[:2],0)
            if r.state!='approved' or actor in (r.owner,r.approver) or key[2]<=current:
                raise PermissionError('invalid_publication')
            if current:
                prev=(*key[:2],current)
                if self._records[prev].state=='published':
                    self._records[prev]=replace(self._records[prev],state='superseded')
            self._records[key]=replace(r,state='published')
            self._active[key[:2]]=key[2]
            self.audit.append(('publish',actor,key))

    def revoke(self,actor,key):
        with self._lock:
            self._permit(actor,'publish',key[0])
            self._records[key]=replace(self._records[key],state='revoked')
            self.audit.append(('revoke',actor,key))

    def _eligible(self,actor,r):
        p=self.principals.get(actor)
        return bool(p and 'read' in p.roles and r.project in p.projects and actor in r.readers and r.state=='published' and self._active.get((r.project,r.source))==r.revision)

    @staticmethod
    def _evidence(r):
        return dict(project_id=r.project,source_id=r.source,revision=r.revision,locator=r.locator,excerpt=r.text,hash=r.digest,origin=r.origin,approval='approved',scope=r.scope,verified_at=r.verified_at,approval_by=r.approver)

    @staticmethod
    def _result(status,evidence=()):
        return dict(status=status,evidence=list(evidence),trace_id=str(uuid4()))

    def search(self,actor,project,query,top_k=5,scope=None):
        if type(top_k)!=int or not 1<=top_k<=20 or not query.strip() or len(query)>1000:
            raise ValueError('invalid_query')
        with self._lock:
            try: self._permit(actor,'read',project)
            except PermissionError: return self._result('access_not_confirmed')
            candidates=[r for r in self._records.values() if r.project==project and self._eligible(actor,r) and (scope is None or scope==r.scope)]
            q=set(words(query)); qv=vector(query)
            lex=[(r,len(q & set(words(r.source+' '+r.text)))) for r in candidates]
            vec=[(r,cosine(qv,vector(r.source+' '+r.text))) for r in candidates]
            matching={r for r,s in lex if s>0}
            ranks=Counter()
            for ranking in (lex,vec):
                ranked=sorted(((r,s) for r,s in ranking if s>0 and r in matching),key=lambda x:(-x[1],x[0].source))
                for i,(r,_) in enumerate(ranked,1): ranks[r]+=1/(60+i)
            exact={r for r in candidates if r.source.casefold() in q}
            hits=sorted(ranks,key=lambda r:(r not in exact,-ranks[r],r.source))[:top_k]
            visible={r.source:r for r in candidates}
            conflicts={visible[c] for r in hits for c in r.conflicts if c in visible}
            conflicts.update(r for r in candidates if any(h.source in r.conflicts for h in hits))
            status='conflict' if conflicts else ('ok' if hits else 'insufficient_evidence')
            if conflicts:
                hits=list(dict.fromkeys(hits+sorted(conflicts,key=lambda r:r.source)))[:top_k]
            self.audit.append(('search',actor,(project,)))
            return self._result(status,[self._evidence(r) for r in hits])

    def get(self,actor,project,source,revision,locator):
        with self._lock:
            r=self._records.get((project,source,revision))
            if not r or not self._eligible(actor,r) or r.locator!=locator:
                return self._result('access_not_confirmed')
            self.audit.append(('get',actor,(project,source,revision)))
            return self._result('ok',[self._evidence(r)])
