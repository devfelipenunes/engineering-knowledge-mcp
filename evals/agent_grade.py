"""Deterministic grader for a synthetic agent-written payment function.
Execute only in a disposable sandbox without credentials or network.
"""
import importlib.util
import sys
from pathlib import Path

CASES=[(1,True,True),(100000,True,True),(0,True,False),(-1,True,False),(100001,True,False),(True,True,False),(False,True,False),(1.0,True,False),('1',True,False),(1,False,False),(1,1,False),(1,None,False),(None,True,False)]
def grade(path):
    spec=importlib.util.spec_from_file_location('candidate',path)
    module=importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return [module.authorize(a,b) is expected for a,b,expected in CASES]

if __name__=='__main__':
    results=grade(Path(sys.argv[1]))
    print(f'{sum(results)}/{len(results)} functional checks passed')
    raise SystemExit(0 if all(results) else 1)
