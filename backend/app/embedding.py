"""Reusable offline CPU encoder; application startup owns its initial load."""
import hashlib
import json
import logging
import os
import threading
import time
from app.adapters import LOCAL_EXECUTOR,ModelError
from app.probes.local_model import read_manifest,PREFIX
from app.probes.errors import ProbeError

logger=logging.getLogger(__name__)

class LocalEmbedding:
    def __init__(self,path):
        self.path=path;self.model=None;self.manifest=None;self.lock=threading.RLock();self.state='not_configured';self.last_ms=None
        self.load_ms=0.;self.load_count=0;self.warmup_ms=None;self.self_test_ms=None
        self.warmup_attempted=False;self.startup_error=None
    def _load(self):
        if self.model is not None:return
        started=time.monotonic();self.load_count+=1
        try:
            self.manifest=read_manifest(self.path)
            os.environ['HF_HUB_OFFLINE']='1';os.environ['TRANSFORMERS_OFFLINE']='1'
            from sentence_transformers import SentenceTransformer
            self.model=SentenceTransformer(str(self.path.resolve()),device='cpu',local_files_only=True,trust_remote_code=False,model_kwargs={'use_safetensors':True})
            self.model.max_seq_length=512;self.state='ready'
        except ProbeError as exc:
            self.state='not_configured';raise ModelError(exc.code) from None
        except Exception:
            self.state='error';raise ModelError('local_inference_failed') from None
        finally:self.load_ms+=round((time.monotonic()-started)*1000,2)
    def _encode(self,texts,query=False):
        import numpy as np
        inputs=[(PREFIX if query else '')+v for v in texts]
        if any(len(ids)>512 for ids in self.model.tokenizer(inputs)['input_ids']):raise ModelError('local_input_too_long')
        if not inputs:return np.empty((0,512))
        vectors=self.model.encode(inputs,normalize_embeddings=True,convert_to_numpy=True,show_progress_bar=False,batch_size=8)
        if vectors.shape!=(len(texts),512) or not np.isfinite(vectors).all() or not np.allclose(np.linalg.norm(vectors,axis=1),1,atol=1e-5):raise ModelError('local_vector_invalid')
        return vectors
    def warmup(self):
        """Run once before serving; no question deadline or network download."""
        with self.lock:
            if self.warmup_attempted:return
            self.warmup_attempted=True;started=time.monotonic()
            try:
                self._load()
                check_started=time.monotonic()
                try:self._encode(['知识检索预热'],query=True)
                finally:self.self_test_ms=round((time.monotonic()-check_started)*1000,2)
                self.state='ready'
            except Exception as exc:
                self.startup_error=exc.code if isinstance(exc,ModelError) else 'local_inference_failed'
                self.state='not_configured';self.model=None
                logger.warning('local_embedding_startup_unready error_code=%s',self.startup_error)
            finally:
                self.warmup_ms=round((time.monotonic()-started)*1000,2)
                logger.info('local_embedding_startup state=%s load_ms=%.2f warmup_ms=%.2f',self.state,self.load_ms,self.warmup_ms)
    def capability(self):
        return {'state':self.state,'reason':self.startup_error or ('local_cpu_ready' if self.state=='ready' else 'local_model_not_warmed')}
    def startup_timing(self):
        return {'load_ms':self.load_ms,'self_test_ms':self.self_test_ms,'warmup_ms':self.warmup_ms,'load_count':self.load_count,'error_code':self.startup_error}
    def _require_ready(self):
        if self.warmup_attempted and self.state!='ready':raise ModelError('local_model_not_ready')
    @property
    def fingerprint(self):
        if not self.manifest:raise ModelError('local_model_not_warmed')
        config={k:self.manifest[k] for k in ('revision','dimensions','max_tokens','query_prefix','normalized')}
        return hashlib.sha256(json.dumps(config,sort_keys=True).encode()).hexdigest()
    def encode(self,texts,deadline,query=False):
        self._require_ready()
        def work():
            started=time.monotonic()
            with self.lock:
                self._load();deadline.remaining()
                vectors=self._encode(texts,query)
                deadline.remaining();self.last_ms=round((time.monotonic()-started)*1000,2)
                return vectors
        return LOCAL_EXECUTOR.run(work,deadline)
    def chunks(self,text,deadline):
        self._require_ready()
        def work():
            with self.lock:
                self._load();deadline.remaining()
                chunks=[];offset=0
                # Slice the original source, so unknown tokens and whitespace are never lost.
                while offset<len(text):
                    lo=1;hi=min(len(text)-offset,4000);best=0
                    while lo<=hi:
                        mid=(lo+hi)//2
                        count=len(self.model.tokenizer.encode(text[offset:offset+mid],add_special_tokens=True,verbose=False))
                        if count<=480:best=mid;lo=mid+1
                        else:hi=mid-1
                    if not best:raise ModelError('local_chunk_failed')
                    chunks.append(text[offset:offset+best]);offset+=best;deadline.remaining()
                return chunks
        return LOCAL_EXECUTOR.run(work,deadline)
