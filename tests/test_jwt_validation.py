import time
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from knowledge.jwt_validation import JWTValidator
from knowledge.demo import build

@pytest.fixture(scope='module')
def keys():
    return [rsa.generate_private_key(public_exponent=65537,key_size=2048) for _ in range(2)]

@pytest.fixture
def validator(keys):
    return JWTValidator(keys[0].public_key(),'https://issuer.invalid','knowledge-lab',{'alice','bob'})

def claims(**kwargs):
    now=int(time.time())
    return dict(iss='https://issuer.invalid',aud='knowledge-lab',sub='alice',iat=now,nbf=now-1,exp=now+60,scope='knowledge:read')|kwargs

def test_valid_identity_and_acl(keys,validator):
    k=build()
    for actor,secret in [('alice','REQ-003'),('bob','ADR-002')]:
        token=jwt.encode(claims(sub=actor),keys[0],algorithm='RS256')
        subject=validator.validate(token)
        assert subject==actor
        assert not k.search(subject,'demo',secret)['evidence']

@pytest.mark.parametrize('delta',[{'iss':'https://wrong.invalid'},{'aud':'wrong'},{'sub':'unknown'},{'scope':'admin'},{'scope':['knowledge:read']},{'exp':1},{'nbf':4102444800},{'iat':4102444800}])
def test_claims_rejected(keys,validator,delta):
    assert validator.validate(jwt.encode(claims(**delta),keys[0],algorithm='RS256')) is None

@pytest.mark.parametrize('name',['iss','aud','sub','exp','iat','nbf','scope'])
def test_required_claims(keys,validator,name):
    c=claims(); del c[name]
    assert validator.validate(jwt.encode(c,keys[0],algorithm='RS256')) is None

def test_wrong_key(keys,validator):
    assert validator.validate(jwt.encode(claims(),keys[1],algorithm='RS256')) is None

def test_wrong_algorithm(validator):
    assert validator.validate(jwt.encode(claims(),'synthetic-only-key-at-least-32-chars',algorithm='HS256')) is None

def test_unsigned(validator):
    assert validator.validate(jwt.encode(claims(),key='',algorithm='none')) is None

@pytest.mark.parametrize('token',['','broken','x'*8193,None])
def test_malformed(validator,token):
    assert validator.validate(token) is None

def test_caller_cannot_elevate_roles(keys,validator):
    token=jwt.encode(claims(roles=['publish','approve'],project_id='other'),keys[0],algorithm='RS256')
    k=build(); actor=validator.validate(token)
    assert k.search(actor,'other','REQ-001')['status']=='access_not_confirmed'
    with pytest.raises(PermissionError): k.publish(actor,('demo','REQ-001',1))
