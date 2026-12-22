"""Deterministic lossless source spans. Context overlap never changes offsets."""
import hashlib
import re

MAX_CHARS=380


def chunk_text(text,knowledge_id,kind,*,maximum=MAX_CHARS,minimum=120,overlap=40):
    if not text:return []
    # Prefer clause/headings/list/paragraph boundaries. Preserve whitespace exactly.
    boundaries={m.start() for m in re.finditer(r'(?m)^(?:\d+[.)、]\s*|第[一二三四五六七八九十\d]+条|#{1,6}\s+|[-*]\s+)|\n\s*\n',text)}
    sentences={m.end() for m in re.finditer(r'[。！？!?；;](?:\n|\s)*',text)}
    result=[];start=0
    while start<len(text):
        limit=min(start+maximum,len(text));forced=False
        if limit==len(text):end=limit
        else:
            semantic=[n for n in boundaries if start+minimum<=n<=limit]
            sentence=[n for n in sentences if start+minimum<=n<=limit]
            end=max(semantic or sentence or [limit]);forced=not bool(semantic or sentence)
        part=text[start:end]
        result.append(dict(text=part,char_start=start,char_end=end,seq=len(result),
                           fingerprint=hashlib.sha256(part.encode()).hexdigest(),
                           parent_hint=f'{knowledge_id}#policy' if kind=='policy' else f'{knowledge_id}#body',
                           context_before=text[max(0,start-overlap):start] if forced or (result and result[-1]['warn']) else '',
                           warn='long_clause' if forced or len(text)>maximum and kind in ('faq','script') else None))
        start=end
    return result
