from evals.agent_grade import grade
def test_reference_candidate(tmp_path):
    p=tmp_path/'payment.py'
    p.write_text('def authorize(amount_cents, approved):\n    return type(amount_cents) is int and 1 <= amount_cents <= 100000 and approved is True\n')
    assert all(grade(p))
def test_buggy_candidate_detected(tmp_path):
    p=tmp_path/'payment.py'
    p.write_text('def authorize(amount_cents, approved):\n    return bool(approved)\n')
    assert not all(grade(p))
