"""Loopback-only MCP with signed test JWTs; not an OAuth authorization server."""
import os
from pathlib import Path
from fastmcp import FastMCP
from fastmcp.server.auth import TokenVerifier, AccessToken
from fastmcp.server.dependencies import get_access_token
from cryptography.hazmat.primitives.serialization import load_pem_public_key
from .jwt_validation import JWTValidator
from .integrated import Encoder, Integrated

class LabVerifier(TokenVerifier):
    def __init__(self,key):
        super().__init__(required_scopes=['knowledge:read'])
        self.validator=JWTValidator(key,'https://issuer.invalid','knowledge-lab',{'alice','bob'})
    async def verify_token(self,token):
        actor=self.validator.validate(token)
        if actor is None: return None
        return AccessToken(token=token,client_id=actor,scopes=['knowledge:read'])

def create_server(db,key):
    mcp=FastMCP('Integrated Knowledge Lab',auth=LabVerifier(key))
    def actor():
        token=get_access_token()
        return token.client_id if token and 'knowledge:read' in token.scopes else ''
    @mcp.tool
    def knowledge_search(query:str,project_id:str,filters:dict[str,str]|None=None,top_k:int=5)->dict:
        if filters and set(filters)-{'scope'}: raise ValueError('unsupported_filter')
        return db.query(actor(),project_id,query,top_k,(filters or {}).get('scope'))
    @mcp.tool
    def knowledge_get(source_id:str,revision:int,locator:str)->dict:
        return db.read(actor(),source_id,revision,locator)
    return mcp

if __name__=='__main__':
    key=load_pem_public_key(Path(os.environ['LAB_PUBLIC_KEY']).read_bytes())
    db=Integrated(os.environ['TEST_DATABASE_URL'],Encoder())
    create_server(db,key).run(transport='http',host='127.0.0.1',port=int(os.environ['DEMO_PORT']),path='/mcp',stateless_http=True)
