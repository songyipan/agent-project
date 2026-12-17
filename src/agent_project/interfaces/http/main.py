from contextlib import asynccontextmanager

from fastapi import FastAPI
from agent_project.interfaces.http.experiment_webhook import router as experiment_router
from agent_project.interfaces.http.alert_webhook import router as alert_router
from agent_project.interfaces.feishu.listener import start_feishu_events, cancel_feishu_events
import asyncio


@asynccontextmanager
async def lifespan(app: FastAPI):
    await start_feishu_events()
    try:
        yield
    finally:
        await asyncio.to_thread(cancel_feishu_events)


app = FastAPI(lifespan=lifespan)
app.include_router(experiment_router)
app.include_router(alert_router)
