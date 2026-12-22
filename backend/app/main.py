"""Single-process local API and compiled site; model acceptance is separate."""

from fastapi import FastAPI

from app.config import Settings
from app.storage import Database
from app.api import router
from fastapi import Request
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from types import SimpleNamespace
from app.adapters import BusinessModels
from app.embedding import LocalEmbedding
from app.indexing import IndexService
from app.retrieval import Retriever
from app.attachments import BodyLimitMiddleware
from starlette.exceptions import HTTPException
from contextlib import asynccontextmanager
import time
from app.jobs import JobService
from app.local_runtime import RuntimeLease
from app.static_site import install_site


def create_app(settings: Settings | None = None, database: Database | None = None) -> FastAPI:
    settings = settings if settings is not None else Settings()
    lease = RuntimeLease(settings.database_path if database is None else database.path)
    @asynccontextmanager
    async def lifespan(app):
        with lease:
            app.state.services.retriever_ready=False
            app.state.services.embedding.warmup()
            if app.state.services.embedding.state=='ready':
                from app.indexing import tokenize
                started=time.monotonic()
                try:
                    tokenize('知识检索预热')
                except Exception:
                    app.state.services.embedding.startup_error='local_tokenizer_failed'
                    app.state.services.embedding.state='not_configured'
                app.state.services.retrieval_tokenizer_startup_ms=round((time.monotonic()-started)*1000,2)
            app.state.services.retriever_ready=app.state.services.embedding.state=='ready'
            app.state.services.jobs.recover()
            from app.metric_service import SnapshotClock
            snapshots=SnapshotClock(database,settings);snapshots.start()
            try:
                yield
            finally:
                snapshots.close()
                app.state.services.jobs.close()
    application = FastAPI(title="衣答 API", version="0.17.0",lifespan=lifespan)
    application.add_middleware(BodyLimitMiddleware)
    database = database or Database(settings.database_path)
    with lease:
        database.migrate()
    application.state.database = database
    application.state.services = SimpleNamespace(index_builder=None,models=BusinessModels(settings),embedding=LocalEmbedding(settings.embedding_model_path))
    from app.model_controls import read as read_model_controls
    application.state.services.models.controls_reader=lambda:read_model_controls(database)
    from app.costs import record as record_usage
    application.state.services.models.usage_sink=lambda entry:record_usage(database,entry)
    application.state.services.index = IndexService(database,application.state.services.embedding)
    application.state.services.index_builder = application.state.services.index.prepare
    application.state.services.retriever = Retriever(database,application.state.services.index,attribute_floor=.40)
    application.state.services.jobs = JobService(database,settings,application.state.services)
    application.include_router(router(database,settings,application.state.services))
    install_site(application, settings.frontend_dist)

    @application.exception_handler(HTTPException)
    async def http_error(request:Request,exc:HTTPException):
        code=(exc.headers or {}).get('X-Video-Error',str(exc.detail))
        return JSONResponse(status_code=exc.status_code,content={'error':code,'detail':str(exc.detail)})

    @application.exception_handler(RequestValidationError)
    async def validation_error(request:Request,exc:RequestValidationError):
        # Never echo input; a malformed login could otherwise expose a password.
        return JSONResponse(status_code=422,content={'error':'validation_error','detail':'请求字段不符合接口契约'})

    @application.get("/api/health", tags=["health"])
    def health() -> dict[str, object]:
        return {
            "status": "degraded" if application.state.services.embedding.startup_error else "ok",
            "service": settings.app_name,
            "stage": "step_26_engineering",
            "capabilities": {
                "text": application.state.services.models.capability('text')['state'],
                "vision": application.state.services.models.capability('vision')['state'],
                "semantic_search": application.state.services.embedding.state,
            },
            "buyer_chat_pipeline": "engineering_ready_cloud_not_validated",
            "local_embedding": application.state.services.embedding.startup_timing(),
            "retriever_ready": getattr(application.state.services,'retriever_ready',False),
            "text_timeout_seconds": settings.text_timeout_seconds,
            "image_timeout_seconds": settings.image_timeout_seconds,
            "local_retrieval_tokenizer_startup_ms": getattr(application.state.services,'retrieval_tokenizer_startup_ms',None),
        }

    return application


app = create_app()
