from core.log_decorators import event_log, status_from_return
from core import status as S

class OrderService:
    def __init__(self, api_key: str, name: str):
        self.api_key = api_key   # <— będzie zmaskowane
        self.name = name         # <— użyjemy tego jako object_id

    @event_log(level="INFO", log_args=True, log_return=False)
    def fetch_orders(self, customer_id: str, token: str):
        # argumenty `api_key`, `token` zostaną zamaskowane w logach
        return [{"id": 1}, {"id": 2}]

    @event_log(level="INFO", log_args=False)
    @status_from_return(tag="ready", source="svc", expect="tuple")
    def healthcheck(self) -> tuple[str, str, str]:
        # zwracamy (level, message, comment)
        return ("READY", "Service ready", "latency=42ms")

    @event_log(level="INFO")
    @status_from_return(expect="dict", source="svc")
    def deploy(self) -> dict:
        # alternatywnie dict
        return {"level": "SUCCESS", "message": "Deployed", "comment": "v=1.2.3"}

svc = OrderService(api_key="sk_live_abcdef…", name="order-svc")
svc.fetch_orders("CUST-1", token="eyJhbGciOiJIUzI1NiIsInR5cCI6…")
svc.healthcheck()
svc.deploy()
