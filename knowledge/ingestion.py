"""Bounded offline structural parser for synthetic lab documents."""
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from zipfile import ZipFile
import re
from docx import Document
from docx.table import Table
from docx.text.paragraph import Paragraph
from openpyxl import load_workbook

@dataclass(frozen=True)
class Chunk:
    locator: str
    text: str

@dataclass(frozen=True)
class Parsed:
    digest: str
    chunks: tuple[Chunk,...]
    parser: str

def parse(filename, raw):
    if not raw or len(raw)>5_000_000: raise ValueError('invalid_size')
    ext=filename.rsplit('.',1)[-1].lower()
    if ext in ('docx','xlsx'):
        with ZipFile(BytesIO(raw)) as z:
            if len(z.infolist())>2000 or sum(x.file_size for x in z.infolist())>30_000_000:
                raise ValueError('archive_limit')
    chunks=[]
    def add(locator,text):
        text=text.strip()
        if not text: return
        if len(text)>4000: raise ValueError('chunk_requires_review')
        chunks.append(Chunk(locator,text))
    if ext=='md':
        lines=raw.decode('utf-8').splitlines()
        heading=''; section=[]; start=1
        def flush(end):
            add(f'lines:{start}-{end}', '\n'.join(([heading] if heading else [])+section))
        for i,line in enumerate(lines,1):
            if re.match(r'^#{1,6}\s+',line):
                if section: flush(i-1)
                heading=line; start=i; section=[]
            else: section.append(line)
        if section: flush(len(lines))
    elif ext=='docx':
        doc=Document(BytesIO(raw))
        if doc.inline_shapes or doc.part.element.xpath('.//w:drawing | .//w:pict'):
            raise ValueError('visual_review_required')
        heading=''; buf=[]; start=0
        def flush(end):
            if buf: add(f'blocks:{start}-{end}', '\n'.join(([heading] if heading else [])+buf))
        for i,el in enumerate(doc.element.body,1):
            if el.tag.endswith('}p'):
                p=Paragraph(el,doc)
                if p.style and p.style.name.startswith('Heading'):
                    flush(i-1); buf=[]; heading=p.text; start=i
                elif p.text.strip():
                    if not buf: start=i
                    buf.append(p.text)
            elif el.tag.endswith('}tbl'):
                flush(i-1); buf=[]
                t=Table(el,doc)
                rows=[' | '.join(c.text for c in row.cells) for row in t.rows]
                add(f'table:block:{i}', '\n'.join(([heading] if heading else [])+rows))
        flush(i if 'i' in locals() else 0)
    elif ext=='xlsx':
        book=load_workbook(BytesIO(raw),read_only=False,data_only=False,keep_links=False)
        try:
            for sheet in book:
                if sheet.sheet_state!='visible' or sheet.merged_cells.ranges or sheet._images or sheet._charts:
                    raise ValueError('spreadsheet_review_required')
                if sheet.max_row*sheet.max_column>10000: raise ValueError('sheet_limit')
                rows=list(sheet.iter_rows())
                if any(c.data_type=='f' for row in rows for c in row): raise ValueError('formula_review_required')
                if not rows: continue
                header=' | '.join('' if c.value is None else str(c.value) for c in rows[0])
                for i,row in enumerate(rows[1:],2):
                    vals=' | '.join('' if c.value is None else str(c.value) for c in row)
                    if any(c.value is not None for c in row): add(f'sheet:{sheet.title}:row:{i}',f'{header}\n{vals}')
        finally: book.close()
    else: raise ValueError('unsupported_format_requires_review')
    if not chunks or len(chunks)>500: raise ValueError('invalid_chunks')
    return Parsed(sha256(raw).hexdigest(),tuple(chunks),'structural-v1:'+ext)
