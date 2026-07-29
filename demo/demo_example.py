# demo_example.py (fragment)
from dataclasses import dataclass
from typing import Tuple
import time

from logging_core.instance_decorators import InstanceEvent, InstanceStatus
from logging_core.event_emitter import EventEmitter
from logging_core.status_emitter import StatusEmitter
from core.bridge import LogBridge, StatusBridge

# --- policies ---
def perf_policy(ret, exc, ctx, duration_ms):
    if exc is not None:
        return {"level": "ERROR", "message": None}
    if duration_ms > 500:
        return {"level": "ERROR", "message": f"Very slow: {ctx.get('a')}+{ctx.get('b')}={ret} in {int(duration_ms)} ms"}  # GET 206
    if duration_ms > 200:
        return {"level": "WARNING", "message": f"Slow call: {ctx.get('a')}+{ctx.get('b')}={ret} in {int(duration_ms)} ms"}  # GET 207
    return {"level": "INFO", "message": None}

@dataclass
class DataSource:
    name: str
    object_id: str

    @InstanceStatus(tag="health", source="datasource")
    def check(self) -> Tuple[str, str]:
        level = "READY" if self.name == "sales" else "MISSING"
        message = f"{self.name} → {level}"
        return ("INFO" if level == "READY" else "WARNING", message)

    @InstanceStatus(source="datasource")
    def force_status(self, level: str, message: str = ""):
        msg = message or f"{self.name} forced to {level}"
        return {"level": level.upper(), "message": msg}

    @InstanceEvent(message_template="load {name} limit={limit} -> {ret} ({duration_ms:.0f} ms)", source="datasource")
    def load(self, limit: int = 10, secret: str = "top"):
        time.sleep(0.05)
        return f"loaded:{self.name}:{limit}"

class Worker:
    def __init__(self, object_id: str = "worker-1"):
        self.object_id = object_id

    @InstanceEvent(
        message_template="compute {a} + {b} = {ret} ({duration_ms:.0f} ms)",
        level_policy=perf_policy,
        source="worker",
    )
    def compute(self, a: int, b: int) -> int:
        return a + b

    @InstanceEvent(source="worker")
    def ping(self, host: str = "localhost") -> str:
        return "pong"
