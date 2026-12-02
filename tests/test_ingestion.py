from io import BytesIO
from hashlib import sha256
import pytest
from docx import Document
from openpyxl import Workbook
from knowledge.ingestion import parse

def save(obj):
    b=BytesIO();obj.save(b);return b.getvalue()

def test_markdown_sections_and_tables():
    raw=b'# Requirement REQ-201\nPolicy and exception\n| ID | Rule |\n|---|---|\n| REQ-201 | five seconds |\n# Other\nDetails'
    p=parse('rules.md',raw)
    assert p.digest==sha256(raw).hexdigest()
    assert len(p.chunks)==2 and p.chunks[0].locator=='lines:1-5'
    assert '| ID | Rule |' in p.chunks[0].text

def test_word_structural_table():
    d=Document();d.add_heading('REQ-201',1);d.add_paragraph('Policy')
    t=d.add_table(rows=2,cols=2);t.cell(0,0).text='ID';t.cell(0,1).text='Rule';t.cell(1,0).text='REQ-201';t.cell(1,1).text='Five seconds'
    p=parse('rules.docx',save(d))
    assert len(p.chunks)==2
    assert 'ID | Rule' in p.chunks[1].text and 'REQ-201 | Five seconds' in p.chunks[1].text
    assert p.chunks[1].locator.startswith('table:block:')

def test_excel_header_preserved():
    w=Workbook();s=w.active;s.title='Requirements';s.append(['ID','Rule']);s.append(['REQ-201','Five seconds'])
    p=parse('rules.xlsx',save(w))
    assert p.chunks[0].locator=='sheet:Requirements:row:2'
    assert p.chunks[0].text=='ID | Rule\nREQ-201 | Five seconds'

def test_formula_rejected():
    w=Workbook();w.active.append(['Result']);w.active.append(['=1+2'])
    with pytest.raises(ValueError,match='formula_review'):parse('rules.xlsx',save(w))

@pytest.mark.parametrize('filename,raw',[('a.pdf',b'pdf'),('a.md',b''),('a.md',b'x'*4001),('a.md',b'\xff')])
def test_invalid(filename,raw):
    with pytest.raises(ValueError):parse(filename,raw)
