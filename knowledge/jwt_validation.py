"""JWT resource-server validation for the local lab, not an OAuth authorization server."""
import jwt

class JWTValidator:
    def __init__(self,public_key,issuer,audience,subjects):
        self.public_key=public_key
        self.issuer=issuer
        self.audience=audience
        self.subjects=frozenset(subjects)
    def validate(self,token):
        if not isinstance(token,str) or len(token)>8192: return None
        try:
            payload=jwt.decode(token,self.public_key,algorithms=['RS256'],issuer=self.issuer,audience=self.audience,options={'require':['iss','aud','sub','exp','iat','nbf']})
            if payload['sub'] not in self.subjects: return None
            if not isinstance(payload.get('scope'),str) or 'knowledge:read' not in payload['scope'].split(): return None
            return payload['sub']
        except (jwt.PyJWTError,ValueError,TypeError):
            return None
